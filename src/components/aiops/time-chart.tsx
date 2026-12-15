"use client";

import { useEffect, useState } from "react";

export type Line = { name: string; color: string; values: number[] };
export type Mark = { at: number; label: string; color: string };

const W = 640;
const H = 240;
const LEFT = 32;
const BOTTOM = 22;
const TOP = 18;

/** Hover to read values, drag to zoom, double-click to zoom out, click a legend to hide a line. */
export function TimeChart({
  lines,
  labelAt,
  marks = [],
  bands = [],
  limit,
  replay = false,
}: {
  lines: Line[];
  labelAt: (i: number) => string;
  marks?: Mark[];
  bands?: number[][];
  limit?: number;
  replay?: boolean;
}) {
  const count = lines[0].values.length;
  const [range, setRange] = useState<[number, number]>([0, count - 1]);
  const [hover, setHover] = useState<number | null>(null);
  const [from, setFrom] = useState<number | null>(null);
  const [off, setOff] = useState<string[]>([]);
  const [upTo, setUpTo] = useState(count);
  const playing = upTo < count;

  useEffect(() => {
    if (!playing) return;
    const id = window.setTimeout(() => setUpTo((u) => u + 2), 60);
    return () => window.clearTimeout(id);
  }, [upTo, playing]);

  const [lo, hi] = range;
  const x = (i: number) => LEFT + ((i - lo) / Math.max(1, hi - lo)) * (W - LEFT - 8);
  const y = (v: number) => TOP + (1 - v / 100) * (H - TOP - BOTTOM);
  const index = (e: React.MouseEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    return Math.round(Math.min(hi, Math.max(lo, lo + ((px - LEFT) / (W - LEFT - 8)) * (hi - lo))));
  };
  const inside = (i: number) => i >= lo && i <= hi && i < upTo;

  return (
    <div>
      <div className="flex justify-between gap-3 text-[11px] min-h-[18px]">
        <span className="text-muted-foreground">
          {hover === null
            ? "Hover for values · drag to zoom · double-click to reset"
            : `${labelAt(hover)}  ·  ${lines.map((l) => `${l.name} ${Math.round(l.values[hover] * 10) / 10}`).join("  ·  ")}`}
        </span>
        {replay && (
          <button className="underline shrink-0" onClick={() => setUpTo(2)}>
            {playing ? "Playing…" : "▶ Replay"}
          </button>
        )}
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full select-none cursor-crosshair"
        onMouseMove={(e) => setHover(index(e))}
        onMouseLeave={() => {
          setHover(null);
          setFrom(null);
        }}
        onMouseDown={(e) => setFrom(index(e))}
        onMouseUp={(e) => {
          const to = index(e);
          if (from !== null && Math.abs(to - from) > 3) setRange([Math.min(from, to), Math.max(from, to)]);
          setFrom(null);
        }}
        onDoubleClick={() => setRange([0, count - 1])}
      >
        {[0, 20, 40, 60, 80, 100].map((v) => (
          <g key={v}>
            <line x1={LEFT} x2={W - 8} y1={y(v)} y2={y(v)} stroke="var(--border)" />
            <text x={LEFT - 5} y={y(v) + 3} textAnchor="end" fontSize="9" fill="var(--muted-foreground)">
              {v}
            </text>
          </g>
        ))}
        {[0, 0.25, 0.5, 0.75, 1].map((f) => {
          const i = Math.round(lo + f * (hi - lo));
          return (
            <text key={f} x={x(i)} y={H - 7} textAnchor={f === 0 ? "start" : f === 1 ? "end" : "middle"} fontSize="9" fill="var(--muted-foreground)">
              {labelAt(i)}
            </text>
          );
        })}
        {bands
          .filter(([a, b]) => b >= lo && a <= hi)
          .map(([a, b], i) => (
            <rect key={i} x={x(Math.max(a, lo))} width={Math.max(2, x(Math.min(b, hi)) - x(Math.max(a, lo)))} y={TOP} height={H - TOP - BOTTOM} fill="var(--crimson)" opacity="0.12" />
          ))}
        {limit !== undefined && <line x1={LEFT} x2={W - 8} y1={y(limit)} y2={y(limit)} stroke="var(--amber)" strokeDasharray="4 3" />}
        {marks
          .filter((m) => inside(m.at))
          .map((m, i) => (
            <g key={i}>
              <line x1={x(m.at)} x2={x(m.at)} y1={TOP - 4} y2={H - BOTTOM} stroke={m.color} />
              {m.label && (
                <text x={x(m.at) + 3} y={TOP - 7} fontSize="9" fill={m.color}>
                  {m.label}
                </text>
              )}
            </g>
          ))}
        {lines
          .filter((l) => !off.includes(l.name))
          .map((l) => (
            <polyline
              key={l.name}
              fill="none"
              stroke={l.color}
              strokeWidth="1.6"
              points={l.values.map((v, i) => (inside(i) ? `${x(i)},${y(v)}` : "")).join(" ")}
            />
          ))}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={TOP} y2={H - BOTTOM} stroke="var(--muted-foreground)" strokeDasharray="2 2" />}
        {from !== null && hover !== null && (
          <rect x={x(Math.min(from, hover))} width={Math.abs(x(hover) - x(from))} y={TOP} height={H - TOP - BOTTOM} fill="var(--blue)" opacity="0.12" />
        )}
      </svg>
      <div className="flex flex-wrap gap-3 text-[11px]">
        {lines.map((l) => (
          <button
            key={l.name}
            onClick={() => setOff((o) => (o.includes(l.name) ? o.filter((v) => v !== l.name) : [...o, l.name]))}
            style={{ color: l.color, opacity: off.includes(l.name) ? 0.35 : 1 }}
          >
            — {l.name}
          </button>
        ))}
      </div>
    </div>
  );
}
