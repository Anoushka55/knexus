"""Predictive congestion PoC on SYNTHETIC data.

topology -> ontology -> knowledge graph -> telemetry -> forecast -> impact -> what-if -> verify

Nothing here is real customer data. Every name, capacity, demand and event is generated
from a fixed seed, so results only show that the pipeline works. They do not show how it would
perform on a real network.

Run from the repository root:
    python usecases/predictive-congestion/pipeline.py
    python usecases/predictive-congestion/pipeline.py --export-telemetry
"""

from __future__ import annotations

import argparse
import csv
import heapq
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.inspection import permutation_importance
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression

SEED = 42
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

DAYS, DAY = 84, 1440
T = DAYS * DAY
TRAIN_END, VAL_END = 56 * DAY, 70 * DAY  # weeks 1-8 train, 9-10 tune, 11-12 test
LEAD_MIN, LEAD_MAX = 15, 30
UTIL_HIGH = 0.80
LATENCY_LIMIT_MS, LOSS_LIMIT_PCT = 6.0, 0.20  # per-link queuing delay and loss objective
MOVE_LIMIT = 0.75  # no link may exceed this after a move
ACTION_DELAY = 3  # minutes from alert to the approved change taking effect


# ---------------------------------------------------------------------------
# 1. Topology
# ---------------------------------------------------------------------------
def build_topology(rng):
    n_pop = 12
    pops = [f"POP-{i:03d}" for i in range(1, n_pop + 1)]
    routers = {f"RTR-{i * 4 + j + 1:03d}": pops[i] for i in range(n_pop) for j in range(4)}
    free_ports = {r: [f"{r}-P{k}" for k in range(1, 5)] for r in routers}

    pairs = [(i, (i + 1) % n_pop) for i in range(n_pop)]  # ring
    pairs += [(0, 4), (1, 7), (2, 9), (3, 8), (5, 10), (6, 11), (0, 6), (3, 10), (2, 5), (4, 9), (7, 11), (1, 8)]

    links = []
    for n, (a, b) in enumerate(pairs, 1):
        ends = []
        for p in (a, b):
            local = [r for r, pop in routers.items() if pop == pops[p]]
            r = max(local, key=lambda x: len(free_ports[x]))
            ends.append((r, free_ports[r].pop(0)))
        fibres = [f"FIB-{n:03d}-{k}" for k in (1, 2)]
        links.append(dict(id=f"LNK-{n:03d}", a=a, b=b, ends=ends, fibres=fibres,
                          prop_ms=float(rng.uniform(4, 18))))

    # A few shared ducts: these links fail together even though they look separate.
    for k, group in enumerate([(0, 12), (3, 15), (7, 18), (10, 20)], 1):
        duct = f"FIB-DUCT-{k}"
        for i in group:
            links[i]["fibres"].append(duct)
    for link in links:
        link["srlg"] = {f.replace("FIB", "SRLG") for f in link["fibres"]}
    return pops, routers, links


def shortest_path(links, n_pop, src, dst, banned_links=frozenset(), banned_srlg=frozenset()):
    """Dijkstra on propagation delay. Returns [(link_index, direction)] or None."""
    adj = defaultdict(list)
    for i, link in enumerate(links):
        if i in banned_links or link["srlg"] & banned_srlg:
            continue
        adj[link["a"]].append((link["b"], i, 0))
        adj[link["b"]].append((link["a"], i, 1))
    queue, seen = [(0.0, src, [])], set()
    while queue:
        cost, node, path = heapq.heappop(queue)
        if node == dst:
            return path
        if node in seen:
            continue
        seen.add(node)
        for nxt, i, d in adj[node]:
            if nxt not in seen:
                heapq.heappush(queue, (cost + links[i]["prop_ms"], nxt, path + [(i, d)]))
    return None


def build_services(rng, links, n_pop):
    circuits = []
    while len(circuits) < 600:
        src, dst = rng.choice(n_pop, 2, replace=False)
        path = shortest_path(links, n_pop, int(src), int(dst))
        used = {i for i, _ in path}
        risk = set().union(*(links[i]["srlg"] for i in used))
        alt = shortest_path(links, n_pop, int(src), int(dst), used, risk)
        circuits.append(dict(id=f"CKT-{len(circuits) + 1:04d}", path=path, alt=alt,
                             mbps=float(rng.lognormal(5.6, 0.8)), phase=float(src) * 0.35))

    tiers = {"Platinum": (60, 0.10), "Gold": (90, 0.30), "Silver": (150, 0.50)}
    services = []
    for n in range(1, 901):
        circuit = n - 1 if n <= len(circuits) else int(rng.integers(len(circuits)))
        tier = str(rng.choice(list(tiers), p=[0.2, 0.35, 0.45]))
        services.append(dict(id=f"SVC-{n:04d}", circuit=circuit, customer=f"CUST-{rng.integers(1, 151):03d}",
                             tier=tier, sla=f"SLA-{tier.upper()}", latency_ms=tiers[tier][0],
                             loss_pct=tiers[tier][1]))
    apps = [(f"APP-{n:04d}", services[int(rng.integers(len(services)))]["id"]) for n in range(1, 401)]
    return circuits, services, apps


