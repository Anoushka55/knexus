"use client";

import { useEffect, useRef, useState } from "react";
import topo from "@/lib/aiops/topology-data.json";

export type LinkStyle = { color?: string; width?: number; dash?: string };

const links = Object.entries(topo.links);

/** Backbone map: drag a site to move it, drag the background to pan, scroll to zoom. */
export function TopologyMap({
  styleFor,
  selected,
  onSelect,
  onOpen,
  describe,
}: {
  styleFor?: (linkId: string) => LinkStyle | undefined;
  selected?: string | null;
  onSelect?: (kind: "link" | "pop", id: string) => void;
  onOpen?: (kind: "link" | "pop", id: string) => void;
  describe?: (linkId: string) => string;
}) {
  const [pos, setPos] = useState(() => topo.pops.map((p) => ({ x: p.x, y: p.y })));
  const [view, setView] = useState({ x: -20, y: -10, size: 360 });
  const [hover, setHover] = useState<string | null>(null);
  const drag = useRef<{ node: number | null; x: number; y: number } | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const zoom = (e: WheelEvent) => {
      e.preventDefault();
      setView((v) => {
        const size = Math.min(480, Math.max(120, v.size * (e.deltaY > 0 ? 1.1 : 0.9)));
        return { x: v.x + (v.size - size) / 2, y: v.y + (v.size - size) / 2, size };
      });
    };
    el.addEventListener("wheel", zoom, { passive: false });
    return () => el.removeEventListener("wheel", zoom);
  }, []);

  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d || !svg.current) return;
    const k = view.size / svg.current.clientWidth;
    const dx = (e.clientX - d.x) * k;
    const dy = (e.clientY - d.y) * k;
    drag.current = { ...d, x: e.clientX, y: e.clientY };
    if (d.node === null) setView((v) => ({ ...v, x: v.x - dx, y: v.y - dy }));
    else setPos((p) => p.map((q, i) => (i === d.node ? { x: q.x + dx, y: q.y + dy } : q)));
  };

  return (
    <div>
      <div className="flex justify-between gap-3 text-[11px] text-muted-foreground mb-1 min-h-[16px]">
        <span>{hover ?? "Click to select · double-click to open · drag to move · scroll to zoom"}</span>
        <button
          className="underline shrink-0"
          onClick={() => {
            setPos(topo.pops.map((p) => ({ x: p.x, y: p.y })));
            setView({ x: -20, y: -10, size: 360 });
          }}
        >
          Reset view
        </button>
      </div>
      <svg
        ref={svg}
        viewBox={`${view.x} ${view.y} ${view.size} ${view.size}`}
        className="w-full max-w-[560px] mx-auto touch-none select-none cursor-grab"
        onPointerDown={(e) => (drag.current = { node: null, x: e.clientX, y: e.clientY })}
        onPointerMove={move}
        onPointerUp={() => (drag.current = null)}
        onPointerLeave={() => (drag.current = null)}
      >
        {links.map(([id, l]) => {
          const st = styleFor?.(id);
          const on = selected === id;
          const p = pos[l.a];
          const q = pos[l.b];
          return (
            <g
              key={id}
              className="cursor-pointer"
              onClick={() => onSelect?.("link", id)}
              onDoubleClick={() => onOpen?.("link", id)}
              onMouseEnter={() => setHover(describe?.(id) ?? `${id}: ${topo.pops[l.a].name} to ${topo.pops[l.b].name}`)}
              onMouseLeave={() => setHover(null)}
            >
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke="transparent" strokeWidth="9" />
              <line
                x1={p.x}
                y1={p.y}
                x2={q.x}
                y2={q.y}
                stroke={st?.color ?? "var(--border)"}
                strokeWidth={(st?.width ?? 1.4) + (on ? 2 : 0)}
                strokeDasharray={st?.dash}
              />
            </g>
          );
        })}
        {topo.pops.map((p, i) => (
          <g
            key={p.name}
            className="cursor-pointer"
            onPointerDown={(e) => {
              e.stopPropagation();
              drag.current = { node: i, x: e.clientX, y: e.clientY };
            }}
            onClick={() => onSelect?.("pop", p.name)}
            onDoubleClick={() => onOpen?.("pop", p.name)}
          >
            <circle cx={pos[i].x} cy={pos[i].y} r={selected === p.name ? 10 : 7} fill="var(--navy)" />
            <text x={pos[i].x} y={pos[i].y < 160 ? pos[i].y - 12 : pos[i].y + 19} textAnchor="middle" fontSize="9">
              {p.name}
            </text>
          </g>
        ))}
      </svg>
    </div>
  );
}
