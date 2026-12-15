"use client";

import { useEffect, useState } from "react";
import topo from "@/lib/aiops/topology-data.json";
import discovery from "@/lib/aiops/discovery-data.json";

type Link = { a: number; b: number; ports: string[]; fibres: string[]; delayMs: number; confirmedBy: string[] };
const links = topo.links as unknown as Record<string, Link>;
const routers = topo.routers as unknown as Record<string, string>;
const circuits = topo.circuits as unknown as Record<string, string[]>;
const services = topo.services as unknown as Record<string, [string, string, string, number]>;
const raw = discovery.perLink as unknown as Record<string, { raw: string[][] }>;

export type Cls =
  | "PoP" | "Router" | "Port" | "PhysicalLink" | "FiberSegment" | "SharedRiskGroup"
  | "Circuit" | "EnterpriseService" | "EnterpriseCustomer" | "SLA";
export type NodeRef = { cls: Cls; id: string };
type Edge = { from: NodeRef; rel: string; to: NodeRef; source: string };

const key = (n: NodeRef) => `${n.cls}|${n.id}`;
const n = (cls: Cls, id: string): NodeRef => ({ cls, id });
const sla = (tier: string) => `SLA-${tier.toUpperCase()}`;

const ALL: Edge[] = [];
const add = (from: NodeRef, rel: string, to: NodeRef, source: string) => ALL.push({ from, rel, to, source });
Object.entries(routers).forEach(([r, pop]) => add(n("Router", r), "LOCATED_AT", n("PoP", pop), "NMS inventory"));
Object.entries(links).forEach(([id, l]) => {
  l.ports.forEach((p) => {
    const r = p.slice(0, p.lastIndexOf("-"));
    add(n("PhysicalLink", id), "ENDS_ON", n("Port", p), "LLDP via gNMI");
    add(n("Port", p), "PART_OF", n("Router", r), "LLDP via gNMI");
    add(n("PhysicalLink", id), "CONNECTS", n("Router", r), "BGP-LS");
  });
  l.fibres.forEach((f) => add(n("PhysicalLink", id), "RIDES_ON", n("FiberSegment", f), "Optical NMS"));
});
Array.from(new Set(Object.values(links).flatMap((l) => l.fibres))).forEach((f) =>
  add(n("FiberSegment", f), "BELONGS_TO_SRLG", n("SharedRiskGroup", f.replace("FIB", "SRLG")), "Optical NMS"),
);
Object.entries(circuits).forEach(([c, hops]) =>
  hops.forEach((h) => add(n("Circuit", c), "TRAVERSES", n("PhysicalLink", h), "PCE / provisioning")),
);
Object.entries(services).forEach(([s, [c, cust, tier]]) => {
  add(n("EnterpriseService", s), "USES", n("Circuit", c), "Service inventory");
  add(n("EnterpriseCustomer", cust), "SUBSCRIBES_TO", n("EnterpriseService", s), "CRM");
  add(n("EnterpriseService", s), "GOVERNED_BY", n("SLA", sla(tier)), "CRM");
});

const NEIGHBOURS = new Map<string, Edge[]>();
ALL.forEach((e) => {
  for (const end of [e.from, e.to]) {
    const k = key(end);
    if (!NEIGHBOURS.has(k)) NEIGHBOURS.set(k, []);
    NEIGHBOURS.get(k)!.push(e);
  }
});
const around = (node: NodeRef) => NEIGHBOURS.get(key(node)) ?? [];
const other = (e: Edge, node: NodeRef) => (key(e.from) === key(node) ? e.to : e.from);

