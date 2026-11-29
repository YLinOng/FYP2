"""Build the FYP2 world snapshot v3 (booking-benchmark-v3) from real Klang Valley shops.

Run from the repo root:
    python -m builder.build_world                      # dry run: build and summarise, write nothing
    python -m builder.build_world --out PATH           # write the snapshot to PATH (never overwrites)
    python -m builder.build_world --days 14 --out PATH # longer window from 2025-07-16 (weekday hours applied)
    python -m builder.build_world --install            # archive the current snapshot and TomTom matrix
                                                       # to data/snapshot/history/, then write SNAPSHOT

User decisions (29 Nov 2026): 40 shops, all in the six research categories (Hair, Nail, Facial,
Badminton 7 each; Gym, Swimming 6 each): the main FYP's 24 C1-C6 shops plus 16 new real shops.
No out-of-scope vendors. Public facts are used where recorded, generated values elsewhere:

  public     name, address, town, sources (both source files); hours where FYP marks them verified
             or the new shop's operator page publishes them; package prices where FYP's price basis
             is published (or derived from a published rate)
  located    FYP's recorded points (official pin or approximate anchor); new shops from published GPS
             or TomTom Search geocoding (builder.geocode_new_shops, reviewed retries applied)
  generated  hours elsewhere, other packages and prices, review scores, slot times, staff/resources

Inputs: data/snapshot/sources/{fyp_shops_c1_c6, new_shops_v3, new_shops_v3_geocoded,
new_shops_v3_geocode_retries}.json. Their SHA-256 values are stored in the snapshot.
The v2 snapshot (fictional vendors) and its builder remain in Git history; --install also keeps a
copy of the replaced snapshot and matrix in data/snapshot/history/.
"""
import argparse
import hashlib
import json
import math
import sys
from datetime import date, timedelta
from pathlib import Path

from common.paths import ROOT, SNAPSHOT, SNAPSHOT_DIR, TRAVEL_MATRIX

SNAPSHOT_VERSION = "booking-benchmark-v3"
KL_CENTER = (3.1390, 101.6869)
DATES = ["2025-07-16", "2025-07-17", "2025-07-18"]  # Wed, Thu, Fri
SOURCES = SNAPSHOT_DIR / "sources"
FYP_SHOPS = SOURCES / "fyp_shops_c1_c6.json"
NEW_SHOPS = SOURCES / "new_shops_v3.json"
GEOCODED = SOURCES / "new_shops_v3_geocoded.json"
RETRIES = SOURCES / "new_shops_v3_geocode_retries.json"
HISTORY = SNAPSHOT_DIR / "history"

ORDER = ["Hair", "Nail", "Facial", "Badminton", "Gym", "Swimming"]
EXPECTED_COUNTS = {"Hair": 7, "Nail": 7, "Facial": 7, "Badminton": 7, "Gym": 6, "Swimming": 6}
GROUP = {"Hair": "wellness", "Nail": "wellness", "Facial": "wellness",
         "Badminton": "sports", "Gym": "sports", "Swimming": "sports"}

# Generated package tiers per category: (tier, duration_min, base_price_rm). Same tiers as v2.
TIERS = {
    "Hair":      [("Budget", 45, 50), ("Standard", 60, 85),  ("Premium", 90, 145)],
    "Nail":      [("Budget", 45, 48), ("Standard", 60, 92),  ("Premium", 90, 160)],
    "Facial":    [("Budget", 45, 95), ("Standard", 60, 160), ("Premium", 90, 230)],
    "Badminton": [("Budget", 60, 18), ("Standard", 60, 32),  ("Premium", 120, 68)],
    "Gym":       [("Budget", 60, 30), ("Standard", 60, 58),  ("Premium", 90, 100)],
    "Swimming":  [("Budget", 60, 20), ("Standard", 90, 52),  ("Premium", 120, 120)],
}
PACKAGES_PER_VENDOR = 3
MAX_PACKAGE_MIN = 120
# Generated hours (as in v2): wellness 09:00-21:00, sports 07:00-22:00
GENERATED_HOURS = {"wellness": (540, 1260), "sports": (420, 1320)}
# Generated late hours to 02:00 the next day (like v2's late Badminton/Gym vendors), only for shops
# without public hours: the two Anytime Fitness clubs and two badminton halls.
LATE_KEYS = {"fitness-02", "fitness-03", "badminton-03", "new-badminton-mba-bandar-puteri"}
LATE_CLOSE_MIN, LATE_STARTS = 1560, [1290, 1350, 1410]  # 21:30, 22:30, 23:30
STARTS_PER_DAY = 10
# Published hours that differ by weekday (Mon=0 .. Sun=6): {key: {weekday: (open_min, close_min)}}.
# The default Wed-Fri dates never hit these; they apply only to longer windows (--days).
# Fitness First Nu Empire / The Curve publish Mon-Fri only, so their weekday hours are kept.
WEEKDAY_HOURS = {
    "new-hair-toniandguy-troika": {0: (630, 1110), 6: (630, 1110)},  # Mon, Sun 10:30-18:30
    **{k: {5: (600, 1080), 6: (600, 1080)} for k in (                 # Sat, Sun 10:00-18:00
        "new-facial-beaute-ekocheras", "new-facial-beaute-nu-empire", "new-facial-beaute-kota-damansara")},
}


