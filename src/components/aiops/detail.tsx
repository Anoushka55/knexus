"use client";

import { useState, type ReactNode } from "react";

/** Small building blocks shared by the use case screens. */

export function Tabs({ tabs, value, onChange }: { tabs: string[]; value: string; onChange: (v: string) => void }) {
  return (
    <div role="tablist" className="flex flex-wrap gap-1 border-b border-border">
      {tabs.map((t) => (
        <button
          key={t}
          role="tab"
          aria-selected={t === value}
          onClick={() => onChange(t)}
          className={`h-9 px-3 text-xs border-b-2 -mb-px ${
            t === value ? "border-navy text-navy font-semibold" : "border-transparent text-muted-foreground"
          }`}
        >
          {t}
        </button>
      ))}
    </div>
  );
}

export type Step = { title: string; plain: string; takes: string; gives: string; live: string };

export function Steps({ steps }: { steps: Step[] }) {
  return (
    <ol className="grid grid-cols-1 lg:grid-cols-2 gap-3">
      {steps.map((s, i) => (
        <li key={s.title} className="bg-surface border border-border rounded-aiops-md p-4">
          <div className="flex items-center gap-2">
            <span className="w-6 h-6 shrink-0 rounded-full bg-navy text-white text-xs flex items-center justify-center">
              {i + 1}
            </span>
            <span className="text-sm font-semibold text-navy">{s.title}</span>
          </div>
          <p className="text-xs mt-2">{s.plain}</p>
          <dl className="mt-2 text-[11px] space-y-0.5">
            {[
              ["Takes in", s.takes],
              ["Gives out", s.gives],
              ["On a live network", s.live],
            ].map(([k, v]) => (
              <div key={k} className="flex gap-2">
                <dt className="w-28 shrink-0 text-muted-foreground">{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </li>
      ))}
    </ol>
  );
}

export function Table({
  head,
  rows,
  limit,
  mono = [],
}: {
  head: string[];
  rows: ReactNode[][];
  limit?: number;
  mono?: number[];
}) {
  const [all, setAll] = useState(false);
  const shown = limit && !all ? rows.slice(0, limit) : rows;
  return (
    <div>
      <div className="overflow-auto max-h-[420px]">
        <table className="w-full text-xs">
          <thead className="text-left text-muted-foreground">
            <tr>
              {head.map((h) => (
                <th key={h} className="sticky top-0 bg-surface py-1 pr-3 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row, i) => (
              <tr key={i} className="border-t border-border align-top">
                {row.map((cell, j) => (
                  <td key={j} className={`py-1 pr-3 tabular-nums ${mono.includes(j) ? "font-mono" : ""}`}>
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {limit && rows.length > limit && (
        <button onClick={() => setAll(!all)} className="mt-2 text-xs text-blue underline">
          {all ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </div>
  );
}

export function Footnote() {
  return (
    <p className="text-[10px] text-muted-foreground">
      Figures are from an illustrative network, not real customer data.
    </p>
  );
}
