"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Card } from "@/components/aiops/primitives";
import { Table } from "@/components/aiops/detail";
import { TopologyMap, type LinkStyle } from "@/components/aiops/topology-map";
import { OntologyGraph, type NodeRef } from "@/components/aiops/ontology-graph";
import discovery from "@/lib/aiops/discovery-data.json";

type PerLink = Record<
  string,
  { raw: string[][]; normalised: Record<string, unknown>; triples: string[][] }
>;
const perLink = discovery.perLink as unknown as PerLink;

/** Topology on a map, and the same objects as an ontology graph underneath. */
export function NetworkExplorer({
  styleFor,
  extra,
  legend,
  initial = "LNK-001",
}: {
  initial?: string;
  styleFor?: (id: string) => LinkStyle | undefined;
  extra?: (linkId: string) => ReactNode;
  legend?: ReactNode;
}) {
  const [link, setLink] = useState(initial);
  const [root, setRoot] = useState<NodeRef>({ cls: "PhysicalLink", id: initial });
  const graph = useRef<HTMLDivElement>(null);
  const select = (kind: "link" | "pop", id: string) => {
    if (kind === "link") {
      setLink(id);
      setRoot({ cls: "PhysicalLink", id });
    } else setRoot({ cls: "PoP", id });
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-12 gap-4">
        <Card title="Topology" subtitle="The physical network as discovered" className="col-span-12 xl:col-span-5">
          <TopologyMap
            styleFor={styleFor}
            selected={root.cls === "PoP" ? root.id : link}
            onSelect={select}
            onOpen={(k, id) => {
              select(k, id);
              graph.current?.scrollIntoView({ behavior: "smooth" });
            }}
          />
          {legend}
        </Card>
        <div className="col-span-12 xl:col-span-7">{extra?.(link)}</div>
      </div>
      <div ref={graph}>
        <Card title="Ontology view" subtitle={`${root.cls} ${root.id}: the same object with everything it connects to`}>
          <OntologyGraph root={root} />
        </Card>
      </div>
    </div>
  );
}

/** The recorded discovery run, replayable, and one link followed from raw record to triple. */
export function DiscoveryRun() {
  const [step, setStep] = useState(discovery.stages.length);
  const [link, setLink] = useState("LNK-007");
  const running = step < discovery.stages.length;
  useEffect(() => {
    if (!running) return;
    const id = window.setTimeout(() => setStep((s) => s + 1), 900);
    return () => window.clearTimeout(id);
  }, [step, running]);
  const one = perLink[link];

  return (
    <div className="space-y-4">
      <Card title="Discovery run" subtitle="Source records → topology → ontology → knowledge graph">
        <div className="flex flex-wrap items-center gap-3 mb-3">
          <button onClick={() => setStep(0)} disabled={running} className="h-8 px-3 text-xs rounded-aiops-sm bg-navy text-white disabled:opacity-60">
            {running ? "Running…" : "Replay discovery"}
          </button>
          <span className="text-[11px] text-muted-foreground">
            Source records are generated from the illustrative network; no device is polled.
          </span>
        </div>
        <ol className="grid grid-cols-2 lg:grid-cols-5 gap-2">
          {discovery.stages.map((s, i) => (
            <li
              key={s.name}
              className={`border rounded-aiops-sm p-3 transition-all ${
                i < step ? "border-teal bg-teal/5" : i === step ? "border-navy animate-pulse" : "border-border opacity-40"
              }`}
            >
              <div className="text-[10px] text-muted-foreground">Step {i + 1}</div>
              <div className="text-sm font-semibold text-navy">{s.name}</div>
              <div className="text-xl font-semibold tabular-nums">{i < step ? s.count.toLocaleString() : "–"}</div>
              <div className="text-[10px] text-muted-foreground">{s.unit}</div>
              <div className="text-[11px] mt-1">{s.plain}</div>
            </li>
          ))}
        </ol>
        {!running && (
          <p className="text-xs mt-3">
            Result matches the source network: <b>{discovery.match.routers}</b> routers and{" "}
            <b>{discovery.match.links}</b> links.
          </p>
        )}
      </Card>

      <div className="grid grid-cols-12 gap-4">
        <Card title="Where the records come from" subtitle="Click a row to see one record" className="col-span-12 xl:col-span-7">
          <Table
            head={["Source", "Records", "How it is collected"]}
            rows={discovery.sources.map((s) => [
              <details key="d">
                <summary className="cursor-pointer font-medium">{s.name}</summary>
                <code className="block text-[10px] break-all mt-1">{s.sample}</code>
              </details>,
              s.records,
              s.method,
            ])}
          />
        </Card>
        <Card title="Problems discovery found" subtitle="Handled before loading" className="col-span-12 xl:col-span-5">
          <Table head={["Source", "Problem", "What was done"]} rows={discovery.issues.map((i) => [i.feed, i.issue, i.action])} />
        </Card>
      </div>

      <Card title="Where topology meets ontology" subtitle="Follow one link from raw record to graph">
        <label className="text-xs">
          Link{" "}
          <select value={link} onChange={(e) => setLink(e.target.value)} className="border border-border rounded-aiops-sm bg-surface h-7 px-1">
            {Object.keys(perLink).map((l) => (
              <option key={l}>{l}</option>
            ))}
          </select>
        </label>
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-3 mt-3">
          <Column title="1. What the sources said">
            {one.raw.map(([feed, text], i) => (
              <div key={i}>
                <div className="text-[10px] text-muted-foreground">{feed}</div>
                <code className="block text-[10px] break-all">{text}</code>
              </div>
            ))}
          </Column>
          <Column title="2. One topology object">
            <pre className="text-[10px] whitespace-pre-wrap">{JSON.stringify(one.normalised, null, 2)}</pre>
          </Column>
          <Column title="3. Ontology triples">
            {one.triples.map((t, i) => (
              <div key={i} className="text-[11px]">
                <span className="font-mono">{t[0]}</span> <b className="text-teal">{t[1]}</b>{" "}
                <span className="font-mono">{t[2]}</span>
                <span className="text-[10px] text-muted-foreground"> · {t[3]}</span>
              </div>
            ))}
          </Column>
        </div>
      </Card>
    </div>
  );
}

function Column({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="border border-border rounded-aiops-sm p-3 space-y-2 max-h-80 overflow-auto">
      <div className="text-xs font-semibold text-navy">{title}</div>
      {children}
    </div>
  );
}
