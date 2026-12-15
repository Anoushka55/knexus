"""Fibre cut detection and traffic restoration on SYNTHETIC data.

alarms -> locate the cut -> trace impact in the knowledge graph -> protection -> planned reroute -> approval

Uses the same generated network as ../predictive-congestion/pipeline.py. Nothing here is real
customer data. This is graph reasoning with a probabilistic alarm model, not a trained model.

Run from the repository root:
    python usecases/fibre-cut/restore.py
"""

from __future__ import annotations

import csv
import heapq
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "predictive-congestion"))
import pipeline as base  # noqa: E402

LIMIT = 0.80  # no surviving link may be planned above this
MISS, SPURIOUS = 0.10, 0.005  # what the scorer assumes about alarms
TRIALS = 3000
TIER_ORDER = {"Platinum": 0, "Gold": 1, "Silver": 2}


# ---------------------------------------------------------------------------
# Network: add a shared fibre layer and protection paths
# ---------------------------------------------------------------------------
def build_network(rng):
    pops, routers, links = base.build_topology(rng)
    circuits, services, apps = base.build_services(rng, links, len(pops))
    load, capacity, _, profiles = base.simulate(rng, links, circuits)

    # Each site has two fibre entry ducts; links leaving a site share one of them.
    used = Counter()
    for link in links:
        for end in ("a", "b"):
            pop = link[end]
            duct = f"FIB-SITE{pop + 1:02d}-{'AB'[used[pop] % 2]}"
            used[pop] += 1
            link["fibres"].append(duct)
        link["srlg"] = {f.replace("FIB", "SRLG") for f in link["fibres"]}

    # 1:1 protection for circuits carrying a Platinum service, only where a risk-diverse path exists.
    platinum = {s["circuit"] for s in services if s["tier"] == "Platinum"}
    for n, c in enumerate(circuits):
        used_links = {i for i, _ in c["path"]}
        risk = set().union(*(links[i]["srlg"] for i in used_links))
        src = links[c["path"][0][0]]["a" if c["path"][0][1] == 0 else "b"]
        dst = links[c["path"][-1][0]]["b" if c["path"][-1][1] == 0 else "a"]
        c["src"], c["dst"] = src, dst
        c["alt"] = base.shortest_path(links, len(pops), src, dst, used_links, risk)
        c["protected"] = n in platinum and c["alt"] is not None

    # 1:1 protection reserves bandwidth: size each link for its busy-hour load plus the most
    # protected traffic any single segment cut can switch onto it.
    extra = np.zeros(len(capacity))
    for f in sorted({f for link in links for f in link["fibres"]}):
        dead = {i for i, link in enumerate(links) if f in link["fibres"]}
        added = np.zeros(len(capacity))
        for c in circuits:
            if (c["protected"] and any(i in dead for i, _ in c["path"])
                    and not any(i in dead for i, _ in c["alt"])):
                for i, d in c["alt"]:
                    added[i * 2 + d] += c["mbps"]
        extra = np.maximum(extra, added)
    busy = np.quantile(load, 0.99, axis=1)
    capacity = np.maximum(capacity, (busy + extra) / LIMIT)
    return pops, routers, links, circuits, services, apps, load, capacity, profiles


def build_graph(routers, links, circuits, services, apps):
    base.ONTOLOGY.append(("Logical", "Circuit", "PROTECTED_BY", "AlternatePath",
                          "Pre-provisioned path the network switches to by itself"))
    edges = base.build_graph(routers, links, circuits, services, apps, [])
    for c in circuits:
        if c["protected"]:
            edges.append((f"EDGE-{len(edges) + 1:05d}", "PCE", c["id"], "Circuit", "PROTECTED_BY",
                          c["id"].replace("CKT", "ALT"), "AlternatePath"))
    return edges


def impact_from_graph(edges, segments):
    """FiberSegment <- PhysicalLink <- Circuit <- Service <- Customer. Uses only graph edges."""
    incoming = defaultdict(list)
    for e in edges:
        incoming[(e[5], e[4])].append((e[2], e[3]))
    links = {s for f in segments for s, _ in incoming[(f, "RIDES_ON")]}
    circuits = {s for link in links for s, st in incoming[(link, "TRAVERSES")] if st == "Circuit"}
    services = {s for c in circuits for s, _ in incoming[(c, "USES")]}
    customers = {s for v in services for s, _ in incoming[(v, "SUBSCRIBES_TO")]}
    return links, circuits, services, customers


