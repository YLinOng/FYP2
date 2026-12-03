"""Plan search for the demo: the FYP2 IARS engine (A2, or A4 with the Gemini fallback) on live availability.

The engine's own parser, review gate, violation classifier and ranker run unchanged. Only
candidate binding differs from the benchmark, because the app has no case file:

  1. Slots come from the whole 14-day world for the requested services and date.
  2. engine.snapshot.bind_candidates applies the time window and shop filter.
  3. Slots whose staff or resource is already booked are dropped, and so are slots that clash
     with the customer's own confirmed bookings (server.conflicts), so every plan shown can be booked.
  4. Each service keeps at most CAP_K slots, spread evenly over the window as in
     builder.cases_construct.bind_pools (the real-user pack's rule), so a 3-service plan checks at most 12^3.

Three ways in:
  - interpret(text):            a new request, through engine.parse_and_plan_snapshot
  - follow_up(text, intent):    a reply; its grammar-locked fields replace those of the saved intent
  - search(intent):             the requirements form; the intent is checked and searched directly
"""

from __future__ import annotations

import os
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence

from builder.build_real_user_pack import CAP_K
from engine.parser import parse_request
from engine.pipeline import MAX_SERVICES, StatelessIARSEngine
from engine.scheduler import PlanEvaluation, schedule_plans
from engine.snapshot import bind_candidates as snapshot_bind_candidates
from engine.snapshot import slot_sort_key
from evaluation.adapter import A4FallbackConfig, AttemptJournal, GeminiMeaningFallback
from evaluation.runner import CaseInput
from server.conflicts import booking_line, clash_item, first_customer_clash, unit_taken
from server.world import CATEGORIES, World

MAX_PLANS_SHOWN = 20
NEAR_MISSES_SHOWN = 3
CLASH_ITEMS_SHOWN = 5
_CANONICAL = {c.lower(): c for c in CATEGORIES}


# ---------------------------------------------------------------------------
# Candidate binding
# ---------------------------------------------------------------------------


def even_spread(items: Sequence[Any], cap: int) -> list[Any]:
    """Keep ``cap`` items evenly spaced over the sorted list (builder.cases_construct.bind_pools)."""
    if len(items) <= cap:
        return list(items)
    step = (len(items) - 1) / (cap - 1)
    return [items[round(i * step)] for i in range(cap)]


class Binder:
    """Binds an intent to bookable slots for one customer and records what it left out."""

    def __init__(self, world: World, user_bookings: Sequence[Mapping[str, Any]],
                 all_confirmed: Sequence[Mapping[str, Any]]) -> None:
        self.world = world
        self.user_bookings = list(user_bookings)
        self.all_confirmed = list(all_confirmed)
        self.stats: dict[str, dict[str, int]] = {}
        self.clash_groups: list[dict[str, Any]] = []   # one per clashing booking: service, booking, items
        self.out_of_range = False

    def __call__(self, intent: Mapping[str, Any]) -> dict[str, list[Mapping[str, Any]]] | None:
        services = [_CANONICAL.get(str(s).strip().lower()) for s in intent.get("services") or ()]
        if not services or None in services:
            return None
        day = str(intent.get("date") or "")[:10]
        if day not in self.world.dates:
            self.out_of_range = True
            return {svc: [] for svc in services}
        wanted = set(services)
        records = [r for r in self.world.records.values() if r["service"] in wanted and r["date"] == day]
        present = {r["service"] for r in records}
        if present != wanted:  # snapshot binding needs every service present to match the set
            return {svc: [] for svc in services}
        bound = snapshot_bind_candidates(intent, records, self.world.shop_catalogue, max_slots_per_service=None)
        if bound is None:
            return None

        pools: dict[str, list[Mapping[str, Any]]] = {}
        groups: dict[str, dict[str, Any]] = {}
        for svc, kept in bound.items():
            free, taken, clashing = [], 0, 0
            for record in kept:
                raw = self.world.slots[record["slot_id"]]
                if unit_taken(self.world, raw, self.all_confirmed):
                    taken += 1
                    continue
                clash = first_customer_clash(self.world, raw, self.user_bookings)
                if clash:
                    clashing += 1
                    line = booking_line(self.world, clash.booking)
                    group = groups.setdefault(line, {"service": clash.booking["service"], "booking": line, "items": {}})
                    group["items"][clash_item(self.world, raw, clash)] = None
                    continue
                free.append(record)
            free.sort(key=slot_sort_key)
            pools[svc] = even_spread(free, CAP_K)
            self.stats[svc] = {"in_window": len(kept), "taken": taken, "clash": clashing,
                               "free": len(free), "checked": len(pools[svc])}
        self.clash_groups = [{**g, "items": list(g["items"])} for g in groups.values()]
        return pools