def window_dates(days: int) -> list[str]:
    first = date.fromisoformat(DATES[0])
    return [(first + timedelta(days=i)).isoformat() for i in range(days)]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stable_unit(text: str) -> float:
    """Deterministic value in [0, 1) from a string, so generated values never change between builds."""
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16) / 0x100000000


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def load_shops():
    fyp = json.loads(FYP_SHOPS.read_text(encoding="utf-8"))["shops"]
    new = json.loads(NEW_SHOPS.read_text(encoding="utf-8"))["shops"]
    located = {r["key"]: r for r in json.loads(GEOCODED.read_text(encoding="utf-8"))["shops"]}
    if RETRIES.exists():  # a reviewed retry replaces the first lookup
        for r in json.loads(RETRIES.read_text(encoding="utf-8"))["retries"]:
            located[r["key"]] = r
    shops = [{**s, "origin": "main-fyp"} for s in fyp]
    for s in new:
        loc = located[s["key"]]
        uncertainty = s.get("coordinate_uncertainty_m_override", loc["coordinate_uncertainty_m"])
        shops.append({**s, "origin": "new-v3", "lat": loc["lat"], "lon": loc["lon"],
                      "coordinate_basis": loc["coordinate_basis"], "coordinate_uncertainty_m": uncertainty,
                      "public_packages": []})
    counts = {c: sum(1 for s in shops if s["category"] == c) for c in ORDER}
    if counts != EXPECTED_COUNTS:
        raise SystemExit(f"Shop counts {counts} differ from the agreed split {EXPECTED_COUNTS}")
    return sorted(shops, key=lambda s: (ORDER.index(s["category"]), s["origin"] != "main-fyp"))


def choose_packages(shop, vendor_id):
    """Up to 3 public packages (distinct durations first), then generated tiers to make 3."""
    public = [p for p in shop["public_packages"] if p["duration_min"] <= MAX_PACKAGE_MIN]
    chosen, durations = [], set()
    for p in public:  # first pass: one package per duration
        if p["duration_min"] not in durations and len(chosen) < PACKAGES_PER_VENDOR:
            chosen.append(p)
            durations.add(p["duration_min"])
    for p in public:  # second pass: remaining public packages
        if p not in chosen and len(chosen) < PACKAGES_PER_VENDOR:
            chosen.append(p)
    packages = [{"name": p["name"], "tier": None, "duration_min": p["duration_min"], "price_rm": p["price_rm"],
                 "price_basis": p["price_basis"]} for p in chosen]
    factor = 0.90 + 0.25 * stable_unit(f"price:{shop['key']}")
    for tier, dur, base in TIERS[shop["category"]]:
        if len(packages) >= PACKAGES_PER_VENDOR:
            break
        packages.append({"name": f"{shop['category']} {tier}", "tier": tier, "duration_min": dur,
                         "price_rm": int(round(base * factor)), "price_basis": "generated"})
    staff = [f"{vendor_id}_staff_01", f"{vendor_id}_staff_02"]
    res = [f"{vendor_id}_res_01", f"{vendor_id}_res_02"]
    for i, p in enumerate(packages):
        p.update(package_id=f"{vendor_id}_pkg_{i + 1}", vendor_id=vendor_id, category=shop["category"],
                 staff_id=staff[0] if i in (0, 1) else staff[1], resource_id=res[0] if i in (1, 2) else res[1])
    return packages, staff + res