# ---------------------------------------------------------------------------
# Localisation
# ---------------------------------------------------------------------------
def hypotheses(links):
    """Each fibre segment and the port alarms its cut should raise. Identical signatures are grouped.

    Interface faults are not modelled: they usually drop both ends of a link, so port alarms alone
    cannot separate them from a cut on that link.
    """
    by_segment = defaultdict(set)
    for link in links:
        for f in link["fibres"]:
            by_segment[f].update(port for _, port in link["ends"])
    groups = defaultdict(list)
    for segment, ports in sorted(by_segment.items()):
        groups[frozenset(ports)].append(segment)
    return [(names, ports) for ports, names in groups.items()]


def rank(observed, hyps, n_ports):
    """Posterior over causes, one fault at a time, equal priors."""
    scores = []
    for _, expected in hyps:
        hit = len(expected & observed)
        missed, extra = len(expected) - hit, len(observed) - hit
        quiet = n_ports - len(expected) - extra
        scores.append(hit * np.log(1 - MISS) + missed * np.log(MISS)
                      + extra * np.log(SPURIOUS) + quiet * np.log(1 - SPURIOUS))
    p = np.exp(np.array(scores) - max(scores))
    p /= p.sum()
    return sorted(range(len(hyps)), key=lambda i: -p[i]), p


def vote(observed, hyps):
    """Baseline: the fibre that touches the most alarming ports; ties go to the first one listed."""
    return max(range(len(hyps)), key=lambda i: (len(hyps[i][1] & observed), -i))


def raise_alarms(rng, expected, ports, miss):
    seen = {p for p in sorted(expected) if rng.random() >= miss}
    seen |= {p for p in ports if rng.random() < SPURIOUS}
    return frozenset(seen)


def evaluate_localisation(rng, hyps, ports):
    out = []
    for label, miss, cuts in (("10% of alarms lost", 0.10, 1), ("25% of alarms lost", 0.25, 1),
                              ("40% of alarms lost", 0.40, 1), ("Two cuts at once", 0.10, 2)):
        top1 = top3 = voted = 0
        for _ in range(TRIALS):
            truth = [int(i) for i in rng.choice(len(hyps), cuts, replace=False)]
            expected = set().union(*(hyps[i][1] for i in truth))
            seen = raise_alarms(rng, expected, ports, miss)
            if not seen:
                continue  # nothing was raised, counted as a miss
            order, _ = rank(seen, hyps, len(ports))
            best = order[:3]
            # with two cuts, both must be named to count
            top1 += all(i in order[:cuts] for i in truth)
            top3 += all(i in best for i in truth)
            voted += cuts == 1 and vote(seen, hyps) == truth[0]
        out.append(dict(condition=label, trials=TRIALS, top1=round(top1 / TRIALS, 3), top3=round(top3 / TRIALS, 3),
                        vote=round(voted / TRIALS, 3) if cuts == 1 else None))
    return out


# ---------------------------------------------------------------------------
# Restoration
# ---------------------------------------------------------------------------
def constrained_path(links, src, dst, dead, fits):
    adj = defaultdict(list)
    for i, link in enumerate(links):
        if i not in dead:
            adj[link["a"]].append((link["b"], i, 0))
            adj[link["b"]].append((link["a"], i, 1))
    queue, seen = [(0.0, src, [])], set()
    while queue:
        delay, node, path = heapq.heappop(queue)
        if node == dst:
            return path, delay
        if node in seen:
            continue
        seen.add(node)
        for nxt, i, d in adj[node]:
            if nxt not in seen and fits(i * 2 + d):
                heapq.heappush(queue, (delay + links[i]["prop_ms"], nxt, path + [(i, d)]))
    return None, None


