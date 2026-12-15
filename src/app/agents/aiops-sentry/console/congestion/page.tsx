"use client";

import { useState } from "react";
import { Card, Pill } from "@/components/aiops/primitives";
import { Footnote, Steps, Table, Tabs, type Step } from "@/components/aiops/detail";
import { DiscoveryRun, NetworkExplorer } from "@/components/aiops/explore";
import { TimeChart } from "@/components/aiops/time-chart";
import raw from "@/lib/aiops/congestion-data.json";

// Everything on this screen comes from usecases/predictive-congestion/pipeline.py.
// The data is generated; see usecases/predictive-congestion/README.md.

type Series = { offset: number[]; util: number[]; risk: number[]; utilAfter?: number[] };
type Check = { circuit: string; mbps: number; ok: boolean; reason: string };
type Scenario = {
  id: string;
  title: string;
  linkId: string;
  interface: string;
  alertOffset: number | null;
  episodeOffset: number | null;
  probability?: number;
  utilNow?: number;
  p90?: number;
  projected?: number;
  movedCircuits?: number;
  movedMbps?: number;
  checks?: Check[];
  violationBefore?: number;
  violationAfter?: number;
  series: Series;
  impact: {
    circuits: number;
    services: number;
    customers: number;
    bySla: Record<string, number>;
    rows: { circuit: string; service: string; customer: string; sla: string }[];
  };
};
type Score = {
  episodes: number;
  recall: number;
  recall_predictable: number;
  precision: number;
  recall_ci: number[];
  precision_ci: number[];
  median_lead_min: number;
  false_alerts_per_day_per_100: number;
};

const scenarios = raw.scenarios as unknown as Scenario[];
const models = raw.models as unknown as Record<string, Score>;
const chosen = "Gradient boosted trees";
const RECALL_TARGET = 0.7;
const pct = (v: number) => `${Math.round(v * 100)}%`;

const discovery = [
  ["Routing topology", "BGP-LS from route reflectors", "On change"],
  ["Ports and neighbours", "gNMI / NETCONF, LLDP", "On change, daily reconcile"],
  ["Fibre and shared-risk groups", "Optical NMS export", "Daily"],
  ["Services, customers, SLAs", "Service inventory, CRM", "Daily"],
  ["Counters and queue drops", "gNMI streaming", "10–30 s"],
  ["Path latency and loss", "STAMP probes", "10–60 s"],
];

const detail = raw.detail;
const net = raw.network;
const def = raw.definition;
const TABS = [
  "Incident view",
  "Discovery",
  "Network and ontology",
  "How it works",
  "Model and results",
  `All alerts (${detail.alerts.length})`,
];

const steps: Step[] = [
  {
    title: "Find the network",
    plain: "Build an up-to-date list of routers, ports, links, fibres, circuits and customer services.",
    takes: "Routing tables, device configuration, optical and service inventories",
    gives: `${net.pops} PoPs, ${net.routers} routers, ${net.links} links, ${net.circuits} circuits, ${net.services} services`,
    live: "BGP-LS, LLDP, gNMI / NETCONF, optical NMS, CRM",
  },
  {
    title: "Connect it as a knowledge graph",
    plain: "Store each object as a node and each dependency as a link, so one query goes from a port to a customer.",
    takes: "The discovered objects",
    gives: `${raw.graph.edges.toLocaleString()} typed relationships, checked by ${raw.graph.validation.length} rules`,
    live: "Graph database, refreshed when the network changes",
  },
  {
    title: "Watch every direction of every link",
    plain: "Read how full each link is, how long packets wait and how many are lost.",
    takes: `${net.directed} link directions, one sample a minute for ${net.days} days`,
    gives: "17 inputs per link per minute",
    live: "gNMI streaming telemetry and STAMP probes",
  },
  {
    title: "Forecast trouble",
    plain: `A model estimates the risk that a violation starts in the next ${def.leadMax} minutes. A second one forecasts utilisation 30 minutes ahead.`,
    takes: "The 17 inputs",
    gives: `An alert when risk stays at or above ${pct(def.threshold)} for two minutes`,
    live: "Scored every minute; retrained on a schedule and when drift appears",
  },
  {
    title: "Find who is exposed",
    plain: "Follow the graph from the risky link to the circuits, services, customers and their service levels.",
    takes: "The alert and the graph",
    gives: "A list of exposed customers, highest tier first",
    live: "Same query against the live graph",
  },
  {
    title: "Test a fix before touching anything",
    plain: `Try moving the largest circuits to another route. Keep a move only if no link goes above ${pct(def.moveLimit)}, the delay is acceptable and the new route shares no fibre risk.`,
    takes: "Upper forecast and alternate routes",
    gives: "A proposed move, with the reason for every rejection",
    live: "Path computation engine; an engineer approves",
  },
];

