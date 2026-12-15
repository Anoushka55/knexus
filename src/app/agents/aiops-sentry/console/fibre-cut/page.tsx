"use client";

import { useState } from "react";
import { Card } from "@/components/aiops/primitives";
import { Footnote, Steps, Table, Tabs, type Step } from "@/components/aiops/detail";
import { DiscoveryRun, NetworkExplorer } from "@/components/aiops/explore";
import { TopologyMap } from "@/components/aiops/topology-map";
import raw from "@/lib/aiops/fibre-cut-data.json";
import topo from "@/lib/aiops/topology-data.json";

// Everything on this screen comes from usecases/fibre-cut/restore.py.
// The data is generated; see usecases/fibre-cut/README.md.

type Outcome = "protection" | "reroute" | "unrestored";
type Scenario = {
  id: string;
  title: string;
  note: string;
  cut: string;
  correct: boolean;
  alarms: string[];
  ranking: { cause: string; probability: number }[];
  evidence: { expected: number; matched: string[]; silent: string[]; unexplained: string[] }[];
  cutLinks: string[];
  viaLinks: string[];
  impact: { circuits: number; services: number; customers: number };
  counts: Record<Outcome, number>;
  byTier: ({ tier: string } & Record<Outcome, number>)[];
  notify: ({ customer: string; tier: string; services: number; worst: Outcome } & Record<Outcome, number>)[];
  trace: string[][];
  maxUtilPlanned: number;
  maxUtilNaive: number;
  overloadedNaive: number;
  plan: { circuit: string; tier: string; mbps: number; services: number; action: Outcome; reason: string }[];
};

const scenarios = raw.scenarios as unknown as Scenario[];
const r = raw.restoration;
const pct = (v: number) => `${Math.round(v * 100)}%`;
const ACTION: Record<Outcome, string> = {
  protection: "Restored by protection",
  reroute: "Reroute proposed",
  unrestored: "Not restored",
};
const CUSTOMER: Record<Outcome, string> = {
  protection: "All traffic restored by protection",
  reroute: "Waiting for reroute approval",
  unrestored: "Some traffic cannot be restored",
};
const TABS = [
  "Incident view",
  "Try any cut",
  "Affected customers",
  "Discovery",
  "Network and ontology",
  "How it works",
  "Accuracy and weak points",
];
const FILTERS = ["all", "unrestored", "reroute", "protection"] as const;

const steps: Step[] = [
  {
    title: "Alarms arrive",
    plain: "When a fibre is cut, the ports at both ends of every link on it lose signal. Some alarms go missing.",
    takes: "Port alarms",
    gives: "The set of ports that are complaining",
    live: "gNMI on-change, SNMP traps, syslog, optical alarms",
  },
  {
    title: "Work out which fibre broke",
    plain: "For each fibre segment, compare the alarms it should raise with the alarms seen, and rank them.",
    takes: "Alarms and the fibre-to-link map",
    gives: `Top 3 causes with a score, from ${raw.answers} distinguishable answers`,
    live: "Same method; an OTDR test gives the distance to the break",
  },
  {
    title: "Trace who is hit",
    plain: "Follow the knowledge graph from the fibre to links, circuits, services and customers.",
    takes: "The located segment and the graph",
    gives: "Every affected customer and service level",
    live: "Graph query against live inventory",
  },
  {
    title: "Let protection act",
    plain: "Circuits with a ready-made backup path switch by themselves. No AI is involved here.",
    takes: `${raw.network.protected} of ${raw.network.circuits} circuits are protected`,
    gives: "Traffic already moved",
    live: "OTN or MPLS protection switching",
  },
  {
    title: "Plan the rest",
    plain: `Find a route for each remaining circuit, most important first, without loading any link above ${pct(raw.limit)}.`,
    takes: "Spare capacity and service-level delay limits",
    gives: "Proposed reroutes, and a list of what will not fit",
    live: "Path computation engine",
  },
  {
    title: "A person approves",
    plain: "The engineer sees the plan and the customers that need a call before anything changes.",
    takes: "The plan",
    gives: "Approved reroutes and a notification list",
    live: "Change ticket, then controller push",
  },
];