// column, lane (0 = logical chain, 1 = optical and commercial), colour
const PLACE: Record<Cls, [number, number, string]> = {
  PoP: [0, 0, "var(--navy)"],
  Router: [1, 0, "var(--navy)"],
  Port: [2, 0, "var(--navy)"],
  PhysicalLink: [3, 0, "var(--navy)"],
  Circuit: [4, 0, "var(--blue)"],
  EnterpriseService: [5, 0, "var(--teal)"],
  EnterpriseCustomer: [6, 0, "var(--crimson)"],
  SharedRiskGroup: [1, 1, "var(--amber)"],
  FiberSegment: [2, 1, "var(--amber)"],
  SLA: [6, 1, "var(--crimson)"],
};

/** Add up to `per` unseen neighbours of each class. */
function grow(shown: NodeRef[], node: NodeRef, per: number) {
  const have = new Set(shown.map(key));
  const count: Record<string, number> = {};
  const next = [...shown];
  around(node).forEach((e) => {
    const o = other(e, node);
    if (have.has(key(o)) || (count[o.cls] ?? 0) >= per) return;
    count[o.cls] = (count[o.cls] ?? 0) + 1;
    have.add(key(o));
    next.push(o);
  });
  return next;
}

function start(root: NodeRef) {
  let shown = grow([root], root, 4);
  if (root.cls === "PhysicalLink") {
    const circuit = shown.find((x) => x.cls === "Circuit");
    const port = shown.find((x) => x.cls === "Port");
    const fibre = shown.find((x) => x.cls === "FiberSegment");
    if (port) shown = grow(shown, port, 1);
    const router = shown.find((x) => x.cls === "Router");
    if (router) shown = grow(shown, router, 1);
    if (fibre) shown = grow(shown, fibre, 1);
    if (circuit) shown = grow(shown, circuit, 2);
    const service = shown.find((x) => x.cls === "EnterpriseService");
    if (service) shown = grow(shown, service, 1);
  }
  return shown;
}

function facts(node: NodeRef): [string, string][] {
  if (node.cls === "PhysicalLink") {
    const l = links[node.id];
    return [["Delay", `${l.delayMs} ms`], ["Confirmed by", l.confirmedBy.join(", ")]];
  }
  if (node.cls === "EnterpriseService") {
    const s = services[node.id];
    return [["Tier", s[2]], ["Latency objective", `${s[3]} ms`]];
  }
  return [];
}

