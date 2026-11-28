"""Candidate slot binding for A1, A2, and A4 (uncapped by default)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence


def slot_sort_key(slot: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """Protocol earliest-first ordering: start, vendor, package, slot ID."""
    return (
        str(slot.get("start", "")),
        str(slot.get("vendor_id", slot.get("vendor", ""))),
        str(slot.get("package_id", slot.get("package", ""))),
        str(slot.get("slot_id", "")),
    )


def _norm(text: Any) -> str:
    return str(text).strip().lower()


def _slot_date(slot: Mapping[str, Any]) -> str:
    if slot.get("date"):
        return str(slot["date"]).strip()[:10]
    start = str(slot.get("start", "")).strip()
    return start[:10] if len(start) >= 10 and start[4] == "-" else ""


def _time_of_day_minutes(ts: str, *, is_end: bool = False) -> float:
    """Convert an ISO-8601 timestamp or 'HH:MM' string into minutes from midnight (0..1440)."""
    text = ts.strip()
    if "T" in text or " " in text:
        dt = datetime.fromisoformat(text)
        mins = dt.hour * 60.0 + dt.minute + dt.second / 60.0
        # Treat an end timestamp at 00:00 as 24:00 (closing midnight)
        if is_end and mins == 0.0:
            return 1440.0
        return mins
    parts = text.split(":")
    if len(parts) < 2:
        raise ValueError(f"Unsupported time format: {ts!r}")
    hours = int(parts[0])
    minutes = int(parts[1])
    seconds = float(parts[2]) if len(parts) > 2 else 0.0
    total = hours * 60.0 + minutes + seconds / 60.0
    if is_end and total == 0.0:
        return 1440.0
    return total


def _minutes_from_day_start(ts: str, day: str) -> float | None:
    """Minutes from midnight of ``day`` (so 00:30 the next day is 1470); None if not a timestamp."""
    text = ts.strip()
    if not day or ("T" not in text and " " not in text):
        return None
    moment = datetime.fromisoformat(text)
    midnight = datetime.fromisoformat(day).replace(tzinfo=moment.tzinfo)
    return (moment - midnight).total_seconds() / 60.0


def _fits_window(slot: Mapping[str, Any], window: Mapping[str, Any] | None, day: str = "") -> bool:
    """Return True iff the slot falls completely inside the given [start, end] time window.

    A window whose end is at or before its start ends the next day (21:00-01:30). Slot times are
    measured from midnight of ``day`` (the requested date), so a slot ending after midnight counts.
    """
    if not window:
        return True
    win_start_raw = window.get("start") or window.get("after")
    win_end_raw = window.get("end") or window.get("before")
    win_start = _time_of_day_minutes(str(win_start_raw), is_end=False) if win_start_raw is not None else None
    win_end = _time_of_day_minutes(str(win_end_raw), is_end=True) if win_end_raw is not None else None
    if win_start is not None and win_end is not None and win_end <= win_start:
        win_end += 1440.0

    base = day or _slot_date(slot)
    slot_start = _minutes_from_day_start(str(slot["start"]), base)
    slot_end = _minutes_from_day_start(str(slot["end"]), base)
    if slot_start is None or slot_end is None:
        slot_start = _time_of_day_minutes(str(slot["start"]), is_end=False)
        slot_end = _time_of_day_minutes(str(slot["end"]), is_end=True)

    if win_start is not None and slot_start < win_start - 1e-9:
        return False
    if win_end is not None and slot_end > win_end + 1e-9:
        return False
    return True


def _extract_windows(
    time_spec: Any,
) -> tuple[Mapping[str, Any] | None, dict[str, Mapping[str, Any]]]:
    """Support whole-visit, nested per_service, or flat service-keyed time specs."""
    if not isinstance(time_spec, Mapping):
        return None, {}

    whole: Mapping[str, Any] | None = None
    per_service: dict[str, Mapping[str, Any]] = {}

    if "start" in time_spec or "end" in time_spec or "after" in time_spec or "before" in time_spec:
        whole = time_spec
    if isinstance(time_spec.get("whole_visit"), Mapping):
        whole = time_spec["whole_visit"]

    if isinstance(time_spec.get("per_service"), Mapping):
        for svc, win in time_spec["per_service"].items():
            if isinstance(win, Mapping):
                per_service[_norm(svc)] = win

    reserved = {"start", "end", "after", "before", "whole_visit", "per_service"}
    for key, val in time_spec.items():
        if key not in reserved and isinstance(val, Mapping):
            per_service[_norm(key)] = val

    return whole, per_service


def _resolve_allowed_vendor_ids(
    shop_query: Any,
    shop_catalogue: Mapping[str, Any],
) -> set[str] | None:
    """Resolve a named shop string to matching vendor IDs using the public shop catalogue."""
    if not shop_query:
        return None
    target = _norm(shop_query)
    allowed: set[str] = {target}

    vendors = shop_catalogue.get("vendors", shop_catalogue) if isinstance(shop_catalogue, Mapping) else {}
    if isinstance(vendors, Mapping):
        for vid, meta in vendors.items():
            vid_norm = _norm(vid)
            names = [vid_norm]
            if isinstance(meta, Mapping):
                for key in ("name", "shop_name", "vendor_name", "display_name"):
                    if meta.get(key):
                        names.append(_norm(meta[key]))
                for alias in meta.get("aliases", ()):
                    names.append(_norm(alias))
            elif isinstance(meta, str):
                names.append(_norm(meta))
            if target in names:
                allowed.add(vid_norm)
                allowed.update(names)
    elif isinstance(vendors, Sequence) and not isinstance(vendors, (str, bytes)):
        for meta in vendors:
            if not isinstance(meta, Mapping):
                continue
            vid_norm = _norm(meta.get("vendor_id", meta.get("id", "")))
            names = [vid_norm]
            for key in ("name", "shop_name", "vendor_name", "display_name"):
                if meta.get(key):
                    names.append(_norm(meta[key]))
            for alias in meta.get("aliases", ()):
                names.append(_norm(alias))
            if target in names:
                allowed.add(vid_norm)
                allowed.update(names)

    return allowed


def _slot_matches_shop(slot: Mapping[str, Any], allowed: set[str] | None) -> bool:
    if allowed is None:
        return True
    candidates = {
        _norm(slot.get("vendor_id", "")),
        _norm(slot.get("vendor", "")),
        _norm(slot.get("vendor_name", "")),
        _norm(slot.get("shop_name", "")),
    } - {""}
    return bool(candidates & allowed)


def bind_candidates(
    intent: Mapping[str, Any],
    candidate_slots: Sequence[Mapping[str, Any]],
    shop_catalogue: Mapping[str, Any],
    *,
    max_slots_per_service: int | None = None,
) -> dict[str, list[Mapping[str, Any]]] | None:
    """Bind a parsed or form intent to a case's candidate slots.

    Returns:
      - None if the requested service set does not exactly match the case's service set
        (triggers `intent_candidate_mismatch` in A2/A4 and `needs_review` in A1).
      - dict[service_key, ordered_slots] otherwise (a service pool may be empty if
        date/time/shop filters exclude all slots for that service).

    Setting `max_slots_per_service=None` (default) removes the silent 12-slot cap.
    """
    raw_services = intent.get("services")
    if not raw_services:
        return None

    requested_services = {_norm(s) for s in raw_services if str(s).strip()}
    if not requested_services:
        return None

    # Group raw slots by normalized service key while preserving original service label
    case_pools: dict[str, list[Mapping[str, Any]]] = {}
    canonical_key_map: dict[str, str] = {}
    for slot in candidate_slots:
        raw_svc = str(slot.get("service", "")).strip()
        if not raw_svc:
            continue
        svc_norm = _norm(raw_svc)
        canonical_key_map.setdefault(svc_norm, raw_svc)
        case_pools.setdefault(svc_norm, []).append(slot)

    if not case_pools:
        # 0 candidate slots in the case: return empty pools so scheduler yields selected_plan_id=None
        # without triggering intent_candidate_mismatch (scoring.py still verifies intent_exact).
        return {str(s).strip(): [] for s in raw_services if str(s).strip()}

    # Exact service-set match required by protocol
    if requested_services != set(case_pools.keys()):
        return None

    target_date = str(intent.get("date") or "").strip()[:10]
    whole_window, per_service_windows = _extract_windows(intent.get("time"))
    shop_query = intent.get("shop") or intent.get("shop_name") or intent.get("vendor")
    allowed_vendors = _resolve_allowed_vendor_ids(shop_query, shop_catalogue)

    bound: dict[str, list[Mapping[str, Any]]] = {}
    for svc_norm in sorted(case_pools.keys()):
        svc_window = per_service_windows.get(svc_norm)
        kept = [
            slot
            for slot in case_pools[svc_norm]
            if (not target_date or _slot_date(slot) == target_date)
            and _fits_window(slot, whole_window, target_date)
            and _fits_window(slot, svc_window, target_date)
            and _slot_matches_shop(slot, allowed_vendors)
        ]
        kept.sort(key=slot_sort_key)
        if max_slots_per_service is not None:
            kept = kept[:max_slots_per_service]
        bound[canonical_key_map[svc_norm]] = kept

    return bound