export default function FibreCut() {
  const [tab, setTab] = useState(TABS[0]);
  const [id, setId] = useState(scenarios[0]?.id);
  const [approved, setApproved] = useState(false);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const s = scenarios.find((x) => x.id === id) ?? scenarios[0];
  const total = s.impact.circuits;
  const restored = s.counts.protection + (approved ? s.counts.reroute : 0);
  const action = (a: Outcome) => (a === "reroute" && approved ? "Reroute approved" : ACTION[a]);
  const colour = (a: Outcome) => (a === "unrestored" ? "text-crimson" : "text-teal");

  return (
    <div className="p-5 space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-navy">Fibre Cut Detection and Traffic Restoration</h1>
        <p className="text-xs text-muted-foreground mt-0.5">
          Alarms → locate the cut → customer impact → protection → capacity-checked reroute → approval
        </p>
      </div>

      <Tabs tabs={TABS} value={tab} onChange={setTab} />

      {(tab === "Incident view" || tab === "Affected customers") && (
        <div className="flex flex-wrap gap-2">
          {scenarios.map((x) => (
            <button
              key={x.id}
              onClick={() => {
                setId(x.id);
                setApproved(false);
              }}
              className={`h-8 px-3 text-xs rounded-full border ${
                x.id === s.id ? "bg-navy text-white border-navy" : "bg-surface border-border"
              }`}
            >
              {x.title}
            </button>
          ))}
          <span className="text-[11px] text-muted-foreground self-center">{s.note}</span>
        </div>
      )}

      {tab === TABS[0] && (
        <div className="grid grid-cols-12 gap-4">
          <div className="col-span-12 xl:col-span-5 space-y-4">
            <Card title="Backbone" subtitle={`${raw.network.pops} PoPs · ${raw.network.links} links`}>
              <TopologyMap
                onOpen={() => setTab("Network and ontology")}
                styleFor={(l) =>
                  s.cutLinks.includes(l)
                    ? { color: "var(--crimson)", width: 3, dash: "5 4" }
                    : approved && s.viaLinks.includes(l)
                      ? { color: "var(--teal)", width: 2.6 }
                      : undefined
                }
              />
              <div className="flex flex-wrap gap-4 text-[11px] text-muted-foreground mt-2">
                <span className="text-crimson">- - Cut links ({s.cutLinks.join(", ")})</span>
                {approved && <span className="text-teal">— Carrying rerouted traffic</span>}
              </div>
            </Card>

            <Card title="Where is the cut?" subtitle={`${s.alarms.length} port alarms received`}>
              <Table
                head={["Likely cause", "Score", "Alarms that fit", "Silent ports", "Unexplained"]}
                mono={[0]}
                rows={s.ranking.map((h, i) => [
                  i === 0 ? <b key="c">{h.cause}</b> : h.cause,
                  `${h.probability}%`,
                  `${s.evidence[i].matched.length} of ${s.evidence[i].expected}`,
                  s.evidence[i].silent.length,
                  s.evidence[i].unexplained.length,
                ])}
              />
              <p className="text-[11px] text-muted-foreground mt-2">
                Received: <span className="font-mono">{s.alarms.join(", ")}</span>. Actual cut in this example:{" "}
                <span className="font-mono">{s.cut}</span> ({s.correct ? "in the top answer" : "not in the top answer"}
                ). Scores assume one cut and {pct(raw.missAssumed)} lost alarms.
              </p>
            </Card>

            <Card title="One customer, traced" subtitle="Path through the knowledge graph">
              <ol className="text-xs space-y-1">
                {s.trace.map(([kind, name]) => (
                  <li key={kind} className="flex justify-between gap-3 border-t border-border pt-1 first:border-0">
                    <span className="text-muted-foreground">{kind}</span>
                    <span className="font-mono">{name}</span>
                  </li>
                ))}
              </ol>
            </Card>
          </div>

          <div className="col-span-12 xl:col-span-7 space-y-4">
            <Card title="Impact and restoration" subtitle="Traced through the knowledge graph">
              <div className="grid grid-cols-4 gap-2 mb-3">
                <Stat label="Circuits hit" value={s.impact.circuits} />
                <Stat label="Services" value={s.impact.services} />
                <Stat label="Customers" value={s.impact.customers} />
                <Stat label="Circuits restored" value={`${restored}/${total}`} />
              </div>
              <div className="h-2 flex rounded-aiops-sm overflow-hidden border border-border bg-background">
                <div className="bg-navy" style={{ width: `${(s.counts.protection / total) * 100}%` }} />
                {approved && <div className="bg-teal" style={{ width: `${(s.counts.reroute / total) * 100}%` }} />}
              </div>
              <p className="text-xs mt-2">
                Protection restored <b>{s.counts.protection}</b> without waiting. The planner proposes{" "}
                <b>{s.counts.reroute}</b> reroutes. <b className="text-crimson">{s.counts.unrestored}</b> cannot be
                restored within limits and need notification.
              </p>
              <div className="my-3">
                <Table
                  head={["Service tier", "By protection", "By reroute", "Not restored"]}
                  rows={s.byTier.map((t) => [t.tier, t.protection, t.reroute, t.unrestored])}
                />
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <button
                  onClick={() => setApproved(!approved)}
                  className="h-8 px-3 text-xs rounded-aiops-sm bg-navy text-white"
                >
                  {approved ? "Undo" : "Approve reroutes"}
                </button>
                <span className="text-[11px] text-muted-foreground">
                  Highest link load: {s.maxUtilPlanned}% with this plan, {s.maxUtilNaive}% with shortest-path
                  rerouting ({s.overloadedNaive} links over 100%).
                </span>
              </div>
            </Card>

            <Card title="Restoration plan" subtitle={`${s.plan.length} circuits`}>
              <div className="flex flex-wrap gap-1 mb-2">
                {FILTERS.map((f) => (
                  <button
                    key={f}
                    onClick={() => setFilter(f)}
                    className={`h-7 px-2.5 text-[11px] rounded-full border ${
                      filter === f ? "bg-navy text-white border-navy" : "border-border"
                    }`}
                  >
                    {f === "all" ? "All" : ACTION[f]} ({f === "all" ? s.plan.length : s.counts[f]})
                  </button>
                ))}
              </div>
              <Table
                key={`${s.id}-${filter}`}
                head={["Circuit", "Tier", "Mbps", "Services", "Action", "Reason"]}
                mono={[0]}
                limit={12}
                rows={s.plan
                  .filter((p) => filter === "all" || p.action === filter)
                  .map((p) => [
                    p.circuit,
                    p.tier,
                    p.mbps,
                    p.services,
                    <span key="a" className={colour(p.action)}>
                      {action(p.action)}
                    </span>,
                    p.reason,
                  ])}
              />
            </Card>
          </div>
        </div>
      )}

      {tab === "Try any cut" && <WhatIf />}
      {tab === "Discovery" && <DiscoveryRun />}
      {tab === "Network and ontology" && <NetworkExplorer />}

      {tab === "Affected customers" && (
        <Card title="Who needs to hear from us" subtitle={`${s.notify.length} customers · worst affected first`}>
          <Table
            key={s.id}
            head={["Customer", "Highest tier", "Services hit", "Protected", "Reroute", "Not restored", "Status"]}
            mono={[0]}
            limit={20}
            rows={s.notify.map((c) => [
              c.customer,
              c.tier,
              c.services,
              c.protection,
              c.reroute,
              c.unrestored,
              <span key="s" className={colour(c.worst)}>
                {c.worst === "reroute" && approved ? "Reroute approved" : CUSTOMER[c.worst]}
              </span>,
            ])}
          />
          <Footnote />
        </Card>
      )}

      {tab === "How it works" && (
        <div className="space-y-4">
          <p className="text-sm max-w-3xl">
            In one line: when a fibre is cut, say where, say who is hurt, and get as much traffic back as the network
            can safely carry.
          </p>
          <Steps steps={steps} />
          <Card title="Topology and ontology" subtitle={`${raw.graph.edges.toLocaleString()} relationships`}>
            <Table
              head={["From", "Relationship", "To", "Meaning", "Count", "Source system"]}
              rows={raw.ontology.map((o) => [
                o.source,
                <b key="p">{o.predicate}</b>,
                o.target,
                o.meaning,
                o.edges.toLocaleString(),
                o.system,
              ])}
            />
          </Card>
          <Card title="Graph quality checks" subtitle="Run before the graph is used">
            <Table head={["Rule", "Violations"]} rows={raw.graph.validation.map((v) => [v.check, v.violations])} />
          </Card>
        </div>
      )}

      {tab === "Accuracy and weak points" && (
        <div className="space-y-4">
          <div className="grid grid-cols-12 gap-4">
            <Card
              title="How often the cut is located"
              subtitle={`${raw.localisation[0].trials.toLocaleString()} trials each`}
              className="col-span-12 xl:col-span-7"
            >
              <Table
                head={["Condition", "Right first answer", "In top 3", "Simple alarm count"]}
                rows={raw.localisation.map((l) => [
                  l.condition,
                  pct(l.top1),
                  pct(l.top3),
                  l.vote === null ? "not scored" : pct(l.vote),
                ])}
              />
              <p className="text-xs mt-2">
                The probability scorer does no better than counting alarms. It adds a confidence figure, not accuracy,
                and that figure has not been checked. Segments with identical alarms count as one answer.
              </p>
            </Card>

            <Card title="Every segment cut once" subtitle={`${r.cuts} cuts`} className="col-span-12 xl:col-span-5">
              <ul className="text-xs space-y-1.5">
                <Row label="Restored by protection, no approval" value={pct(r.protection)} />
                <Row label="Restorable by approved reroute" value={pct(r.reroute)} />
                <Row label="Not restorable: no capacity" value={pct(r.unrestored)} />
                <Row label="Links over 100%, with this method" value={String(r.overloadedPlanned)} />
                <Row label="Links over 100%, shortest-path rerouting" value={String(r.overloadedNaive)} />
              </ul>
              <p className="text-[11px] text-muted-foreground mt-2">
                The planner never adds traffic above {pct(raw.limit)}. The {r.overloadedPlanned} overloads with this
                method come from protection switching during a traffic surge, which has no capacity check.
              </p>
            </Card>
          </div>

          <Card title="Weakest fibres" subtitle="Where a single cut leaves the most traffic down">
            <Table
              head={["Segment", "Links on it", "Circuits hit", "Customers", "Protected", "Reroute", "Not restored"]}
              mono={[0]}
              rows={r.worstCuts.map((c) => [
                c.segment,
                c.links,
                c.affected,
                c.customers,
                c.protection,
                c.reroute,
                <b key="u" className="text-crimson">
                  {c.unrestored}
                </b>,
              ])}
            />
            <p className="text-[11px] text-muted-foreground mt-2">
              Each segment is cut at one random weekday time, so counts differ from the examples when traffic differs.
              These are candidates for extra capacity or a second route.
            </p>
          </Card>
          <Footnote />
        </div>
      )}
    </div>
  );
}