export function OntologyGraph({ root }: { root: NodeRef }) {
  const [shown, setShown] = useState<NodeRef[]>(() => start(root));
  const [pick, setPick] = useState<NodeRef>(root);
  useEffect(() => {
    setShown(start(root));
    setPick(root);
  }, [root.cls, root.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const at: Record<string, { x: number; y: number }> = {};
  const lanes = [0, 1].map((lane) => {
    const perColumn: Record<number, number> = {};
    shown.forEach((node) => {
      const [col, l] = PLACE[node.cls];
      if (l !== lane) return;
      at[key(node)] = { x: 6 + col * 144, y: perColumn[col] ?? 0 };
      perColumn[col] = (perColumn[col] ?? 0) + 1;
    });
    return Math.max(1, ...Object.values(perColumn));
  });
  shown.forEach((node) => {
    const lane = PLACE[node.cls][1];
    at[key(node)].y = 28 + at[key(node)].y * 32 + (lane ? lanes[0] * 32 + 20 : 0);
  });
  const height = 28 + (lanes[0] + lanes[1]) * 32 + 30;
  const edges = ALL.filter((e) => at[key(e.from)] && at[key(e.to)]);
  const rel = around(pick);
  const link = pick.cls === "PhysicalLink" ? raw[pick.id] : null;
  const hidden = new Set(rel.map((e) => key(other(e, pick))).filter((k) => !at[k])).size;

  return (
    <div className="grid grid-cols-12 gap-3">
      <div className="col-span-12 xl:col-span-9 overflow-x-auto">
        <div className="flex justify-between text-[11px] text-muted-foreground mb-1">
          <span>Click a box for its facts · double-click to expand its connections</span>
          <button className="underline" onClick={() => setShown(start(root))}>
            Collapse
          </button>
        </div>
        <svg viewBox={`0 0 1010 ${height}`} className="w-full min-w-[760px] select-none">
          {["PoP", "Router", "Port", "Physical link", "Circuit", "Service", "Customer"].map((h, i) => (
            <text key={h} x={6 + i * 144 + 62} y={14} textAnchor="middle" fontSize="10" fill="var(--muted-foreground)">
              {h}
            </text>
          ))}
          {edges.map((e, i) => {
            const a = at[key(e.from)];
            const b = at[key(e.to)];
            const hot = key(e.from) === key(pick) || key(e.to) === key(pick);
            const x1 = a.x + (a.x < b.x ? 124 : a.x > b.x ? 0 : 62);
            const x2 = b.x + (a.x < b.x ? 0 : a.x > b.x ? 124 : 62);
            return (
              <g key={i}>
                <line
                  x1={x1}
                  y1={a.y + 12}
                  x2={x2}
                  y2={b.y + 12}
                  stroke={hot ? "var(--navy)" : "var(--border)"}
                  strokeWidth={hot ? 1.6 : 1}
                />
                {hot && (
                  <text x={(x1 + x2) / 2} y={(a.y + b.y) / 2 + 9} textAnchor="middle" fontSize="8" fill="var(--navy)">
                    {e.rel}
                  </text>
                )}
              </g>
            );
          })}
          {shown.map((node) => {
            const p = at[key(node)];
            const on = key(node) === key(pick);
            const colour = PLACE[node.cls][2];
            return (
              <g
                key={key(node)}
                className="cursor-pointer"
                onClick={() => setPick(node)}
                onDoubleClick={() => {
                  setPick(node);
                  setShown((s) => grow(s, node, 5));
                }}
              >
                <title>
                  {node.cls} {node.id}
                </title>
                <rect x={p.x} y={p.y} width="124" height="24" rx="5" fill={on ? colour : "var(--surface)"} stroke={colour} />
                <text x={p.x + 62} y={p.y + 16} textAnchor="middle" fontSize="10" fill={on ? "#fff" : "currentColor"}>
                  {node.id}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <aside className="col-span-12 xl:col-span-3 h-[480px] overflow-auto border border-border rounded-aiops-sm p-3 text-xs space-y-2">
        <div>
          <div className="text-[10px] uppercase text-muted-foreground">Ontology class: {pick.cls}</div>
          <div className="font-mono font-semibold">{pick.id}</div>
        </div>
        {facts(pick).map(([k, v]) => (
          <div key={k} className="flex justify-between gap-2">
            <span className="text-muted-foreground">{k}</span>
            <span className="text-right">{v}</span>
          </div>
        ))}
        <div className="text-teal">
          {hidden ? `${hidden} more connected: double-click the box to show them` : "All its connections are on screen"}
        </div>
        <div className="text-[10px] uppercase text-muted-foreground">{rel.length} relationships</div>
        <ul className="max-h-48 overflow-auto space-y-1">
          {rel.slice(0, 40).map((e, i) => (
            <li key={i}>
              <span className="font-mono">{e.from.id}</span> <b>{e.rel}</b> <span className="font-mono">{e.to.id}</span>
              <span className="text-[10px] text-muted-foreground"> · {e.source}</span>
            </li>
          ))}
          {rel.length > 40 && <li className="text-muted-foreground">and {rel.length - 40} more</li>}
        </ul>
        {link && (
          <div>
            <div className="text-[10px] uppercase text-muted-foreground mb-1">Discovered from these records</div>
            {link.raw.map(([feed, text], i) => (
              <div key={i} className="mb-1">
                <div className="text-[10px] text-muted-foreground">{feed}</div>
                <code className="block text-[10px] break-all bg-background rounded-aiops-sm p-1">{text}</code>
              </div>
            ))}
          </div>
        )}
      </aside>
    </div>
  );
}
