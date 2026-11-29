"""Reference plan enumerator and CP-SAT cross-check used to build gold labels.

Labels use the 4 active codes only (customer-overlap within the plan, travel-buffer, budget,
distance). Existing bookings, staff and resources are never read (user decision 29 Nov 2026).

Travel uses the stored TomTom matrix (data/travel_matrix/tomtom_matrix.json, traffic-free car
routing): travel-buffer compares the gap with the pair's whole minutes (rounded up), and the
utility's proximity term sums road kilometres. The matrix is read here directly, never through
engine/ or common.travel_matrix, so references stay independent of the runtime code.
"""
import itertools
import json
from functools import lru_cache

from ortools.sat.python import cp_model

from common.paths import TRAVEL_MATRIX

TRAVEL_PROFILE = "tomtom-v1-car-no-traffic-v1"


@lru_cache(maxsize=1)
def _tomtom_pairs() -> dict:
    data = json.loads(TRAVEL_MATRIX.read_text(encoding="utf-8"))
    if data.get("profile") != TRAVEL_PROFILE:
        raise ValueError(f"Unexpected travel matrix profile {data.get('profile')!r}")
    return data["pairs"]


def travel_matrix_info() -> dict:
    """Profile and snapshot version of the matrix the labels are built from."""
    data = json.loads(TRAVEL_MATRIX.read_text(encoding="utf-8"))
    return {"profile": data["profile"], "snapshot_version": data["snapshot_version"], "pairs": len(data["pairs"])}


def _pair(s1: dict, s2: dict) -> dict | None:
    if s1["vendor_id"] == s2["vendor_id"]:
        return None
    try:
        return _tomtom_pairs()[f"{s1['vendor_id']}>{s2['vendor_id']}"]
    except KeyError:
        raise KeyError(f"TomTom matrix has no entry {s1['vendor_id']}>{s2['vendor_id']}") from None


def travel_minutes(s1: dict, s2: dict) -> int:
    pair = _pair(s1, s2)
    return 0 if pair is None else int(pair["minutes"])


def road_km(s1: dict, s2: dict) -> float:
    pair = _pair(s1, s2)
    return 0.0 if pair is None else round(pair["meters"] / 1000.0, 3)


def sen(amount_rm: float) -> int:
    """Ringgit to whole sen (1/100 RM), so prices such as RM21.60 and budgets compare exactly."""
    return int(round(float(amount_rm) * 100))


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def ordered_plan_indices(slots: tuple[dict, ...], order_edges: list[tuple[int, int]]) -> list[int]:
    n = len(slots)
    indeg = [0] * n
    adj = {i: [] for i in range(n)}
    for u, v in order_edges:
        adj[u].append(v)
        indeg[v] += 1
    ready = [i for i in range(n) if indeg[i] == 0]
    order = []
    while ready:
        ready.sort(key=lambda i: (slots[i]["start_min"], slots[i]["slot_id"]))
        curr = ready.pop(0)
        order.append(curr)
        for nxt in adj[curr]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
    return order if len(order) == n else sorted(range(n), key=lambda i: (slots[i]["start_min"], slots[i]["slot_id"]))


def classify_plan(
    plan: tuple[dict, ...],
    intent: dict,
    bookings: list[dict],
    customer_id: str,
) -> set[str]:
    """The 4 active codes: customer-overlap, travel-buffer, budget, distance.

    customer-overlap means two services of this plan overlap (one customer cannot attend
    both). Existing bookings, staff and resources are not known at evaluation time, so
    ``bookings`` and ``customer_id`` are accepted for call compatibility and ignored.
    """
    viols = set()
    for i in range(len(plan)):
        for j in range(i + 1, len(plan)):
            s1, s2 = plan[i], plan[j]
            if overlaps(s1["start_min"], s1["end_min"], s2["start_min"], s2["end_min"]):
                viols.add("customer-overlap")

    edges = [tuple(e) for e in intent.get("order_edges", [])]
    seq = ordered_plan_indices(plan, edges)
    for k in range(len(seq) - 1):
        a, b = plan[seq[k]], plan[seq[k + 1]]
        gap = b["start_min"] - a["end_min"]
        if gap < travel_minutes(a, b):
            viols.add("travel-buffer")

    if intent.get("budget_rm") is not None:
        # Compared in sen so published rates add up exactly (equal is allowed)
        if sum(sen(s["price_rm"]) for s in plan) > sen(intent["budget_rm"]):
            viols.add("budget")

    if intent.get("distance_km") is not None:
        if max(s["dist_from_kl_km"] for s in plan) > intent["distance_km"]:
            viols.add("distance")

    return viols