def restore(cut, t, links, circuits, services, load, capacity, profiles, check_capacity=True):
    dead = {i for i, link in enumerate(links) if cut in link["fibres"]}
    hit = [n for n, c in enumerate(circuits) if any(i in dead for i, _ in c["path"])]
    demand = {n: float(circuits[n]["mbps"] * profiles[circuits[n]["phase"]][t]) for n in hit}
    now = load[:, t].astype(float).copy()
    for n in hit:  # traffic leaves the failed path
        for i, d in circuits[n]["path"]:
            now[i * 2 + d] -= demand[n]
    now = np.maximum(now, 0)

    tier = {n: min((TIER_ORDER[s["tier"]] for s in services if s["circuit"] == n), default=2) for n in hit}
    sla = {n: min((s["latency_ms"] for s in services if s["circuit"] == n), default=150) for n in hit}
    result = {}
    for n in hit:  # 1) the network switches protected circuits without any planner
        c = circuits[n]
        if c["protected"] and not any(i in dead for i, _ in c["alt"]):
            for i, d in c["alt"]:
                now[i * 2 + d] += demand[n]
            result[n] = ("protection", c["alt"], "Pre-provisioned path survived the cut")
    for n in sorted((n for n in hit if n not in result), key=lambda n: (tier[n], -demand[n])):
        c, d_mbps = circuits[n], demand[n]
        fits = (lambda k: now[k] + d_mbps <= LIMIT * capacity[k]) if check_capacity else (lambda k: True)
        path, delay = constrained_path(links, c["src"], c["dst"], dead, fits)
        if path is None:
            open_path, _ = constrained_path(links, c["src"], c["dst"], dead, lambda k: True)
            result[n] = ("unrestored", None, "No surviving path" if open_path is None
                         else f"No path with room under {int(LIMIT * 100)}%")
        elif check_capacity and delay > sla[n]:
            result[n] = ("unrestored", None, f"Best path {delay:.0f} ms exceeds {sla[n]} ms objective")
        else:
            for i, d in path:
                now[i * 2 + d] += d_mbps
            result[n] = ("reroute", path, f"{len(path)} hops, {delay:.0f} ms, capacity pass")
    if check_capacity:
        added_to = {i * 2 + d for kind, path, _ in result.values() if kind == "reroute" for i, d in path}
        assert all(now[k] <= LIMIT * capacity[k] + 1e-6 for k in added_to), "planner broke its own limit"
    alive = [k for k in range(len(now)) if k // 2 not in dead]
    util = now[alive] / capacity[alive]
    return dict(dead=dead, hit=hit, result=result, demand=demand, tier=tier,
                max_util=float(util.max()), over_100=int((util > 1.0).sum()))


def evaluate_restoration(rng, links, circuits, services, load, capacity, profiles):
    fibres = sorted({f for link in links for f in link["fibres"]})
    weekdays = [d for d in range(70, 84) if d % 7 < 5]
    total = Counter()
    per_cut = []
    worst_planned = worst_naive = 0.0
    over_planned = over_naive = 0
    reasons = Counter()
    for f in fibres:  # every segment, once, at a random weekday afternoon
        t = int(rng.choice(weekdays)) * base.DAY + int(rng.integers(11 * 60, 17 * 60))
        plan = restore(f, t, links, circuits, services, load, capacity, profiles)
        naive = restore(f, t, links, circuits, services, load, capacity, profiles, check_capacity=False)
        total.update(kind for kind, _, _ in plan["result"].values())
        for kind, _, why in plan["result"].values():
            if kind == "unrestored":
                reasons["delay" if "exceeds" in why else "capacity" if "room" in why else "path"] += 1
        total["affected"] += len(plan["hit"])
        counts = Counter(kind for kind, _, _ in plan["result"].values())
        hit = set(plan["hit"])
        per_cut.append(dict(segment=f, links=len(plan["dead"]), affected=len(hit),
                            customers=len({s["customer"] for s in services if s["circuit"] in hit}),
                            protection=counts["protection"], reroute=counts["reroute"],
                            unrestored=counts["unrestored"]))
        worst_planned, worst_naive = max(worst_planned, plan["max_util"]), max(worst_naive, naive["max_util"])
        over_planned += plan["over_100"]
        over_naive += naive["over_100"]
    a = total["affected"]
    return dict(cuts=len(fibres), affected=a, protection=round(total["protection"] / a, 3),
                reroute=round(total["reroute"] / a, 3), unrestored=round(total["unrestored"] / a, 3),
                worstUtilPlanned=round(worst_planned, 3), worstUtilNaive=round(worst_naive, 3),
                overloadedPlanned=over_planned, overloadedNaive=over_naive,
                unrestoredBy={k: round(v / a, 3) for k, v in reasons.items()},
                worstCuts=sorted(per_cut, key=lambda c: (-c["unrestored"], -c["customers"]))[:8])


def main():
    rng = np.random.default_rng(base.SEED)
    pops, routers, links, circuits, services, apps, load, capacity, profiles = build_network(rng)
    edges = build_graph(routers, links, circuits, services, apps)
    validation = base.validate_graph(edges)
    hyps = hypotheses(links)
    ports = sorted(p for link in links for _, p in link["ends"])
    localisation = evaluate_localisation(np.random.default_rng(1), hyps, ports)
    restoration = evaluate_restoration(np.random.default_rng(2), links, circuits, services, load, capacity, profiles)

    fibres = sorted({f for link in links for f in link["fibres"]})
    on_fibre = {f: [i for i, link in enumerate(links) if f in link["fibres"]] for f in fibres}
    t = 73 * base.DAY + 14 * 60

    def scenario(sid, title, cut, seen, note):
        order, p = rank(seen, hyps, len(ports))
        best = hyps[order[0]][0]
        located = [n for n in best if n.startswith("FIB")]
        plan = restore(cut, t, links, circuits, services, load, capacity, profiles)
        naive = restore(cut, t, links, circuits, services, load, capacity, profiles, check_capacity=False)
        _, g_ckts, g_svcs, g_cust = impact_from_graph(edges, [cut])
        assert len(g_ckts) == len(plan["hit"])  # graph and simulator must agree
        counts = Counter(kind for kind, _, _ in plan["result"].values())
        rows = sorted(plan["result"].items(), key=lambda kv: (kv[1][0] != "unrestored", plan["tier"][kv[0]],
                                                              -plan["demand"][kv[0]]))
        name = ["Platinum", "Gold", "Silver"]
        on_circuit = defaultdict(list)
        for s in services:
            if s["circuit"] in plan["result"]:
                on_circuit[s["circuit"]].append(s)
        severity = {"protection": 0, "reroute": 1, "unrestored": 2}
        who = {}
        for n, svcs in on_circuit.items():
            kind = plan["result"][n][0]
            for s in svcs:
                w = who.setdefault(s["customer"], dict(customer=s["customer"], services=0, tier=2, worst="protection",
                                                       protection=0, reroute=0, unrestored=0))
                w["services"] += 1
                w[kind] += 1
                w["tier"] = min(w["tier"], TIER_ORDER[s["tier"]])
                if severity[kind] > severity[w["worst"]]:
                    w["worst"] = kind
        notify = sorted(who.values(), key=lambda w: (-severity[w["worst"]], w["tier"], -w["services"], w["customer"]))
        for w in notify:
            w["tier"] = name[w["tier"]]
        evidence = []
        for i in order[:3]:
            expected = hyps[i][1]
            evidence.append(dict(expected=len(expected), matched=sorted(expected & seen),
                                 silent=sorted(expected - seen), unexplained=sorted(seen - expected)))
        by_tier = []
        for level in range(3):
            c = Counter(kind for n, (kind, _, _) in plan["result"].items() if plan["tier"][n] == level)
            by_tier.append(dict(tier=name[level], protection=c["protection"], reroute=c["reroute"],
                                unrestored=c["unrestored"]))
        first = next((r for r in rows if on_circuit[r[0]]), None)
        trace = []
        if first:
            n = first[0]
            svc = min(on_circuit[n], key=lambda s: TIER_ORDER[s["tier"]])
            link = next(links[i]["id"] for i, _ in circuits[n]["path"] if i in plan["dead"])
            trace = [["Fibre segment", cut], ["Physical link", link], ["Circuit", circuits[n]["id"]],
                     ["Service", svc["id"]], ["Customer", svc["customer"]],
                     ["Objective", f"{svc['tier']}, {svc['latency_ms']} ms"]]
        via = sorted({links[i]["id"] for kind, path, _ in plan["result"].values() if kind == "reroute"
                      for i, _ in path})
        return dict(
            id=sid, title=title, note=note, cut=cut, correct=cut in best,
            alarms=sorted(seen), expectedAlarms=len({p for i in on_fibre[cut] for _, p in links[i]["ends"]}),
            ranking=[dict(cause=" or ".join(hyps[i][0]), probability=round(float(p[i]) * 100, 1)) for i in order[:3]],
            located=located, cutLinks=[links[i]["id"] for i in plan["dead"]], viaLinks=via,
            impact=dict(circuits=len(g_ckts), services=len(g_svcs), customers=len(g_cust)),
            counts={k: counts.get(k, 0) for k in ("protection", "reroute", "unrestored")},
            maxUtilPlanned=round(plan["max_util"] * 100), maxUtilNaive=round(naive["max_util"] * 100),
            overloadedNaive=naive["over_100"],
            evidence=evidence, notify=notify, byTier=by_tier, trace=trace,
            plan=[dict(circuit=circuits[n]["id"], tier=name[plan["tier"][n]], mbps=round(plan["demand"][n]),
                       services=len(on_circuit[n]), action=kind, reason=why) for n, (kind, _, why) in rows])

    scenarios = []
    # 1) a site duct carrying several links, with one alarm lost
    duct = max((f for f in fibres if "SITE" in f), key=lambda f: (len(on_fibre[f]), f))
    seen = sorted(p for i in on_fibre[duct] for _, p in links[i]["ends"])
    scenarios.append(scenario("duct", "Site duct cut", duct, frozenset(seen[1:]),
                              "One expected alarm is missing, as happens in real alarm streams."))
    # 2) the cut that leaves the most circuits unrestored
    def stranded(f):
        r = restore(f, t, links, circuits, services, load, capacity, profiles)
        return sum(kind == "unrestored" for kind, _, _ in r["result"].values())
    worst = max((f for f in fibres if f != duct), key=stranded)
    scenarios.append(scenario("capacity", "Not everything fits", worst,
                              frozenset(p for i in on_fibre[worst] for _, p in links[i]["ends"]),
                              "The surviving network cannot take all the traffic within limits."))
    # 3) a single long-haul span: two segments look identical from port alarms
    span = "FIB-005-1"
    scenarios.append(scenario("ambiguous", "Cannot pin it down", span,
                              frozenset(p for i in on_fibre[span] for _, p in links[i]["ends"]),
                              "Segments in series raise the same alarms. An optical time-domain reflectometer "
                              "(OTDR) test is needed to find which one."))

    what_if = {}
    for f in fibres:  # every segment at the same weekday afternoon, for the clickable map
        plan = restore(f, t, links, circuits, services, load, capacity, profiles)
        naive = restore(f, t, links, circuits, services, load, capacity, profiles, check_capacity=False)
        _, ck, sv, cu = impact_from_graph(edges, [f])
        kinds = Counter(kind for kind, _, _ in plan["result"].values())
        same = next(names for names, ports_ in hyps if f in names)
        what_if[f] = dict(
            cutLinks=sorted(links[i]["id"] for i in plan["dead"]),
            viaLinks=sorted({links[i]["id"] for kind, path, _ in plan["result"].values() if kind == "reroute"
                             for i, _ in path}),
            circuits=len(ck), services=len(sv), customers=len(cu), protection=kinds["protection"],
            reroute=kinds["reroute"], unrestored=kinds["unrestored"], maxPlanned=round(plan["max_util"] * 100),
            maxNaive=round(naive["max_util"] * 100), lookalikes=[n for n in same if n != f])

    angle = [2 * np.pi * i / len(pops) - np.pi / 2 for i in range(len(pops))]
    result = dict(
        synthetic=True,
        network=dict(pops=len(pops), links=len(links), segments=len(fibres), circuits=len(circuits),
                     protected=sum(c["protected"] for c in circuits)),
        graph=dict(edges=len(edges), validation=validation),
        map=dict(pops=[dict(name=p, x=round(float(160 + 125 * np.cos(a)), 1),
                            y=round(float(160 + 125 * np.sin(a)), 1)) for p, a in zip(pops, angle)],
                 links=[dict(id=link["id"], a=link["a"], b=link["b"]) for link in links]),
        ontology=base.ontology_usage(edges), answers=len(hyps), whatIf=what_if,
        limit=LIMIT, missAssumed=MISS, localisation=localisation, restoration=restoration, scenarios=scenarios,
    )
    data = HERE / "data"
    data.mkdir(parents=True, exist_ok=True)
    with open(data / "kg_relationships.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Edge_ID", "Source_System", "Source_ID", "Source_Type", "Relationship", "Target_ID",
                    "Target_Type", "Synthetic"])
        w.writerows([*e, "YES"] for e in edges)
    with open(data / "ontology_schema.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Domain", "Source_Class", "Predicate", "Target_Class", "Meaning"])
        w.writerows(base.ONTOLOGY)
    out = REPO / "src" / "lib" / "aiops" / "fibre-cut-data.json"
    out.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")

    print(json.dumps({k: result[k] for k in ("network", "graph", "localisation", "restoration")}, indent=1))
    for s in scenarios:
        print(s["id"], s["cut"], s["correct"], s["ranking"][:2], s["impact"], s["counts"],
              s["maxUtilPlanned"], s["maxUtilNaive"], s["overloadedNaive"])


if __name__ == "__main__":
    main()