type Trial = {
  cutLinks: string[];
  viaLinks: string[];
  circuits: number;
  services: number;
  customers: number;
  protection: number;
  reroute: number;
  unrestored: number;
  maxPlanned: number;
  maxNaive: number;
  lookalikes: string[];
};
const trials = raw.whatIf as unknown as Record<string, Trial>;
const topoLinks = topo.links as unknown as Record<string, { fibres: string[] }>;
const ducts = (link: string) => Object.keys(trials).filter((f) => trials[f].cutLinks.includes(link));

function WhatIf() {
  const [link, setLink] = useState("LNK-010");
  const [fibre, setFibre] = useState(() => ducts("LNK-010")[0]);
  const [fix, setFix] = useState(true);
  const t = trials[fibre];
  const pick = (kind: "link" | "pop", id: string) => {
    if (kind !== "link" || !topoLinks[id]) return;
    setLink(id);
    setFibre(ducts(id)[0]);
  };
  const back = t.protection + (fix ? t.reroute : 0);

  return (
    <div className="grid grid-cols-12 gap-4">
      <Card title="Cut any fibre" subtitle="Click a link on the map" className="col-span-12 xl:col-span-6">
        <TopologyMap
          selected={link}
          onSelect={pick}
          styleFor={(l) =>
            t.cutLinks.includes(l)
              ? { color: "var(--crimson)", width: 3, dash: "5 4" }
              : fix && t.viaLinks.includes(l)
                ? { color: "var(--teal)", width: 2.6 }
                : undefined
          }
        />
      </Card>
      <Card title={`If ${fibre} is cut`} subtitle={`Fibre under ${link}`} className="col-span-12 xl:col-span-6">
        <div className="flex flex-wrap gap-1 mb-3">
          {ducts(link).map((f) => (
            <button
              key={f}
              onClick={() => setFibre(f)}
              className={`h-7 px-2.5 text-[11px] font-mono rounded-full border ${f === fibre ? "bg-navy text-white border-navy" : "border-border"}`}
            >
              {f}
            </button>
          ))}
        </div>
        <div className="grid grid-cols-4 gap-2 mb-3">
          <Stat label="Links down" value={t.cutLinks.length} />
          <Stat label="Circuits" value={t.circuits} />
          <Stat label="Services" value={t.services} />
          <Stat label="Customers" value={t.customers} />
        </div>
        <div className="h-3 flex rounded-aiops-sm overflow-hidden border border-border bg-background">
          <div className="bg-navy transition-all duration-500" style={{ width: `${(t.protection / t.circuits) * 100}%` }} />
          <div className="bg-teal transition-all duration-500" style={{ width: `${fix ? (t.reroute / t.circuits) * 100 : 0}%` }} />
        </div>
        <p className="text-xs mt-2">
          <b>{back}</b> of {t.circuits} circuits back: {t.protection} by protection, {t.reroute} by reroute.{" "}
          <b className="text-crimson">{t.unrestored}</b> cannot be placed.
        </p>
        <label className="flex items-center gap-2 text-xs mt-3">
          <input type="checkbox" checked={fix} onChange={(e) => setFix(e.target.checked)} />
          Apply the planned reroutes
        </label>
        <p className="text-xs mt-3">
          Highest link load: <b>{t.maxPlanned}%</b> with this plan, <b>{t.maxNaive}%</b> with shortest-path rerouting.
        </p>
        <p className="text-[11px] text-muted-foreground mt-2">
          {t.lookalikes.length
            ? `Port alarms cannot tell this cut apart from ${t.lookalikes.join(", ")}.`
            : "Port alarms are unique to this segment."}
        </p>
      </Card>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="border border-border rounded-aiops-sm p-2">
      <div className="text-lg font-semibold text-navy tabular-nums">{value}</div>
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <li className="flex justify-between gap-3">
      <span>{label}</span>
      <b className="tabular-nums">{value}</b>
    </li>
  );
}