export default function PredictiveCongestion() {
  const [tab, setTab] = useState(TABS[0]);
  const [id, setId] = useState(scenarios[0]?.id);
  const [approved, setApproved] = useState(false);
  const s = scenarios.find((x) => x.id === id) ?? scenarios[0];
  const model = models[chosen];
  const sim = raw.simulatedActions;
  const trend = models["Linear trend, 20 min ahead"];

  return (
    <div className="p-5 space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-navy">Predictive Congestion and SLA Protection</h1>
          <p className="text-xs text-muted-foreground mt-0.5">
            Topology → knowledge graph → 30-minute forecast → customer impact → checked move → approval
          </p>
        </div>
      </div>

      <Tabs tabs={TABS} value={tab} onChange={setTab} />

      {tab === TABS[0] && (
        <div className="space-y-4">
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
        <span className="text-[11px] text-muted-foreground self-center">
          Examples from the two test weeks. Every episode is counted under Model and results.
        </span>
      </div>

      <div className="grid grid-cols-12 gap-4">
        <div className="col-span-12 xl:col-span-7 space-y-4">
          <Card title={`${s.linkId}`} subtitle={s.interface}>
            <IncidentChart key={`${s.id}-${approved}`} s={s} showAfter={approved} />
            <p className="text-xs mt-3">{story(s)}</p>
          </Card>

          {s.checks && (
            <Card title="What-if check before the move" subtitle="Engineer approval required">
              <div className="text-xs text-muted-foreground mb-2">
                Upper forecast {s.p90}% utilisation. Moving {s.movedCircuits} circuits ({s.movedMbps} Mbps)
                brings the projection to {s.projected}%. Limit: {pct(raw.definition.moveLimit)}.
              </div>
              <Table
                head={["Circuit", "Mbps", "Result"]}
                mono={[0]}
                limit={8}
                rows={s.checks.map((c) => [
                  c.circuit,
                  c.mbps,
                  <span key="r" className={c.ok ? "text-teal" : "text-crimson"}>
                    {c.ok ? "Pass" : "Rejected"}: {c.reason}
                  </span>,
                ])}
              />
              <div className="flex flex-wrap items-center gap-3 mt-3">
                <button
                  onClick={() => setApproved(!approved)}
                  className="h-8 px-3 text-xs rounded-aiops-sm bg-navy text-white"
                >
                  {approved ? "Undo" : "Approve move"}
                </button>
                {approved && (
                  <span className="text-xs">
                    Projected for the next 2 hours: violation minutes{" "}
                    <b className="tabular-nums">{s.violationBefore}</b> →{" "}
                    <b className="tabular-nums text-teal">{s.violationAfter}</b>
                  </span>
                )}
              </div>
            </Card>
          )}
        </div>

        <div className="col-span-12 xl:col-span-5 space-y-4">
          <Card title="Who is exposed" subtitle="Traversed from the knowledge graph">
            <div className="text-xs font-mono mb-3">
              Link ← Circuit ← Service ← Customer; Service → SLA
            </div>
            <div className="grid grid-cols-3 gap-2 mb-3">
              <Stat label="Circuits" value={s.impact.circuits} />
              <Stat label="Services" value={s.impact.services} />
              <Stat label="Customers" value={s.impact.customers} />
            </div>
            <div className="flex flex-wrap gap-1 mb-2">
              {Object.entries(s.impact.bySla).map(([tier, n]) => (
                <Pill key={tier} tone={tier === "Platinum" ? "crimson" : "muted"}>
                  {tier} · {n}
                </Pill>
              ))}
            </div>
            <Table
              key={s.id}
              head={["Circuit", "Service", "Customer", "Tier"]}
              mono={[0, 1, 2]}
              limit={8}
              rows={s.impact.rows.map((r) => [r.circuit, r.service, r.customer, r.sla.replace("SLA-", "")])}
            />
          </Card>
        </div>
      </div>
        </div>
      )}

      {tab === "Discovery" && <DiscoveryRun />}

      {tab === "Network and ontology" && (
        <NetworkExplorer
          styleFor={linkLoad}
          initial="LNK-018"
          extra={(id) => <LinkHistory key={id} id={id} />}
          legend={
            <p className="text-[11px] text-muted-foreground mt-2">
              Line colour: violation episodes in the two test weeks. Red three or more, orange one or two, grey none.
            </p>
          }
        />
      )}

      {tab === "How it works" && (
        <div className="space-y-4">
          <p className="text-sm max-w-3xl">
            In one line: spot a link that is about to become congested, see which customers it would hurt, and move
            some traffic away before it happens.
          </p>
          <Steps steps={steps} />
          <Card title="How discovery runs" subtitle="Collectors and refresh rate">
            <Table head={["What is collected", "How", "How often"]} rows={discovery} />
          </Card>
          <Card title="Topology and ontology" subtitle={`${raw.graph.edges.toLocaleString()} relationships`}>
            <Table
              head={["From", "Relationship", "To", "Meaning", "Count", "Source system"]}
              rows={detail.ontology.map((o) => [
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
            <Table
              head={["Rule", "Violations"]}
              rows={raw.graph.validation.map((v) => [v.check, v.violations])}
            />
          </Card>
        </div>
      )}

      {tab === "Model and results" && (
        <div className="space-y-4">
      <Card title="Model scorecard" subtitle={`Test weeks 11–12 · ${model.episodes} episodes`}>
        <p className="text-xs mb-2">
          An episode is a link direction above {pct(def.utilHigh)} utilisation with latency over {def.latencyMs} ms or
          loss over {def.lossPct}%. Recall is the share of episodes warned at least {def.leadMin} minutes early.
          Precision is the share of alerts that an episode followed.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">Method</th>
                <th className="font-medium">Recall ≥15 min early (95% interval)</th>
                <th className="font-medium">Recall, predictable only</th>
                <th className="font-medium">Precision (95% interval)</th>
                <th className="font-medium">Median lead</th>
                <th className="font-medium">False alerts / day / 100 interfaces</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(models).map(([name, m]) => (
                <tr key={name} className={`border-t border-border ${name === chosen ? "font-semibold" : ""}`}>
                  <td className="py-1.5">{name}</td>
                  <td>
                    {pct(m.recall)} ({pct(m.recall_ci[0])}–{pct(m.recall_ci[1])})
                  </td>
                  <td>{pct(m.recall_predictable)}</td>
                  <td>
                    {pct(m.precision)} ({pct(m.precision_ci[0])}–{pct(m.precision_ci[1])})
                  </td>
                  <td>{m.median_lead_min} min</td>
                  <td>{m.false_alerts_per_day_per_100}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className={`text-xs mt-3 ${model.recall_predictable < RECALL_TARGET ? "text-crimson" : "text-teal"}`}>
          Recall on predictable episodes is {pct(model.recall_predictable)} against a proposed target of{" "}
          {pct(RECALL_TARGET)}:{" "}
          {model.recall_predictable < RECALL_TARGET ? "not met on this data." : "met on this data."}
        </p>
        <p className="text-xs mt-1">
          Against the trend line, the model&apos;s recall is {pct(model.recall)} vs {pct(trend.recall)}, precision{" "}
          {pct(model.precision)} vs {pct(trend.precision)}, and false alerts {model.false_alerts_per_day_per_100}{" "}
          vs {trend.false_alerts_per_day_per_100} per day per 100 interfaces.
          {model.recall < trend.recall && " It does not yet beat this baseline on recall."}
        </p>
        <p className="text-xs text-muted-foreground mt-1">
          30-minute utilisation forecast, pinball loss: model {raw.forecast.pinball_p50_model}, persistence{" "}
          {raw.forecast.pinball_p50_persistence}, last week {raw.forecast.pinball_p50_last_week}. P90 covers{" "}
          {pct(raw.forecast.p90_coverage)} of actuals. Across all {sim.alerts} alerts, the proposed moves are projected to take
          violation minutes on the alerted links from {sim.violation_minutes_without.toLocaleString()} to{" "}
          {sim.violation_minutes_with.toLocaleString()}, and to add{" "}
          {sim.new_violation_minutes_elsewhere} elsewhere.
        </p>
      </Card>


      <div className="grid grid-cols-12 gap-4">
        <Card title="What gets caught and missed" subtitle="By cause" className="col-span-12 xl:col-span-5">
          <Table
            head={["Cause", "Episodes", "Caught in time"]}
            rows={detail.byCause.map((c) => [c.cause, c.episodes, c.caught])}
          />
          <p className="text-xs mt-2">
            Sudden surges give no earlier signal. Scheduled transfers could be caught if the model were given the
            transfer calendar; it is not an input today.
          </p>
        </Card>
        <Card title="Can the risk figure be trusted?" subtitle="Test weeks, per minute" className="col-span-12 xl:col-span-7">
          <Table
            head={["Risk band", "Minutes", "Model said", "Actually happened"]}
            rows={detail.reliability.map((r) => [
              r.band,
              r.samples.toLocaleString(),
              `${(r.stated * 100).toFixed(1)}%`,
              `${(r.observed * 100).toFixed(1)}%`,
            ])}
          />
          <p className="text-xs mt-2">
            In the middle bands events happen more often than the model says, so it is under-confident and needs
            recalibration before the figure is shown as a probability.
          </p>
        </Card>
        <Card title="What the model looks at" subtitle="Effect of shuffling each input" className="col-span-12 xl:col-span-7">
          <Table
            head={["Input", "Weight in the result", "Score lost"]}
            limit={8}
            rows={detail.features.map((f) => [
              f.text,
              <div key="b" className="w-32 h-2 bg-background rounded-aiops-sm">
                <div
                  className="h-2 bg-navy rounded-aiops-sm"
                  style={{ width: `${Math.max(0, f.importance / detail.features[0].importance) * 100}%` }}
                />
              </div>,
              f.importance.toFixed(3),
            ])}
          />
          <p className="text-[11px] text-muted-foreground mt-2">
            Average precision lost on the tuning weeks. Inputs that move together share the credit.
          </p>
        </Card>
        <Card title="Data split" subtitle="By time, never at random" className="col-span-12 xl:col-span-5">
          <Table
            head={["Split", "Weeks", "Rows", "Positive", "Used for"]}
            rows={detail.data.map((d) => [d.split, d.weeks, d.rows.toLocaleString(), d.positives.toLocaleString(), d.note])}
          />
        </Card>
      </div>
      <ThresholdExplorer />
      <Footnote />
        </div>
      )}

      {tab === TABS[5] && (
        <Card title="Every alert in the two test weeks" subtitle="Nothing filtered out">
          <Table
            head={["Day, time", "Link", "Direction", "Risk", "Load then", "What happened", "Violation minutes"]}
            mono={[1, 2]}
            rows={detail.alerts.map((a) => [
              `${a.day}, ${a.time}`,
              a.link,
              a.interface,
              `${a.probability}%`,
              `${a.utilNow}%`,
              a.followedIn === null ? (
                <span key="w" className="text-crimson">No violation followed</span>
              ) : a.followedIn >= def.leadMin ? (
                <span key="w" className="text-teal">Violation {a.followedIn} min later</span>
              ) : (
                <span key="w" className="text-amber">Violation {a.followedIn} min later: too late to count</span>
              ),
              a.before === null ? "no safe move" : `${a.before} → ${a.after}`,
            ])}
          />
          <p className="text-xs mt-2">Violation minutes show the next 2 hours without and with the proposed move.</p>
          <Footnote />
        </Card>
      )}
    </div>
  );
}

function story(s: Scenario) {
  if (s.id === "caught")
    return `Alert raised with ${s.probability}% risk while utilisation was ${s.utilNow}%. The violation episode started ${s.episodeOffset} minutes later.`;
  if (s.id === "missed")
    return "A step change with no earlier signal. No forecast alert was raised, so threshold and burn-rate alerting must stay in place.";
  return `Alert raised with ${s.probability}% risk, but no violation episode followed. This is why a person approves every move.`;
}

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="border border-border rounded-aiops-sm p-2">
      <div className="text-lg font-semibold text-navy tabular-nums">{value}</div>
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</div>
    </div>
  );
}

function IncidentChart({ s, showAfter }: { s: Scenario; showAfter: boolean }) {
  const at = (offset: number | null) => (offset === null ? -1 : s.series.offset.indexOf(offset));
  const origin = s.alertOffset === null ? "episode start" : "alert";
  const lines = [
    { name: "Utilisation %", color: "var(--navy)", values: s.series.util },
    { name: "Forecast risk %", color: "var(--blue)", values: s.series.risk },
  ];
  if (showAfter && s.series.utilAfter)
    lines.push({ name: "After the move %", color: "var(--teal)", values: s.series.utilAfter });
  const marks = [
    { at: at(s.alertOffset), label: "Alert", color: "var(--blue)" },
    { at: at(s.episodeOffset), label: "Violation starts", color: "var(--crimson)" },
  ].filter((m) => m.at >= 0);
  return (
    <TimeChart
      replay
      limit={80}
      lines={lines}
      marks={marks}
      labelAt={(i) => `${s.series.offset[i]} min from ${origin}`}
    />
  );
}

const explore = raw.explore;
const clock = (i: number) => {
  const minutes = i * explore.stepMin;
  const hh = String(Math.floor((minutes % 1440) / 60)).padStart(2, "0");
  return `Day ${explore.firstDay + Math.floor(minutes / 1440)} ${hh}:${minutes % 60 ? "30" : "00"}`;
};

function linkLoad(id: string) {
  const episodes = explore.links.filter((l) => l.id === id).reduce((sum, l) => sum + l.episodes.length, 0);
  return episodes >= 3
    ? { color: "var(--crimson)", width: 3 }
    : episodes > 0
      ? { color: "var(--amber)", width: 2.4 }
      : { color: "var(--border)", width: 1.6 };
}

function LinkHistory({ id }: { id: string }) {
  const both = explore.links.filter((l) => l.id === id);
  const [dir, setDir] = useState(both[0].peak >= both[1].peak ? 0 : 1);
  const l = both[dir];
  return (
    <Card title={`${id} over two weeks`} subtitle="Half-hour peaks">
      <div className="flex flex-wrap gap-1 mb-2">
        {both.map((b, i) => (
          <button
            key={b.direction}
            onClick={() => setDir(i)}
            className={`h-7 px-2.5 text-[11px] rounded-full border ${i === dir ? "bg-navy text-white border-navy" : "border-border"}`}
          >
            {b.direction}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-4 gap-2 mb-2">
        <Stat label="Peak load %" value={l.peak} />
        <Stat label="Episodes" value={l.episodes.length} />
        <Stat label="Alerts" value={l.alerts.length} />
        <Stat label="Services on link" value={l.services} />
      </div>
      <TimeChart
        key={`${id}-${dir}`}
        limit={80}
        labelAt={clock}
        bands={l.episodes}
        marks={l.alerts.map((at) => ({ at, label: "", color: "var(--amber)" }))}
        lines={[
          { name: "Utilisation %", color: "var(--navy)", values: l.util },
          { name: "Forecast risk %", color: "var(--blue)", values: l.risk },
        ]}
      />
      <p className="text-[11px] text-muted-foreground mt-1">Red shading: violation episode. Orange line: alert.</p>
    </Card>
  );
}

function ThresholdExplorer() {
  const rows = explore.tradeoff;
  const chosenAt = rows.findIndex((r) => r.threshold === def.threshold);
  const [i, setI] = useState(Math.max(0, chosenAt));
  const r = rows[i];
  return (
    <Card title="Move the alert threshold" subtitle="See what you gain and what it costs">
      <input
        type="range"
        min={0}
        max={rows.length - 1}
        value={i}
        onChange={(e) => setI(Number(e.target.value))}
        className="w-full"
        aria-label="Alert threshold"
      />
      <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mt-2">
        <Stat label={i === chosenAt ? "Threshold (in use)" : "Threshold"} value={pct(r.threshold)} />
        <Stat label="Warned in time" value={pct(r.recall)} />
        <Stat label="Alerts that were right" value={pct(r.precision)} />
        <Stat label="Alerts in 2 weeks" value={r.alerts} />
        <Stat label="False alerts / day / 100" value={r.falsePerDay} />
      </div>
      <p className="text-[11px] text-muted-foreground mt-2">
        These are test-week results, for understanding the trade-off. The threshold in use was picked on the tuning
        weeks; picking a new one from this slider would make the scorecard unfair.
      </p>
    </Card>
  );
}
