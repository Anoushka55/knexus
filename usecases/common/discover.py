"""Discovery -> reconciliation -> ontology mapping.

The source records are GENERATED from the illustrative network (no device is polled). Everything after
that is real processing: the records are parsed, names normalised, the two ends of each link matched,
sources cross-checked, problems reported and ontology triples written. The result is compared with the
network the records came from.

    python usecases/common/discover.py
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "fibre-cut"))
sys.path.insert(0, str(HERE.parent / "predictive-congestion"))
import pipeline as base  # noqa: E402

ONE_SIDED = "LNK-007"  # LLDP disabled on one end
STALE = "RTR-099/P1"  # optical record still pointing at a removed port


def collect(routers, links, circuits, services):
    """Raw records, written the way each source would word them."""
    feeds = defaultdict(list)
    for r, pop in routers.items():
        feeds["NMS inventory"].append({"sysName": r.lower() + ".net", "site": pop, "role": "core"})
    for link in links:
        (ra, pa), (rb, pb) = link["ends"]
        for local, lp, remote, rp in ((ra, pa, rb, pb), (rb, pb, ra, pa)):
            if link["id"] == ONE_SIDED and local == rb:
                continue
            feeds["LLDP via gNMI"].append({"device": local.lower() + ".net", "port": "et-" + lp[-1],
                                           "neighbor": remote.lower() + ".net", "neighborPort": "et-" + rp[-1]})
        feeds["BGP-LS"].append({"localNode": ra, "remoteNode": rb, "igpDelayUs": round(link["prop_ms"] * 1000),
                                "srlg": sorted(link["srlg"])})
        feeds["Optical NMS"].append({"service": link["id"], "aEnd": pa.replace("-P", "/P"),
                                     "zEnd": pb.replace("-P", "/P"), "route": link["fibres"]})
    feeds["Optical NMS"].append({"service": "LNK-OLD", "aEnd": STALE, "zEnd": "RTR-002/P4", "route": ["FIB-099-1"]})
    for c in circuits:
        feeds["PCE / provisioning"].append({"circuit": c["id"], "hops": [links[i]["id"] for i, _ in c["path"]]})
    for s in services:
        feeds["Service inventory and CRM"].append({"service": s["id"], "circuit": circuits[s["circuit"]]["id"],
                                                   "customer": s["customer"], "tier": s["tier"]})
    return feeds


def router_of(name):
    return name.split(".")[0].upper()


def port_of(device, port):
    """'rtr-001.net' + 'et-1' and 'RTR-001/P1' both become RTR-001-P1."""
    m = re.match(r"et-(\d+)", port)
    return f"{router_of(device)}-P{m.group(1)}" if m else port.replace("/P", "-P")


def reconcile(feeds):
    routers = {router_of(r["sysName"]): r["site"] for r in feeds["NMS inventory"]}
    seen = defaultdict(set)  # link as a pair of ports -> which ends reported it
    for r in feeds["LLDP via gNMI"]:
        a = port_of(r["device"], r["port"])
        b = port_of(r["neighbor"], r["neighborPort"])
        seen[frozenset((a, b))].add(a)
    bgp = {frozenset((r["localNode"], r["remoteNode"])): r for r in feeds["BGP-LS"]}

    links, issues = {}, []
    optical = {}
    for r in feeds["Optical NMS"]:
        ports = (r["aEnd"].replace("/P", "-P"), r["zEnd"].replace("/P", "-P"))
        unknown = [p for p in ports if p.rsplit("-", 1)[0] not in routers]
        if unknown:
            issues.append(dict(feed="Optical NMS", issue=f"Record {r['service']} points at {unknown[0]}, which "
                               "does not exist", action="Rejected and sent to the inventory owner"))
            continue
        optical[frozenset(ports)] = r
    for ports, reporters in seen.items():
        ends = sorted(ports)
        nodes = frozenset(p.rsplit("-", 1)[0] for p in ends)
        glass = optical.get(ports)
        if len(reporters) < 2:
            ok = nodes in bgp
            issues.append(dict(feed="LLDP via gNMI", issue=f"Only {sorted(reporters)[0]} reported "
                               f"{glass['service'] if glass else 'this link'}",
                               action="Accepted: BGP-LS confirms the adjacency" if ok else "Held: not confirmed"))
            if not ok:
                continue
        if glass is None or nodes not in bgp:
            issues.append(dict(feed="Cross-check", issue=f"No optical or BGP-LS match for {ends}", action="Held"))
            continue
        links[glass["service"]] = dict(ends=ends, fibres=glass["route"], srlg=bgp[nodes]["srlg"],
                                       delayMs=round(bgp[nodes]["igpDelayUs"] / 1000, 1),
                                       confirmedBy=["LLDP (both ends)" if len(reporters) == 2 else "LLDP (one end)",
                                                    "BGP-LS", "Optical NMS"])
    return routers, links, issues


def main():
    rng = np.random.default_rng(base.SEED)
    pops, true_routers, true_links = base.build_topology(rng)
    circuits, services, _ = base.build_services(rng, true_links, len(pops))
    feeds = collect(true_routers, true_links, circuits, services)
    routers, links, issues = reconcile(feeds)

    # the discovered topology must equal the network the records came from
    assert routers == true_routers
    assert set(links) == {link["id"] for link in true_links}
    for link in true_links:
        assert links[link["id"]]["ends"] == sorted(p for _, p in link["ends"])
        assert links[link["id"]]["fibres"] == link["fibres"]

    # ontology mapping: discovered objects -> typed triples, each remembering its source
    triples = []
    for r, pop in routers.items():
        triples.append((r, "LOCATED_AT", pop, "NMS inventory"))
    ports = set()
    for lid, link in links.items():
        for p in link["ends"]:
            ports.add(p)
            triples += [(lid, "ENDS_ON", p, "LLDP via gNMI"), (lid, "CONNECTS", p.rsplit("-", 1)[0], "BGP-LS"),
                        (p, "PART_OF", p.rsplit("-", 1)[0], "LLDP via gNMI")]
        triples += [(lid, "RIDES_ON", f, "Optical NMS") for f in link["fibres"]]
    fibres = sorted({f for link in links.values() for f in link["fibres"]})
    triples += [(f, "BELONGS_TO_SRLG", f.replace("FIB", "SRLG"), "Optical NMS") for f in fibres]
    for r in feeds["PCE / provisioning"]:
        triples += [(r["circuit"], "TRAVERSES", h, "PCE / provisioning") for h in r["hops"]]
    for r in feeds["Service inventory and CRM"]:
        triples += [(r["service"], "USES", r["circuit"], "Service inventory"),
                    (r["customer"], "SUBSCRIBES_TO", r["service"], "CRM")]

    counts = {k: len(v) for k, v in feeds.items()}
    total = sum(counts.values())
    stages = [
        dict(name="Collect", plain="Pull records from each source system", count=total, unit="raw records"),
        dict(name="Normalise", plain="One naming style for devices and ports", count=total, unit="records parsed"),
        dict(name="Reconcile", plain="Match both ends of each link and cross-check sources",
             count=len(links), unit="links confirmed"),
        dict(name="Map to ontology", plain="Turn each fact into subject, relationship, object",
             count=len(triples), unit="triples"),
        dict(name="Publish", plain="Compare, then load the knowledge graph", count=len(routers) + len(ports)
             + len(links) + len(fibres) + len(circuits) + len(services), unit="typed objects"),
    ]
    methods = {"NMS inventory": "REST export, daily", "LLDP via gNMI": "gNMI subscription, on change",
               "BGP-LS": "Peering with route reflectors, on change", "Optical NMS": "Scheduled export",
               "PCE / provisioning": "PCEP / API, on change", "Service inventory and CRM": "API, daily"}

    per_link = {}
    for lid, link in links.items():
        a, b = link["ends"]
        nodes = {a.rsplit("-", 1)[0], b.rsplit("-", 1)[0]}
        raw = []
        for r in feeds["LLDP via gNMI"]:
            if port_of(r["device"], r["port"]) in (a, b):
                raw.append(["LLDP via gNMI", json.dumps(r)])
        raw += [["BGP-LS", json.dumps(r)] for r in feeds["BGP-LS"] if {r["localNode"], r["remoteNode"]} == nodes]
        raw += [["Optical NMS", json.dumps(r)] for r in feeds["Optical NMS"] if r["service"] == lid]
        per_link[lid] = dict(raw=raw, normalised=link,
                             triples=[list(t) for t in triples if t[0] == lid])

    out = dict(
        sources=[dict(name=k, records=v, method=methods[k], sample=json.dumps(feeds[k][0])) for k, v in counts.items()],
        stages=stages, issues=issues, triples=len(triples), perLink=per_link,
        match=dict(links=f"{len(links)} of {len(true_links)}", routers=f"{len(routers)} of {len(true_routers)}"),
    )
    (REPO / "src/lib/aiops/discovery-data.json").write_text(json.dumps(out, separators=(",", ":")))

    index = {link["id"]: link for link in true_links}
    topo = dict(
        pops=[dict(name=p, x=round(float(160 + 125 * np.cos(2 * np.pi * i / len(pops) - np.pi / 2)), 1),
                   y=round(float(160 + 125 * np.sin(2 * np.pi * i / len(pops) - np.pi / 2)), 1))
              for i, p in enumerate(pops)],
        routers=routers,
        links={lid: dict(a=index[lid]["a"], b=index[lid]["b"], ports=[p for _, p in index[lid]["ends"]],
                         fibres=l["fibres"], delayMs=l["delayMs"], confirmedBy=l["confirmedBy"])
               for lid, l in sorted(links.items())},
        circuits={c["id"]: [true_links[i]["id"] for i, _ in c["path"]] for c in circuits},
        services={s["id"]: [circuits[s["circuit"]]["id"], s["customer"], s["tier"], s["latency_ms"]]
                  for s in services},
    )
    (REPO / "src/lib/aiops/topology-data.json").write_text(json.dumps(topo, separators=(",", ":")))
    print(json.dumps(dict(stages=[(s["name"], s["count"]) for s in stages], issues=issues, sources=counts,
                          match=out["match"]), indent=1))


if __name__ == "__main__":
    main()