# ---------------------------------------------------------------------------
# 2. Ontology and knowledge graph
# ---------------------------------------------------------------------------
ONTOLOGY = [  # domain, source class, predicate, target class, meaning
    ("Physical", "Router", "LOCATED_AT", "PoP", "Site of a router"),
    ("Physical", "Port", "PART_OF", "Router", "Port belongs to a router"),
    ("Physical", "PhysicalLink", "CONNECTS", "Router", "Physical adjacency"),
    ("Physical", "PhysicalLink", "ENDS_ON", "Port", "Interface at each end; congestion is per direction"),
    ("Physical", "PhysicalLink", "RIDES_ON", "FiberSegment", "Physical cable dependency"),
    ("Risk", "FiberSegment", "BELONGS_TO_SRLG", "SharedRiskGroup", "Common failure domain"),
    ("Logical", "Circuit", "TRAVERSES", "PhysicalLink", "Circuit physical dependency"),
    ("Logical", "Circuit", "HAS_CANDIDATE_ROUTE", "AlternatePath", "Candidate reroute, not guaranteed feasible"),
    ("Logical", "AlternatePath", "TRAVERSES", "PhysicalLink", "Backup physical route"),
    ("Service", "EnterpriseService", "USES", "Circuit", "Service dependency"),
    ("Business", "EnterpriseCustomer", "SUBSCRIBES_TO", "EnterpriseService", "Customer impact mapping"),
    ("Business", "EnterpriseService", "GOVERNED_BY", "SLA", "Quality requirement (held by the service)"),
    ("Business", "EnterpriseService", "COVERED_BY", "Contract", "Commercial link"),
    ("Application", "Application", "DEPENDS_ON", "EnterpriseService", "Experience dependency"),
    ("Event", "NetworkEvent", "OBSERVED_ON", "PhysicalLink", "Event attaches to a topology instance"),
]


def build_graph(routers, links, circuits, services, apps, events):
    edges = []

    def add(system, s, st, rel, t, tt):
        edges.append((f"EDGE-{len(edges) + 1:05d}", system, s, st, rel, t, tt))

    for r, pop in routers.items():
        add("NMS", r, "Router", "LOCATED_AT", pop, "PoP")
        for k in range(1, 5):
            add("EMS", f"{r}-P{k}", "Port", "PART_OF", r, "Router")
    for link in links:
        for r, port in link["ends"]:
            add("NMS", link["id"], "PhysicalLink", "CONNECTS", r, "Router")
            add("NMS", link["id"], "PhysicalLink", "ENDS_ON", port, "Port")
        for f in link["fibres"]:
            add("OpticalNMS", link["id"], "PhysicalLink", "RIDES_ON", f, "FiberSegment")
    for f in sorted({f for link in links for f in link["fibres"]}):
        add("OpticalNMS", f, "FiberSegment", "BELONGS_TO_SRLG", f.replace("FIB", "SRLG"), "SharedRiskGroup")
    for c in circuits:
        for i, _ in c["path"]:
            add("Inventory", c["id"], "Circuit", "TRAVERSES", links[i]["id"], "PhysicalLink")
        if c["alt"]:
            alt = c["id"].replace("CKT", "ALT")
            add("PCE", c["id"], "Circuit", "HAS_CANDIDATE_ROUTE", alt, "AlternatePath")
            for i, _ in c["alt"]:
                add("PCE", alt, "AlternatePath", "TRAVERSES", links[i]["id"], "PhysicalLink")
    for s in services:
        add("ServiceInventory", s["id"], "EnterpriseService", "USES", circuits[s["circuit"]]["id"], "Circuit")
        add("CRM", s["customer"], "EnterpriseCustomer", "SUBSCRIBES_TO", s["id"], "EnterpriseService")
        add("CRM", s["id"], "EnterpriseService", "GOVERNED_BY", s["sla"], "SLA")
        add("CRM", s["id"], "EnterpriseService", "COVERED_BY", s["id"].replace("SVC", "CON"), "Contract")
    for app, svc in apps:
        add("APM", app, "Application", "DEPENDS_ON", svc, "EnterpriseService")
    for event_id, link_id in events:
        add("FaultManagement", event_id, "NetworkEvent", "OBSERVED_ON", link_id, "PhysicalLink")
    return edges


def validate_graph(edges):
    allowed = {(s, p, t) for _, s, p, t, _ in ONTOLOGY}
    out = defaultdict(Counter)
    for e in edges:
        out[e[2]][e[4]] += 1
    bad_schema = sum((e[3], e[4], e[6]) not in allowed for e in edges)
    links = {e[2] for e in edges if e[3] == "PhysicalLink"}
    services = {e[2] for e in edges if e[3] == "EnterpriseService"}
    checks = [
        ("Every edge uses a declared class and predicate", bad_schema),
        ("Every link ends on exactly two ports", sum(out[x]["ENDS_ON"] != 2 for x in links)),
        ("Every service has exactly one SLA", sum(out[x]["GOVERNED_BY"] != 1 for x in services)),
        ("Every service uses a circuit", sum(out[x]["USES"] != 1 for x in services)),
        ("No duplicate edges", len(edges) - len({e[2:] for e in edges})),
    ]
    return [dict(check=c, violations=int(v)) for c, v in checks]