def plan_utility(plan: tuple[dict, ...], order_edges: list[tuple[int, int]]) -> float:
    mean_rev = sum(s["mean_review"] for s in plan) / len(plan)
    seq = ordered_plan_indices(plan, order_edges)
    inter_km = sum(road_km(plan[seq[k]], plan[seq[k + 1]]) for k in range(len(seq) - 1))
    return 0.6 * ((mean_rev - 1.0) / 4.0) + 0.4 * max(0.0, 1.0 - inter_km / 20.0)


def evaluate_pools(pools: list[list[dict]], intent: dict, bookings: list[dict], customer_id: str) -> dict:
    edges = [tuple(e) for e in intent.get("order_edges", [])]
    feasible = []
    all_labels = {}
    for combo in itertools.product(*pools):
        key = tuple(s["slot_id"] for s in combo)
        v = sorted(classify_plan(combo, intent, bookings, customer_id))
        all_labels[key] = v
        if not v:
            u = plan_utility(combo, edges)
            # Ties: lower price, earlier first start, then the canonical (sorted) slot-ID tuple,
            # the same rule as engine/scheduler.py and evaluation/scoring.py
            feasible.append((
                -round(u, 9),
                sum(s["price_rm"] for s in combo),
                min(s["start_min"] for s in combo),
                tuple(sorted(key)),
                key,
                round(u, 6),
            ))
    feasible.sort()
    best_plan = list(feasible[0][4]) if feasible else None
    best_u = feasible[0][5] if feasible else None
    return {
        "total_plans": len(all_labels),
        "feasible_set": {f[4] for f in feasible},
        "best_plan": best_plan,
        "best_utility": best_u,
        "labels": all_labels,
    }


def cpsat_feasible_set(pools: list[list[dict]], intent: dict, bookings: list[dict], customer_id: str) -> set[tuple[str, ...]]:
    model = cp_model.CpModel()
    n = len(pools)
    x = [[model.NewBoolVar(f"x_{i}_{j}") for j in range(len(pools[i]))] for i in range(n)]

    for i in range(n):
        model.AddExactlyOne(x[i])
        for j, s in enumerate(pools[i]):
            if intent.get("distance_km") is not None and s["dist_from_kl_km"] > intent["distance_km"]:
                model.Add(x[i][j] == 0)

    for i in range(n):
        for k in range(i + 1, n):
            for j1, s1 in enumerate(pools[i]):
                for j2, s2 in enumerate(pools[k]):
                    if overlaps(s1["start_min"], s1["end_min"], s2["start_min"], s2["end_min"]):
                        model.AddBoolOr([x[i][j1].Not(), x[k][j2].Not()])

    if intent.get("budget_rm") is not None:
        model.Add(
            sum(sen(s["price_rm"]) * x[i][j] for i in range(n) for j, s in enumerate(pools[i]))
            <= sen(intent["budget_rm"])
        )

    # Valid execution permutations honoring explicit order edges
    edges = [tuple(e) for e in intent.get("order_edges", [])]
    valid_perms = []
    for p in itertools.permutations(range(n)):
        pos = {svc: idx for idx, svc in enumerate(p)}
        if all(pos[u] < pos[v] for u, v in edges):
            valid_perms.append(p)

    perm_vars = [model.NewBoolVar(f"p_{idx}") for idx in range(len(valid_perms))]
    model.AddExactlyOne(perm_vars)

    for p_idx, perm in enumerate(valid_perms):
        p_var = perm_vars[p_idx]
        for step in range(n - 1):
            u, v = perm[step], perm[step + 1]
            for j1, s1 in enumerate(pools[u]):
                for j2, s2 in enumerate(pools[v]):
                    # Adjacent pair must be non-negative and clear travel-buffer
                    if s2["start_min"] - s1["end_min"] < travel_minutes(s1, s2):
                        model.AddBoolOr([p_var.Not(), x[u][j1].Not(), x[v][j2].Not()])

    class Collector(cp_model.CpSolverSolutionCallback):
        def __init__(self):
            super().__init__()
            self.sols = set()

        def on_solution_callback(self):
            chosen = tuple(
                pools[i][j]["slot_id"]
                for i in range(n)
                for j in range(len(pools[i]))
                if self.Value(x[i][j]) == 1
            )
            self.sols.add(chosen)

    solver = cp_model.CpSolver()
    solver.parameters.enumerate_all_solutions = True
    solver.parameters.random_seed = 42
    solver.parameters.num_search_workers = 1
    solver.parameters.max_time_in_seconds = 10.0

    collector = Collector()
    status = solver.SearchForAllSolutions(model, collector)
    assert status in (cp_model.OPTIMAL, cp_model.INFEASIBLE), f"Unexpected CP-SAT status: {status}"
    return collector.sols