class _AppEngine(StatelessIARSEngine):
    """StatelessIARSEngine whose candidate binding is the app's live Binder."""

    def __init__(self, binder: Binder) -> None:
        super().__init__()
        self._binder = binder
        self.bound: dict[str, list[Mapping[str, Any]]] | None = None

    def bind_candidates(self, intent, case_input):  # noqa: D401 - IARSEngine signature
        self.bound = self._binder(intent)
        return self.bound


# ---------------------------------------------------------------------------
# Intent checks shared by follow-ups and the form
# ---------------------------------------------------------------------------


def _valid_clock(value: Any) -> bool:
    text = str(value)
    if text == "24:00":
        return True
    try:
        hour, minute = text.split(":")
        return len(hour) == 2 and len(minute) == 2 and 0 <= int(hour) < 24 and 0 <= int(minute) < 60
    except ValueError:
        return False


def normalize_intent(intent: Mapping[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Canonical intent and the first problem that needs the customer, mirroring the engine's gate."""
    out: dict[str, Any] = {k: intent.get(k) for k in ("services", "date", "time", "order", "budget", "distance")}
    if intent.get("shop"):
        out["shop"] = intent["shop"]
    services: list[str] = []
    for raw in intent.get("services") or ():
        canonical = _CANONICAL.get(str(raw).strip().lower())
        if canonical is None:
            return out, f"unknown_service:{raw}"
        if canonical not in services:
            services.append(canonical)
    out["services"] = services or None
    out["order"] = [s for s in (_CANONICAL.get(str(o).strip().lower()) for o in intent.get("order") or ())
                    if s in services] or None
    if out["order"] and len(out["order"]) < 2:
        out["order"] = None
    time = intent.get("time")
    if isinstance(time, Mapping):
        # Per-service windows keyed by a service no longer requested are dropped
        kept = {k: v for k, v in time.items()
                if k in ("start", "end", "after", "before") or str(k).strip().lower() in {s.lower() for s in services}}
        for window in [kept, *[v for v in kept.values() if isinstance(v, Mapping)]]:
            for key in ("start", "end", "after", "before"):
                if window.get(key) is not None and not _valid_clock(window[key]):
                    return out, "invalid_time"
        out["time"] = kept or None
    for key in ("budget", "distance"):
        if out[key] is not None:
            try:
                out[key] = float(out[key])
            except (TypeError, ValueError):
                return out, f"invalid_{key}"
            if out[key] < 0 or (key == "distance" and out[key] == 0):
                return out, f"invalid_{key}"
    if not services:
        return out, "missing:services"
    if len(services) > MAX_SERVICES:
        return out, f"too_many_services:{len(services)}>{MAX_SERVICES}"
    if not out["date"]:
        return out, "missing:date"
    return out, None


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------


class Planner:
    def __init__(self, world: World, data_dir: Path) -> None:
        self.world = world
        self.data_dir = data_dir

    @property
    def fallback_available(self) -> bool:
        return bool(os.environ.get("GEMINI_API_KEY"))

    def _fallback(self) -> GeminiMeaningFallback:
        journal = AttemptJournal(self.data_dir / "model_attempts.jsonl")
        return GeminiMeaningFallback(config=A4FallbackConfig(), journal=journal,
                                     api_key=os.environ.get("GEMINI_API_KEY"))

    def interpret(self, text: str, binder: Binder, *, use_fallback: bool) -> dict[str, Any]:
        """A new request through the engine: A2 (grammar only) or A4 (grammar + Gemini fallback)."""
        case = CaseInput(case_id="easybook-demo", request_text=text, scenario_clock_iso=self.world.clock_iso,
                         candidate_slots=(), vendor_opening_hours={}, shop_catalogue=self.world.shop_catalogue,
                         travel_matrix=self.world.travel_matrix)
        condition, fallback_note = "A2", None
        engine = _AppEngine(binder)
        if use_fallback and self.fallback_available:
            condition = "A4"
            try:
                result = engine.parse_and_plan_snapshot(case, fallback=self._fallback())
            except Exception as exc:  # quota or provider stop: answer grammar-only instead
                condition, fallback_note = "A2", f"Gemini fallback unavailable ({type(exc).__name__}); grammar only."
                engine = _AppEngine(binder)
                result = engine.parse_and_plan_snapshot(case)
        else:
            result = engine.parse_and_plan_snapshot(case)

        meta = {"condition": condition, "fallback_note": fallback_note}
        intent = dict(result.extracted_intent or {})
        if result.status == "outside_research_scope":
            return self._blocked("out_of_scope", result.status_reason, intent, meta)
        if result.status != "completed":
            return self._blocked("clarification", result.status_reason, intent, meta)
        if engine.bound is None:
            return self._blocked("clarification", result.status_reason or "intent_candidate_mismatch", intent, meta)
        return self._ranked(intent, engine.bound, binder, meta)

    def follow_up(self, text: str, previous: Mapping[str, Any], binder: Binder) -> dict[str, Any]:
        """A reply: its grammar-locked fields replace the saved intent's, then the intent is searched."""
        parsed = parse_request(text, self.world.clock_iso, self.world.shop_catalogue)
        meta = {"condition": "A2", "fallback_note": None}
        if parsed.outside_research_scope:
            return self._blocked("out_of_scope", "service_outside_research_categories", dict(previous), meta)
        merged = dict(previous)
        for field, value in parsed.locked_fields.items():
            merged[field] = value
        if "services" in parsed.locked_fields and "order" not in parsed.locked_fields:
            merged["order"] = previous.get("order")  # pruned to the new services by normalize_intent
        blocking = [f for f in parsed.tentative_fields if f not in parsed.locked_fields]
        for field in blocking:
            merged[field] = None
        if blocking or parsed.unsupported_conditions:
            reasons = []
            if blocking:
                reasons.append(f"tentative:{','.join(sorted(blocking))}")
            if parsed.unsupported_conditions:
                reasons.append(f"unsupported:{','.join(parsed.unsupported_conditions)}")
            normalized, _ = normalize_intent(merged)
            return self._blocked("clarification", ";".join(reasons), normalized, meta)
        return self.search(merged, binder, meta=meta)

    def search(self, intent: Mapping[str, Any], binder: Binder, *, meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
        meta = dict(meta or {"condition": "form", "fallback_note": None})
        normalized, problem = normalize_intent(intent)
        if problem is None:
            try:
                requested = date.fromisoformat(str(normalized["date"])[:10])
            except ValueError:
                problem = "invalid_date"
            else:
                if requested < self.world.clock_date:
                    problem = "past_date"
        if problem:
            return self._blocked("clarification", problem, normalized, meta)
        bound = binder(normalized)
        if bound is None:
            return self._blocked("clarification", "intent_candidate_mismatch", normalized, meta)
        return self._ranked(normalized, bound, binder, meta)

    # -- results -----------------------------------------------------------

    def _blocked(self, status: str, reason: str | None, intent: Mapping[str, Any], meta: Mapping[str, Any]) -> dict[str, Any]:
        normalized, _ = normalize_intent(intent)
        message, quick = blocked_reply(self.world, status, reason or "", normalized)
        return {"status": status, "status_reason": reason, "intent": normalized,
                "reply": {"message": message, "quick_replies": quick}, "plans": [], "near_misses": [],
                "summary": None, **meta}

    def _ranked(self, intent: Mapping[str, Any], bound: Mapping[str, Sequence[Mapping[str, Any]]],
                binder: Binder, meta: Mapping[str, Any]) -> dict[str, Any]:
        normalized, _ = normalize_intent(intent)
        if binder.out_of_range:
            return self._blocked("clarification", "date_outside_world", normalized, meta)
        sched = schedule_plans(bound, normalized, self.world.travel_matrix)
        codes = Counter(code for ev in sched.evaluations.values() for code in ev.violations)
        plans = [self._plan(ev, rank) for rank, ev in enumerate(sched.ranked_feasible[:MAX_PLANS_SHOWN], 1)]
        # The closest schedules that break a requirement, shown after the suitable ones (or alone).
        nearest = sorted((ev for ev in sched.evaluations.values() if ev.violations),
                         key=lambda ev: (len(ev.violations), ev.total_price, ev.first_start_iso, ev.slot_ids))
        misses = [self._plan(ev, None) for ev in nearest[:NEAR_MISSES_SHOWN]]
        summary = {
            "evaluated": len(sched.evaluations),
            "feasible": len(sched.ranked_feasible),
            "violation_counts": dict(sorted(codes.items())),
            "pools": binder.stats,
            "cap_per_service": CAP_K,
            **_capped_clashes(binder.clash_groups, CLASH_ITEMS_SHOWN),
        }
        return {"status": "ready", "status_reason": None, "intent": normalized,
                "reply": {"message": ranked_reply(self.world, normalized, summary), "quick_replies": []},
                "plans": plans, "near_misses": misses, "summary": summary, **meta}

    def _plan(self, ev: PlanEvaluation, rank: int | None) -> dict[str, Any]:
        raws = sorted((self.world.slots[sid] for sid in ev.slot_ids), key=self.world.abs_minutes)
        slots = [slot_view(self.world, raw) for raw in raws]
        legs = []
        for prev, nxt in zip(raws, raws[1:]):
            minutes, km = self.world.travel(prev["vendor_id"], nxt["vendor_id"])
            legs.append({"from_slot_id": prev["slot_id"], "to_slot_id": nxt["slot_id"], "travel_minutes": minutes,
                         "distance_km": km, "gap_minutes": self.world.abs_minutes(nxt)[0] - self.world.abs_minutes(prev)[1]})
        return {"plan_id": ev.plan_id, "rank": rank, "slot_ids": list(ev.slot_ids), "slots": slots, "legs": legs,
                "total_price": ev.total_price, "total_travel_km": round(ev.total_travel_km, 3),
                "mean_review": round(ev.mean_review_score, 2),
                "utility": None if ev.utility is None else round(ev.utility, 4),
                "violations": sorted(ev.violations)}


def _capped_clashes(groups: Sequence[Mapping[str, Any]], limit: int) -> dict[str, Any]:
    """The first ``limit`` left-out times, still grouped by booking, and how many more were left out."""
    shown, room = [], limit
    for group in groups:
        if room <= 0:
            break
        items = group["items"][:room]
        shown.append({**group, "items": items})
        room -= len(items)
    total = sum(len(g["items"]) for g in groups)
    return {"clash_groups": shown, "clash_more": total - (limit - room)}


def slot_view(world: World, raw: Mapping[str, Any]) -> dict[str, Any]:
    record = world.records[raw["slot_id"]]
    vendor = world.vendors[raw["vendor_id"]]
    package = world.packages[raw["package_id"]]
    return {"slot_id": raw["slot_id"], "service": raw["category"], "vendor_id": raw["vendor_id"],
            "vendor_name": vendor["name"], "area": vendor["area"], "package_id": raw["package_id"],
            "package_name": package["name"], "date": raw["date"], "start": record["start"], "end": record["end"],
            "duration_minutes": int(raw["end_min"]) - int(raw["start_min"]), "price": float(raw["price_rm"]),
            "review_score": vendor["mean_review"], "distance_from_kl_km": vendor["dist_from_kl_km"]}


# ---------------------------------------------------------------------------
# Planner replies
# ---------------------------------------------------------------------------


def day_label(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def _range_label(world: World) -> str:
    return f"{day_label(world.dates[0])} to {day_label(world.dates[-1])} 2025"


_SERVICE_WORDS = {"Hair": "haircut", "Nail": "manicure", "Facial": "facial", "Badminton": "badminton",
                  "Gym": "gym session", "Swimming": "swimming"}
_UNSUPPORTED_TEXT = {
    "recurring_booking": "I can only book one day at a time, not a repeating booking.",
    "group_booking": "Each booking is for one person.",
    "waitlist_or_tentative": "I can't hold a tentative or waitlisted booking.",
    "vague_time": "That time is too vague to search.",
    "approximate_time": "That time is approximate.",
    "contradictory_order": "The order of the services contradicts itself.",
    "contradictory_date": "The date and weekday you gave don't match.",
    "invalid_calendar_date": "That date doesn't exist.",
    "past_date_phrase": "That date is in the past.",
}


def blocked_reply(world: World, status: str, reason: str, intent: Mapping[str, Any]) -> tuple[str, list[dict[str, str]]]:
    edit = {"label": "Complete details", "action": "edit"}
    if status == "out_of_scope":
        return ("EasyBook plans hair, nail, facial, badminton, gym and swimming bookings. "
                "That request is outside these six services.", [])
    parts = reason.split(";") if reason else []
    keys = {p.split(":", 1)[0]: (p.split(":", 1)[1] if ":" in p else "") for p in parts}
    if "date_outside_world" in keys:
        return (f"Availability covers {_range_label(world)} only. Which day in that range would you like?",
                [*_date_choices(world), edit])
    if "past_date" in keys:
        return (f"That date has passed. Today is {day_label(world.clock_date.isoformat())} 2025. "
                "Which upcoming day would you like?", [*_date_choices(world), edit])
    if "too_many_services" in keys:
        return (f"A plan can hold up to {MAX_SERVICES} services. Which {MAX_SERVICES} would you like?", [edit])
    missing = keys.get("missing", "")
    if "services" in missing:
        return ("Which service would you like to book?",
                [{"label": _SERVICE_WORDS[c].capitalize(), "text": _SERVICE_WORDS[c]} for c in CATEGORIES])
    if "date" in missing:
        return ("Which day would you like? Please include the date; no date is assumed.", [*_date_choices(world), edit])
    notes = [_UNSUPPORTED_TEXT.get(code, code.replace("_", " ")) for code in keys.get("unsupported", "").split(",") if code]
    tentative = [f for f in keys.get("tentative", "").split(",") if f]
    if "time" in tentative:
        return (" ".join([*notes[:1], "What time range should the plan fit in?"]).strip(),
                [{"label": "9am to 12pm", "text": "between 9am and 12pm"},
                 {"label": "12pm to 5pm", "text": "between 12pm and 5pm"},
                 {"label": "5pm to 10pm", "text": "between 5pm and 10pm"}, edit])
    if "date" in tentative:
        return (" ".join([*notes[:1], "Which date do you mean?"]).strip(), [*_date_choices(world), edit])
    if "order" in tentative:
        return ("I couldn't settle the order of your services. Set it in the requirements.", [edit])
    if notes:
        return (" ".join(notes) + " Check the requirements, then search for a single booking.",
                [{"label": "Search for one booking", "action": "search"}, edit])
    if reason.startswith("invalid_") or reason.startswith("unknown_service"):
        return ("Some of those details aren't valid. Check the requirements.", [edit])
    return ("I need a few more details before I can search.", [edit])


def _date_choices(world: World, count: int = 4) -> list[dict[str, str]]:
    choices = []
    for day in world.dates[:count]:
        d = date.fromisoformat(day)
        choices.append({"label": day_label(day), "text": f"on {d.day} {d.strftime('%B')}"})
    return choices


def ranked_reply(world: World, intent: Mapping[str, Any], summary: Mapping[str, Any]) -> str:
    day = day_label(str(intent["date"]))
    clashes = sum(p["clash"] for p in summary["pools"].values())
    hidden = f" {clashes} times were left out because they clash with your bookings." if clashes else ""
    if summary["feasible"]:
        best = "The best match is first." if summary["feasible"] > 1 else ""
        return (f"I checked {summary['evaluated']} schedules on {day}: {summary['feasible']} fit every "
                f"requirement. {best}{hidden}").strip()
    empty = [svc for svc, pool in summary["pools"].items() if not pool["checked"]]
    if empty:
        return (f"No {', '.join(_SERVICE_WORDS[s] for s in empty)} times are free on {day} within your "
                f"requirements.{hidden} Try another day or time.")
    codes = ", ".join(f"{n} {code.replace('-', ' ')}" for code, n in summary["violation_counts"].items())
    return (f"None of the {summary['evaluated']} schedules on {day} fit every requirement ({codes}).{hidden} "
            "The closest ones are shown below; change a requirement to find one you can book.")