def traverse_impact(edges, link_id):
    """Link <- Circuit <- Service <- Customer, then Service -> SLA. Uses only graph edges."""
    incoming, outgoing = defaultdict(list), defaultdict(list)
    for e in edges:
        outgoing[(e[2], e[4])].append(e[5])
        incoming[(e[5], e[4])].append((e[2], e[3]))
    circuits = [s for s, st in incoming[(link_id, "TRAVERSES")] if st == "Circuit"]
    rows = []
    for c in circuits:
        for service, _ in incoming[(c, "USES")]:
            rows.append(dict(circuit=c, service=service,
                             customer=incoming[(service, "SUBSCRIBES_TO")][0][0],
                             sla=outgoing[(service, "GOVERNED_BY")][0]))
    return circuits, rows


# ---------------------------------------------------------------------------
# 3. Telemetry simulator
# ---------------------------------------------------------------------------
def smooth_noise(rng, n, sigma, tau):
    """Cheap AR-like noise: interpolate random knots every `tau` minutes."""
    knots = np.arange(0, n + tau, tau)
    return np.interp(np.arange(n), knots, rng.normal(0, sigma, len(knots))).astype(np.float32)


def simulate(rng, links, circuits):
    n_dir = len(links) * 2
    minutes = np.arange(T)
    weekend = ((minutes // DAY) % 7 >= 5)
    base = np.zeros((n_dir, T), np.float32)
    profiles = {}
    for phase in sorted({c["phase"] for c in circuits}):
        hour = (minutes / 60 + phase) % 24
        day_shape = 0.55 + 0.45 * np.exp(-((hour - 14) / 5.0) ** 2)
        profiles[phase] = (day_shape * np.where(weekend, 0.75, 1.0)).astype(np.float32)
    for c in circuits:
        demand = c["mbps"] * profiles[c["phase"]]
        for i, d in c["path"]:
            base[i * 2 + d] += demand

    capacity = np.zeros(n_dir, np.float32)
    for k in range(n_dir):
        base[k] *= 1 + smooth_noise(rng, T, 0.05, 30) + rng.normal(0, 0.015, T).astype(np.float32)
        capacity[k] = np.quantile(base[k], 0.99) / rng.uniform(0.56, 0.70)

    # Extra demand. "ramp" and "scheduled" give a warning; "sudden" does not.
    surge = np.zeros_like(base)
    cause = np.zeros((n_dir, T), np.int8)  # 1 ramp, 2 scheduled, 3 sudden

    def add_surge(k, start, rise, hold, extra_util, code):
        fall = 15
        shape = np.concatenate([np.linspace(0, 1, rise), np.ones(hold), np.linspace(1, 0, fall)])
        end = min(T, start + len(shape))
        surge[k, start:end] += (extra_util * capacity[k] * shape[: end - start]).astype(np.float32)
        cause[k, start:end] = code

    for day in range(DAYS):
        for _ in range(11):  # one-off replication or content surges
            k, start = int(rng.integers(n_dir)), day * DAY + int(rng.integers(60, DAY - 180))
            add_surge(k, start, int(rng.integers(35, 75)), int(rng.integers(20, 60)), rng.uniform(0.12, 0.45), 1)
        for _ in range(2):  # unannounced step changes
            k, start = int(rng.integers(n_dir)), day * DAY + int(rng.integers(60, DAY - 180))
            add_surge(k, start, 2, int(rng.integers(20, 60)), rng.uniform(0.25, 0.50), 3)
    for k in rng.choice(n_dir, 5, replace=False):  # nightly or weekly backup windows
        start_min, extra = int(rng.integers(0, 22)) * 60, rng.uniform(0.22, 0.34)
        for day in range(DAYS):
            add_surge(int(k), max(0, day * DAY + start_min + int(rng.integers(-5, 6))), 40, 30,
                      extra * rng.uniform(0.85, 1.15), 2)
    return base + surge, capacity, cause, profiles


def interface_metrics(load, capacity, noise):
    util = np.clip(load / capacity[:, None] + noise[0], 0.0, 1.0)
    latency = np.clip(0.55 * util ** 4 / np.maximum(1.04 - util, 0.04), 0, 60) * (1 + noise[1])
    loss = 2.5 / (1 + np.exp(-(util - 0.955) / 0.022)) * (1 + noise[2])
    breach = (util >= UTIL_HIGH) & ((latency > LATENCY_LIMIT_MS) | (loss > LOSS_LIMIT_PCT))
    return util.astype(np.float32), latency.astype(np.float32), loss.astype(np.float32), breach


def rolling_sum(x, w):
    c = np.cumsum(x, axis=-1, dtype=np.float64)
    out = c.copy()
    out[..., w:] -= c[..., :-w]
    return out.astype(np.float32)


def find_episodes(breach):
    """An episode: breach in at least 5 of 10 minutes. Gaps under 30 minutes are merged."""
    active = rolling_sum(breach, 10) >= 5
    episodes = []
    for k in range(len(breach)):
        on = np.flatnonzero(active[k])
        if not len(on):
            continue
        cuts = np.flatnonzero(np.diff(on) > 30) + 1
        for block in np.split(on, cuts):
            episodes.append((k, int(block[0]), int(block[-1])))
    return episodes


# ---------------------------------------------------------------------------
# 4. Features, labels, models
# ---------------------------------------------------------------------------
FEATURES = ["util", "util_lag5", "util_lag10", "util_lag15", "util_lag30", "util_lag60", "slope10", "slope30",
            "max10", "latency_ms", "loss_pct10", "hour_sin", "hour_cos", "weekday", "lastweek_t30",
            "upstream_util", "upstream_slope"]


def lag(x, n):
    out = np.empty_like(x)
    out[:n] = x[0]
    out[n:] = x[:-n]
    return out


def upstream_map(links, circuits):
    """Graph context: which directed links hand traffic to each directed link."""
    feeds = defaultdict(set)
    for c in circuits:
        for (i, d), (j, e) in zip(c["path"], c["path"][1:]):
            feeds[j * 2 + e].add(i * 2 + d)
    return feeds


def build_features(util, latency, loss, feeds):
    n_dir = len(util)
    minutes = np.arange(T)
    hour = 2 * np.pi * (minutes % DAY) / DAY
    X = np.empty((n_dir, T, len(FEATURES)), np.float32)
    slope10 = np.stack([(u - lag(u, 10)) / 10 for u in util])
    for k in range(n_dir):
        u = util[k]
        last_week = np.full(T, np.nan, np.float32)
        last_week[7 * DAY - 30:] = u[: T - 7 * DAY + 30]
        up = sorted(feeds.get(k, []))
        max10 = u.copy()
        for n in range(1, 10):
            max10 = np.maximum(max10, lag(u, n))
        cols = [u, lag(u, 5), lag(u, 10), lag(u, 15), lag(u, 30), lag(u, 60), slope10[k], (u - lag(u, 30)) / 30,
                max10, latency[k], rolling_sum(loss[k], 10) / 10, np.sin(hour), np.cos(hour),
                (minutes // DAY) % 7, last_week,
                util[up].mean(0) if up else np.zeros(T), slope10[up].max(0) if up else np.zeros(T)]
        X[k] = np.stack(cols, axis=1)
    return X


def make_labels(episodes, breach):
    # Episode starts in the next 30 minutes. Chosen on the validation weeks over (t+15, t+30].
    # Success still counts only when the first alert is at least 15 minutes early.
    y = np.zeros(breach.shape, np.int8)
    # Muted while an episode is active or was active in the last 30 minutes. Uses past samples only.
    busy = rolling_sum(rolling_sum(breach, 10) >= 5, 31) > 0
    for k, start, _ in episodes:
        y[k, max(0, start - LEAD_MAX): start] = 1
    return y, busy


def alerts_from_score(score, thr, busy, lo, hi):
    """Two consecutive minutes over threshold, then silent for 45 minutes."""
    alerts = []
    for k in range(len(score)):
        over = (score[k] >= thr) & ~busy[k]
        both = over & lag(over, 1)
        last = -10 ** 9
        for t in np.flatnonzero(both[lo:hi]) + lo:
            if t - last > 45:
                alerts.append((k, int(t)))
                last = int(t)
    return alerts


def wilson(hits, n):
    """95% interval for a proportion. Treats episodes as independent, so read it as optimistic."""
    if not n:
        return [0.0, 0.0]
    p, z = hits / n, 1.96
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(float(mid - half), 2), round(float(mid + half), 2)]


def evaluate(alerts, episodes, cause, lo, hi, n_dir):
    test = [e for e in episodes if lo + 60 <= e[1] < hi]
    by_link = defaultdict(list)
    for k, t in alerts:
        by_link[k].append(t)
    rows = []
    for k, start, end in test:
        window = [t for t in by_link[k] if start - 45 <= t < start]
        lead = start - min(window) if window else 0
        predictable = not (cause[k, start: start + 1] == 3).any()
        rows.append(dict(detected=lead >= LEAD_MIN, lead=lead, predictable=predictable))
    starts = defaultdict(list)
    for k, start, _ in episodes:
        starts[k].append(start)
    true_alerts = sum(any(0 < s - t <= 45 for s in starts[k]) for k, t in alerts)
    pred = [r for r in rows if r["predictable"]]
    leads = [r["lead"] for r in rows if r["detected"]]
    false = len(alerts) - true_alerts
    return dict(
        episodes=len(rows), predictable_episodes=len(pred), alerts=len(alerts),
        recall=round(float(np.mean([r["detected"] for r in rows])), 3) if rows else 0.0,
        recall_predictable=round(float(np.mean([r["detected"] for r in pred])), 3) if pred else 0.0,
        precision=round(true_alerts / len(alerts), 3) if alerts else 0.0,
        median_lead_min=float(np.median(leads)) if leads else 0.0,
        recall_ci=wilson(sum(r["detected"] for r in rows), len(rows)),
        precision_ci=wilson(true_alerts, len(alerts)),
        false_alerts_per_day_per_100=round(false / ((hi - lo) / DAY) / n_dir * 100, 2),
    )


def tune_threshold(score, grid, busy, episodes, cause, n_dir):
    """Chosen on the validation week only: best recall with precision >= 0.60."""
    scored = []
    for thr in grid:
        m = evaluate(alerts_from_score(score, thr, busy, TRAIN_END, VAL_END), episodes, cause,
                     TRAIN_END, VAL_END, n_dir)
        f1 = 2 * m["precision"] * m["recall"] / (m["precision"] + m["recall"] + 1e-9)
        scored.append((m["precision"] >= 0.60, m["recall"] if m["precision"] >= 0.60 else f1, float(thr)))
    return max(scored)[2]


def pinball(y, q, level):
    d = y - q
    return float(np.mean(np.maximum(level * d, (level - 1) * d)))


# ---------------------------------------------------------------------------
# 5. What-if, counterfactual, export
# ---------------------------------------------------------------------------
def plan_move(k, t, p90, util_now, profiles, capacity, links, circuits, services):
    """Greedy: move the largest circuits until the upper-bound forecast is safe."""
    i, d = k // 2, k % 2
    on_link = [n for n, c in enumerate(circuits) if (i, d) in c["path"]]
    projected = np.maximum(p90, util_now)  # take the worse of now and the upper forecast
    moved, checks = [], []
    for n in sorted(on_link, key=lambda n: -circuits[n]["mbps"]):
        if projected[k] <= MOVE_LIMIT - 0.02 or len(moved) >= 25:
            break
        c = circuits[n]
        mbps = float(c["mbps"] * profiles[c["phase"]][t])
        sla_ms = min((s["latency_ms"] for s in services if s["circuit"] == n), default=150)
        reason = None
        if not c["alt"]:
            reason = "No risk-diverse alternate path"
        else:
            alt_k = [j * 2 + e for j, e in c["alt"]]
            delay = sum(links[j]["prop_ms"] for j, _ in c["alt"])
            if delay > sla_ms:
                reason = f"Alternate path delay {delay:.0f} ms exceeds {sla_ms} ms objective"
            else:
                full = [a for a in alt_k if projected[a] + mbps / capacity[a] > MOVE_LIMIT]
                if full:
                    reason = f"{links[full[0] // 2]['id']} would exceed {int(MOVE_LIMIT * 100)}%"
        if reason is None:
            for a in alt_k:
                projected[a] += mbps / capacity[a]
            projected[k] -= mbps / capacity[k]
            moved.append(n)
        checks.append(dict(circuit=c["id"], mbps=round(mbps), ok=reason is None,
                           reason=reason or "Capacity, delay and risk diversity pass"))
    return moved, checks, projected


def apply_move(k, t, moved, load, circuits, profiles):
    """Re-route the chosen circuits for two hours in a copy of the simulated load."""
    after = load.copy()
    span = slice(t + ACTION_DELAY, min(T, t + 120))
    for n in moved:
        c = circuits[n]
        series = c["mbps"] * profiles[c["phase"]][span]
        for i, d in c["path"]:
            after[i * 2 + d, span] -= series
        for i, d in c["alt"]:
            after[i * 2 + d, span] += series
    return np.maximum(after, 0)


# ---------------------------------------------------------------------------
# 6. Detail shown on the console
# ---------------------------------------------------------------------------
FEATURE_TEXT = {
    "util": "Utilisation now",
    "util_lag5": "Utilisation 5 minutes ago",
    "util_lag10": "Utilisation 10 minutes ago",
    "util_lag15": "Utilisation 15 minutes ago",
    "util_lag30": "Utilisation 30 minutes ago",
    "util_lag60": "Utilisation 60 minutes ago",
    "slope10": "Rate of change, last 10 minutes",
    "slope30": "Rate of change, last 30 minutes",
    "max10": "Highest utilisation in the last 10 minutes",
    "latency_ms": "Queueing latency now",
    "loss_pct10": "Packet loss, 10-minute average",
    "hour_sin": "Time of day (sine)",
    "hour_cos": "Time of day (cosine)",
    "weekday": "Day of week",
    "lastweek_t30": "Utilisation 30 minutes ahead, one week earlier",
    "upstream_util": "Utilisation of links feeding this one (from the graph)",
    "upstream_slope": "Fastest rise among the feeding links (from the graph)",
}
CAUSE_TEXT = {0: "Daily peak, no added surge", 1: "Gradual surge", 2: "Scheduled transfer", 3: "Sudden surge"}


def feature_importance(clf, flat, yf, mask):
    """Drop in average precision on the validation weeks when one input is shuffled."""
    idx = np.flatnonzero(mask)
    idx = np.random.default_rng(1).choice(idx, min(60000, len(idx)), replace=False)
    r = permutation_importance(clf, flat[idx], yf[idx], scoring="average_precision", n_repeats=5, random_state=SEED)
    order = np.argsort(-r.importances_mean)
    return [dict(name=FEATURES[i], text=FEATURE_TEXT[FEATURES[i]], importance=round(float(r.importances_mean[i]), 4))
            for i in order]


def reliability(score, y, mask):
    """Does a stated risk of x% come true about x% of the time? Test weeks only."""
    s, t = score.ravel()[mask], y.ravel()[mask]
    rows = []
    for lo, hi in ((0, 0.02), (0.02, 0.1), (0.1, 0.25), (0.25, 0.5), (0.5, 1.01)):
        pick = (s >= lo) & (s < hi)
        if pick.sum():
            rows.append(dict(band=f"{round(lo * 100)}-{min(100, round(hi * 100))}%", samples=int(pick.sum()),
                             stated=round(float(s[pick].mean()), 3), observed=round(float(t[pick].mean()), 3)))
    return rows


def recall_by_cause(alerts, episodes, cause, lo, hi):
    by_link = defaultdict(list)
    for k, t in alerts:
        by_link[k].append(t)
    total, caught = Counter(), Counter()
    for k, start, _ in episodes:
        if not lo + 60 <= start < hi:
            continue
        c = int(cause[k, start])
        total[c] += 1
        early = [t for t in by_link[k] if start - 45 <= t < start]
        caught[c] += bool(early) and start - min(early) >= LEAD_MIN
    return [dict(cause=CAUSE_TEXT[c], episodes=total[c], caught=int(caught[c])) for c in sorted(total)]


def ontology_usage(edges):
    count, source = Counter(), {}
    for e in edges:
        key = (e[3], e[4], e[6])
        count[key] += 1
        source[key] = e[1]
    return [dict(source=s, predicate=p, target=t, meaning=meaning, edges=count[(s, p, t)],
                 system=source.get((s, p, t), "")) for _, s, p, t, meaning in ONTOLOGY if count[(s, p, t)]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--export-telemetry", action="store_true", help="also write telemetry.csv.gz (large)")
    args = ap.parse_args()
    rng = np.random.default_rng(SEED)

    pops, routers, links = build_topology(rng)
    circuits, services, apps = build_services(rng, links, len(pops))
    load, capacity, cause, profiles = simulate(rng, links, circuits)
    n_dir = len(load)
    noise = [rng.normal(0, s, load.shape).astype(np.float32) for s in (0.012, 0.08, 0.08)]
    util, latency, loss, breach = interface_metrics(load, capacity, noise)
    episodes = find_episodes(breach)

    events = [(f"EVT-{n:04d}", links[k // 2]["id"])
              for n, (k, _, _) in enumerate(sorted(episodes, key=lambda e: e[1])[:600], 1)]
    edges = build_graph(routers, links, circuits, services, apps, events)
    validation = validate_graph(edges)

    feeds = upstream_map(links, circuits)
    X = build_features(util, latency, loss, feeds)
    y, busy = make_labels(episodes, breach)

    flat = X.reshape(-1, len(FEATURES))
    t_idx = np.tile(np.arange(T), n_dir)
    yf, busyf = y.ravel(), busy.ravel()
    train = (t_idx >= 7 * DAY) & (t_idx < TRAIN_END - LEAD_MAX) & ~busyf
    keep = train & ((yf == 1) | (rng.random(len(yf)) < 0.12))
    clf = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.06, max_leaf_nodes=31,
                                         min_samples_leaf=200, l2_regularization=1.0,
                                         early_stopping=False, random_state=SEED)
    clf.fit(flat[keep], yf[keep])

    # calibrate on the validation week (never on the test week)
    score = np.zeros(len(yf), np.float32)
    ev = t_idx >= TRAIN_END
    score[ev] = clf.predict_proba(flat[ev])[:, 1]
    val = (t_idx >= TRAIN_END) & (t_idx < VAL_END - LEAD_MAX) & ~busyf
    iso = IsotonicRegression(out_of_bounds="clip").fit(score[val], yf[val])
    score[ev] = iso.predict(score[ev])
    score = score.reshape(n_dir, T)

    models = {}
    grid = np.unique(np.quantile(score[:, TRAIN_END:VAL_END], np.linspace(0.95, 0.9995, 40)))
    thr = tune_threshold(score, grid, busy, episodes, cause, n_dir)
    alerts = alerts_from_score(score, thr, busy, VAL_END, T)
    models["Gradient boosted trees"] = evaluate(alerts, episodes, cause, VAL_END, T, n_dir)

    last_week = np.zeros_like(util)
    last_week[:, 7 * DAY - 20:] = util[:, : T - 7 * DAY + 20]
    baselines = {
        "Current utilisation": util,
        "Linear trend, 20 min ahead": np.stack([u + (u - lag(u, 15)) / 15 * 20 for u in util]),
        "Same time last week": last_week,
    }
    for name, s in baselines.items():
        best = tune_threshold(s, np.linspace(0.55, 0.98, 30), busy, episodes, cause, n_dir)
        models[name] = evaluate(alerts_from_score(s, best, busy, VAL_END, T), episodes, cause, VAL_END, T, n_dir)

    # quantile forecast of utilisation 30 minutes ahead
    target = np.stack([np.concatenate([u[30:], np.repeat(u[-1], 30)]) for u in util]).ravel()
    qtrain = (t_idx >= 7 * DAY) & (t_idx < TRAIN_END - 30) & (rng.random(len(yf)) < 0.15)
    test = (t_idx >= VAL_END) & (t_idx < T - 30)
    quantiles = {}
    for level in (0.5, 0.9):
        reg = HistGradientBoostingRegressor(loss="quantile", quantile=level, max_iter=200, learning_rate=0.08,
                                            min_samples_leaf=200, early_stopping=False, random_state=SEED)
        reg.fit(flat[qtrain], target[qtrain])
        pred = np.zeros(len(yf), np.float32)
        pred[ev] = np.clip(reg.predict(flat[ev]), 0.0, 1.0)  # utilisation cannot leave 0-100%
        quantiles[level] = pred.reshape(n_dir, T)
    q50, q90 = quantiles[0.5].ravel()[test], quantiles[0.9].ravel()[test]
    lw = np.concatenate([last_week[:, 10:], last_week[:, -10:]], axis=1).ravel()[test]
    forecast = dict(
        horizon_min=30,
        pinball_p50_model=round(pinball(target[test], q50, 0.5), 5),
        pinball_p50_persistence=round(pinball(target[test], util.ravel()[test], 0.5), 5),
        pinball_p50_last_week=round(pinball(target[test], lw, 0.5), 5),
        p90_coverage=round(float(np.mean(target[test] <= q90)), 3),
    )

    # counterfactual for every alert in the test week, each simulated on its own
    base_episode_at = defaultdict(list)
    for k, s, e in episodes:
        base_episode_at[k].append((s, e))
    outcomes = []
    for k, t in alerts:
        p90_now = quantiles[0.9][:, t].astype(float)
        moved, checks, projected = plan_move(k, t, p90_now, util[:, t].astype(float), profiles,
                                             capacity, links, circuits, services)
        coming = [(s, e) for s, e in base_episode_at[k] if 0 < s - t <= 45]
        o = dict(k=k, t=t, moved=moved, checks=checks, projected=projected, coming=coming,
                 before=0, after=0, new_breach=0, p90=p90_now)
        if moved:
            after_load = apply_move(k, t, moved, load, circuits, profiles)
            _, _, _, b_after = interface_metrics(after_load, capacity, noise)
            window = slice(t, min(T, t + 120))
            o["before"] = int(breach[k, window].sum())
            o["after"] = int(b_after[k, window].sum())
            others = np.arange(n_dir) != k
            o["new_breach"] = int((b_after[others][:, window] & ~breach[others][:, window]).sum())
            o["after_load"] = after_load[k]
        outcomes.append(o)
    acted = [o for o in outcomes if o["moved"]]
    simulated = dict(
        alerts=len(outcomes), moves_proposed=len(acted), no_safe_move=len(outcomes) - len(acted),
        violation_minutes_without=sum(o["before"] for o in acted),
        violation_minutes_with=sum(o["after"] for o in acted),
        new_violation_minutes_elsewhere=sum(o["new_breach"] for o in acted),
    )

    # -------------------- scenarios for the console --------------------
    def directed_name(k):
        link = links[k // 2]
        a, b = link["ends"][k % 2][1], link["ends"][1 - k % 2][1]
        return link["id"], f"{a} → {b}"

    def window_series(k, t0, extra=None):
        span = np.arange(t0 - 90, t0 + 91)
        out = dict(offset=(span - t0).tolist(),
                   util=np.round(util[k, span] * 100, 1).tolist(),
                   risk=np.round(score[k, span] * 100, 1).tolist())
        if extra is not None:
            after_util = np.clip(extra[span] / capacity[k] + noise[0][k, span], 0, 1)
            out["utilAfter"] = np.round(after_util * 100, 1).tolist()
        return out

    def impact(link_id):
        ckts, rows = traverse_impact(edges, link_id)
        order = {"SLA-PLATINUM": 0, "SLA-GOLD": 1, "SLA-SILVER": 2}
        rows.sort(key=lambda r: (order[r["sla"]], r["service"]))
        return dict(circuits=len(ckts), services=len(rows), customers=len({r["customer"] for r in rows}),
                    bySla=dict(Counter(r["sla"].split("-")[1].title() for r in rows)), rows=rows)

    good = [o for o in acted if o["coming"] and o["before"] >= 10 and o["after"] < o["before"] * 0.4
            and o["new_breach"] == 0 and o["coming"][0][0] - o["t"] >= LEAD_MIN]
    scenarios = []
    if good:
        o = max(good, key=lambda o: o["before"])
        link_id, iface = directed_name(o["k"])
        rejected = [c for c in o["checks"] if not c["ok"]]
        passed = [c for c in o["checks"] if c["ok"]]
        scenarios.append(dict(
            id="caught", title="Caught early", linkId=link_id, interface=iface,
            alertOffset=0, episodeOffset=o["coming"][0][0] - o["t"],
            probability=round(float(score[o["k"], o["t"]]) * 100),
            utilNow=round(float(util[o["k"], o["t"]]) * 100),
            p90=round(float(o["p90"][o["k"]]) * 100), projected=round(float(o["projected"][o["k"]]) * 100),
            movedCircuits=len(passed), movedMbps=sum(c["mbps"] for c in passed),
            checks=passed + rejected,
            violationBefore=o["before"], violationAfter=o["after"],
            series=window_series(o["k"], o["t"], o["after_load"]), impact=impact(link_id)))

    alerted = defaultdict(list)
    for k, t in alerts:
        alerted[k].append(t)
    missed = [(k, s, e) for k, s, e in episodes if VAL_END + 120 <= s < T - 120 and cause[k, s] == 3
              and not any(s - 45 <= t < s for t in alerted[k])]
    if missed:
        k, s, e = max(missed, key=lambda m: m[2] - m[1])
        link_id, iface = directed_name(k)
        scenarios.append(dict(id="missed", title="Missed: sudden surge", linkId=link_id, interface=iface,
                              alertOffset=None, episodeOffset=0, series=window_series(k, s), impact=impact(link_id)))
    false = [o for o in outcomes if not o["coming"] and 120 < o["t"] - VAL_END < 7 * DAY - 120
             and not any(abs(s - o["t"]) < 120 for s, _ in base_episode_at[o["k"]])]
    if false:
        o = max(false, key=lambda o: score[o["k"], o["t"]])
        link_id, iface = directed_name(o["k"])
        scenarios.append(dict(id="false", title="False alarm", linkId=link_id, interface=iface,
                              alertOffset=0, episodeOffset=None,
                              probability=round(float(score[o["k"], o["t"]]) * 100),
                              series=window_series(o["k"], o["t"]), impact=impact(link_id)))

    result = dict(
        synthetic=True, seed=SEED,
        network=dict(pops=len(pops), routers=len(routers), links=len(links), directed=n_dir,
                     circuits=len(circuits), services=len(services), days=DAYS),
        graph=dict(edges=len(edges), validation=validation),
        definition=dict(leadMin=LEAD_MIN, leadMax=LEAD_MAX, utilHigh=UTIL_HIGH, latencyMs=LATENCY_LIMIT_MS,
                        lossPct=LOSS_LIMIT_PCT, moveLimit=MOVE_LIMIT, threshold=round(thr, 3)),
        models=models, forecast=forecast, simulatedActions=simulated, scenarios=scenarios,
    )
    ev_test = (t_idx >= VAL_END) & (t_idx < T - LEAD_MAX) & ~busyf
    n_test = sum(VAL_END + 60 <= s < T for _, s, _ in episodes)
    result["detail"] = dict(
        data=[
            dict(split="Train", weeks="1-8 (week 1 builds history)", rows=int(keep.sum()), positives=int(yf[keep].sum()),
                 note="Every positive minute, 12% of the rest"),
            dict(split="Tune", weeks="9-10", rows=int(val.sum()), positives=int(yf[val].sum()),
                 note="Calibration and alert threshold"),
            dict(split="Test", weeks="11-12", rows=int(ev_test.sum()), positives=int(yf[ev_test].sum()),
                 note=f"{n_test} episodes, not used for any choice"),
        ],
        features=feature_importance(clf, flat, yf, val),
        reliability=reliability(score, y, ev_test),
        byCause=recall_by_cause(alerts, episodes, cause, VAL_END, T),
        ontology=ontology_usage(edges),
        alerts=[dict(day=o["t"] // DAY + 1, time=f"{o['t'] % DAY // 60:02d}:{o['t'] % DAY % 60:02d}",
                     link=directed_name(o["k"])[0], interface=directed_name(o["k"])[1],
                     probability=round(float(score[o["k"], o["t"]]) * 100),
                     utilNow=round(float(util[o["k"], o["t"]]) * 100),
                     followedIn=(o["coming"][0][0] - o["t"]) if o["coming"] else None,
                     moved=len(o["moved"]),
                     before=o["before"] if o["moved"] else None, after=o["after"] if o["moved"] else None)
                for o in sorted(outcomes, key=lambda o: o["t"])],
    )
    # half-hour peaks per link direction over the two test weeks, for the interactive chart
    span = slice(VAL_END, T)
    peak = lambda x: np.round(x[:, span].reshape(n_dir, -1, 30).max(axis=2) * 100).astype(int).tolist()
    u, s_ = peak(util), peak(score)
    exposed = [len(traverse_impact(edges, link["id"])[1]) for link in links]
    result["explore"] = dict(
        firstDay=VAL_END // DAY + 1, stepMin=30,
        links=[dict(id=links[k // 2]["id"], direction=directed_name(k)[1], util=u[k], risk=s_[k],
                    peak=max(u[k]), services=exposed[k // 2],
                    episodes=[[(a - VAL_END) // 30, (b - VAL_END) // 30] for j, a, b in episodes if j == k and a >= VAL_END],
                    alerts=[(t - VAL_END) // 30 for j, t in alerts if j == k])
               for k in range(n_dir)],
        tradeoff=[],
    )
    for thr_try in sorted(set([round(float(x), 3) for x in np.linspace(0.05, 0.95, 19)] + [round(thr, 3)])):
        m = evaluate(alerts_from_score(score, thr_try, busy, VAL_END, T), episodes, cause, VAL_END, T, n_dir)
        result["explore"]["tradeoff"].append(dict(threshold=thr_try, recall=m["recall"], precision=m["precision"],
                                                  alerts=m["alerts"], falsePerDay=m["false_alerts_per_day_per_100"]))

    data = HERE / "data"
    data.mkdir(parents=True, exist_ok=True)
    with open(data / "ontology_schema.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Domain", "Source_Class", "Predicate", "Target_Class", "Meaning"])
        w.writerows(ONTOLOGY)
    with open(data / "kg_relationships.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Edge_ID", "Source_System", "Source_ID", "Source_Type", "Relationship", "Target_ID",
                    "Target_Type", "Synthetic"])
        w.writerows([*e, "YES"] for e in edges)
    out = REPO / "src" / "lib" / "aiops" / "congestion-data.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
    if args.export_telemetry:
        import gzip
        with gzip.open(data / "telemetry.csv.gz", "wt", newline="") as f:
            w = csv.writer(f)
            w.writerow(["minute", "link_id", "direction", "util", "latency_ms", "loss_pct"])
            for k in range(n_dir):
                for t in range(T):
                    w.writerow([t, links[k // 2]["id"], k % 2, f"{util[k, t]:.4f}", f"{latency[k, t]:.3f}",
                                f"{loss[k, t]:.4f}"])

    print(json.dumps({k: result[k] for k in ("network", "graph", "definition", "models", "forecast",
                                             "simulatedActions")}, indent=1))
    print("scenarios:", [(s["id"], s["linkId"], s.get("probability"), s.get("violationBefore"),
                          s.get("violationAfter")) for s in scenarios])


if __name__ == "__main__":
    main()