def opening_hours(shop):
    """(open_min, close_min, close_day_offset, basis) for the Wed-Fri benchmark dates."""
    if shop.get("hours"):
        h = shop["hours"]
        offset = int(h.get("close_day_offset", 0))
        return minutes(h["open"]), minutes(h["close"]) + 1440 * offset, offset, "public"
    if shop["key"] in LATE_KEYS:
        return GENERATED_HOURS["sports"][0], LATE_CLOSE_MIN, 1, "generated"
    open_m, close_m = GENERATED_HOURS[GROUP[shop["category"]]]
    return open_m, close_m, 0, "generated"


def day_starts(open_m, close_m, shortest, stagger, late):
    """10 generated starts spread over the opening window on a 30-minute grid (+ late starts)."""
    last = (min(close_m, 1320) if late else close_m) - shortest
    span = max(0, last - open_m - stagger)
    starts = []
    for k in range(STARTS_PER_DAY):
        t = open_m + stagger + int(round(k * span / (STARTS_PER_DAY - 1) / 30.0)) * 30
        if t not in starts and t <= last:
            starts.append(t)
    if late:
        starts += [t for t in LATE_STARTS if t not in starts]
    return starts


def build_world(dates=None):
    dates = list(dates or DATES)
    extended = dates != DATES
    vendors, packages, slots = [], [], []
    for n, shop in enumerate(load_shops(), 1):
        vendor_id = f"v_{n:02d}"
        open_m, close_m, close_off, hours_basis = opening_hours(shop)
        pkgs, units = choose_packages(shop, vendor_id)
        review = round(3.6 + 1.3 * stable_unit(f"review:{shop['key']}"), 2)
        dist = round(haversine_km(shop["lat"], shop["lon"], *KL_CENTER), 3)
        vendors.append({
            "vendor_id": vendor_id, "key": shop["key"], "name": shop["name"],
            "category": shop["category"], "category_code": shop["category_code"], "in_scope": True,
            "area": shop["town"], "city": shop["city"], "address": shop["address"],
            "lat": shop["lat"], "lon": shop["lon"], "coordinate_basis": shop["coordinate_basis"],
            "coordinate_uncertainty_m": shop["coordinate_uncertainty_m"],
            "dist_from_kl_km": dist, "mean_review": review, "review_basis": "generated",
            "open_min": open_m, "close_min": close_m, "close_day_offset": close_off, "hours_basis": hours_basis,
            "allocation_units": units, "origin": shop["origin"],
            "source_urls": [src["url"] for src in shop.get("sources", []) if src.get("url")],
            "source_types": sorted({src.get("source_type", "unknown") for src in shop.get("sources", [])}),
            **({"weekday_hours": {date(2025, 7, 14 + wd).strftime("%a"): {"open_min": o, "close_min": c}
                                  for wd, (o, c) in WEEKDAY_HOURS[shop["key"]].items()}}
               if extended and shop["key"] in WEEKDAY_HOURS else {}),
            **({"notes": shop["notes"]} if shop.get("notes") else {}),
            **({"fyp_original_name": shop["fyp_original_name"]} if shop.get("fyp_original_name") else {}),
        })
        packages.extend(pkgs)

        stagger = 0 if n % 2 else 30
        late = close_off == 1 and close_m > 1440
        shortest = min(p["duration_min"] for p in pkgs)
        for d in dates:
            d_open, d_close = WEEKDAY_HOURS.get(shop["key"], {}).get(date.fromisoformat(d).weekday(), (open_m, close_m))
            for s_i, start_m in enumerate(day_starts(d_open, d_close, shortest, stagger, late)):
                fitting = [p for p in pkgs if start_m + p["duration_min"] <= d_close]
                if not fitting:
                    continue
                rotation = pkgs[(s_i + n) % len(pkgs)]
                pkg = rotation if rotation in fitting else max(fitting, key=lambda p: p["duration_min"])
                slots.append({
                    "slot_id": f"{vendor_id}_{d.replace('-', '')}_{start_m:04d}",
                    "date": d, "vendor_id": vendor_id, "package_id": pkg["package_id"], "category": shop["category"],
                    "start_min": start_m, "end_min": start_m + pkg["duration_min"], "price_rm": pkg["price_rm"],
                    "staff_id": pkg["staff_id"], "resource_id": pkg["resource_id"],
                    "lat": shop["lat"], "lon": shop["lon"], "dist_from_kl_km": dist, "mean_review": review,
                })

    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "clock_iso": "2025-07-15T09:00:00+08:00",
        "kl_center": {"lat": KL_CENTER[0], "lon": KL_CENTER[1]},
        "built_from_sha256": {p.name: sha(p) for p in (FYP_SHOPS, NEW_SHOPS, GEOCODED, RETRIES) if p.exists()},
        "field_basis": {
            "public": ["name", "address", "area", "source_urls", "hours where hours_basis is 'public'",
                       "package prices where price_basis is not 'generated'"],
            "located": "lat/lon per coordinate_basis and coordinate_uncertainty_m",
            "generated": ["hours where hours_basis is 'generated'", "packages with price_basis 'generated'",
                          "mean_review", "slot times", "staff and resource IDs"],
            "historical_validity": "Public facts were read in Oct-Nov 2026 and are not verified for 15 July 2025.",
        },
        "vendors": vendors,
        "packages": packages,
        "slots": slots,
    }


def summarise(world):
    print(f"{world['snapshot_version']}: {len(world['vendors'])} vendors, {len(world['packages'])} packages, "
          f"{len(world['slots'])} slots")
    for v in world["vendors"]:
        pk = [p for p in world["packages"] if p["vendor_id"] == v["vendor_id"]]
        pk_text = ", ".join(f"{p['duration_min']}m RM{p['price_rm']:g}{'' if p['price_basis'] == 'generated' else '*'}"
                            for p in pk)
        n_slots = sum(1 for s in world["slots"] if s["vendor_id"] == v["vendor_id"]) // len({s["date"] for s in world["slots"]})
        hours = (f"{v['open_min'] // 60:02d}:{v['open_min'] % 60:02d}-"
                 f"{v['close_min'] // 60 % 24:02d}:{v['close_min'] % 60:02d}")
        print(f"{v['vendor_id']} {v['category']:<9} {v['name'][:44]:<44} {v['area'][:18]:<18} "
              f"{v['lat']:.5f},{v['lon']:.5f} ±{v['coordinate_uncertainty_m']}m KL {v['dist_from_kl_km']:.1f}km | "
              f"{hours} {v['hours_basis'][:3]} | {n_slots}/day | {pk_text} | review {v['mean_review']}")
    print("* = public price")


def archive_current():
    """Copy the current snapshot and matrix to data/snapshot/history/<version>-<sha12>/ and verify the copies.

    The matrix is then removed from its working path (its verified copy is kept) so that
    builder.tomtom_matrix starts a fresh matrix for the new snapshot.
    """
    old = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    folder = HISTORY / f"{old['snapshot_version']}-{sha(SNAPSHOT)[:12]}"
    folder.mkdir(parents=True, exist_ok=False)
    sums = []
    for src in (SNAPSHOT, TRAVEL_MATRIX):
        if src.exists():
            with (folder / src.name).open("xb") as fh:
                fh.write(src.read_bytes())
            if sha(folder / src.name) != sha(src):
                raise SystemExit(f"Archived copy of {src.name} does not match; nothing replaced.")
            sums.append(f"{sha(src)}  {src.name}\n")
    (folder / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
    if TRAVEL_MATRIX.exists():
        TRAVEL_MATRIX.unlink()
    return folder


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--out", help="write the snapshot to this path (never overwrites)")
    group.add_argument("--install", action="store_true",
                       help="archive the current snapshot and matrix, then write the new snapshot to SNAPSHOT")
    parser.add_argument("--days", type=int, default=len(DATES),
                        help=f"number of dates from {DATES[0]} (default {len(DATES)}: Wed-Fri); not with --install")
    args = parser.parse_args(argv)
    if args.install and args.days != len(DATES):
        parser.error("--install writes the standard Wed-Fri snapshot; use --out with --days")
    world = build_world(window_dates(args.days))
    summarise(world)
    text = json.dumps(world, indent=2, ensure_ascii=False)
    if args.out:
        with Path(args.out).open("x", encoding="utf-8") as fh:
            fh.write(text)
        print(f"Wrote {args.out}")
    elif args.install:
        current = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        if current.get("snapshot_version") == SNAPSHOT_VERSION:
            raise SystemExit(f"{SNAPSHOT.name} is already {SNAPSHOT_VERSION}; nothing to install.")
        folder = archive_current()
        SNAPSHOT.write_text(text, encoding="utf-8")
        print(f"Archived the previous snapshot and matrix to {folder.relative_to(ROOT)}; "
              f"wrote {SNAPSHOT.relative_to(ROOT)}")
    else:
        print("Dry run: nothing written. Use --out PATH to review, or --install to replace the snapshot.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
