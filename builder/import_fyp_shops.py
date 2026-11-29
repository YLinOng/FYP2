"""Copy the main FYP's 24 C1-C6 public shop records into FYP2 (read only on the FYP side).

Run from the FYP2 repo root:
    python -m builder.import_fyp_shops --fyp "C:/path/to/FYP"            # dry run: print, write nothing
    python -m builder.import_fyp_shops --fyp "C:/path/to/FYP" --write    # write data/snapshot/sources/fyp_shops_c1_c6.json

Sources (FYP repo, never modified): data/seed/klang-valley-public-catalogue-v1.json (21 shops),
-v2.json (8 shops plus hour/price enrichments) and venue-name-corrections-v1.json (approved renames).
Only C1-C6 shops are kept (C7 karaoke, C10 pickleball and FYP's fictional Meranti Sports Hub are
left out). Each field records whether it is public or generated:
  - name, address, town, sources: public
  - coordinates: FYP's recorded point and basis (official pin, or approximate anchor + uncertainty)
  - hours: kept only when FYP marks them verified/published; otherwise null (FYP2 generates them)
  - packages: kept only when FYP's price basis is published (or derived from a published rate);
    synthetic quotes are dropped and FYP2 generates its own
The SHA-256 of every FYP file read is stored so the import can be traced.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from common.paths import SNAPSHOT_DIR

OUTPUT = SNAPSHOT_DIR / "sources" / "fyp_shops_c1_c6.json"
CATEGORIES = {"C1": "Hair", "C2": "Nail", "C3": "Facial", "C4": "Badminton", "C5": "Gym", "C6": "Swimming"}
PUBLIC_PRICE_BASES = {
    "published_reference", "published_starting_rate", "published_brand_reference", "published_hourly_rate",
    "derived_from_published_hourly_rate", "published_guest_hourly_rate",
    "derived_from_published_guest_hourly_rate", "published_branch_menu", "published_operator_menu",
}
# FYP2 cases fall on Wed 16, Thu 17 and Fri 18 July 2025, so the Wednesday-to-Friday hours apply
WEEKDAY_TOKENS = ("Wed", "Monday–Friday", "Monday–Sunday", "Monday–Sunday and public holidays")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hhmm(text: str) -> str:
    return text[:5]


def weekday_hours(rows, status):
    """The row covering Wednesday-Friday from FYP's public hour records, or None."""
    for row in rows or ():
        days = row.get("days")
        covers = (isinstance(days, list) and all(d in days for d in ("Wed", "Thu", "Fri"))) or (
            isinstance(days, str) and days in WEEKDAY_TOKENS)
        if covers:
            return {"open": hhmm(row.get("opens") or row["open"]), "close": hhmm(row.get("closes") or row["close"]),
                    "close_day_offset": int(row.get("close_day_offset", 0)), "basis": "public", "fyp_status": status}
    return None


def import_shops(fyp: Path) -> dict:
    files = {name: fyp / "data" / "seed" / name for name in (
        "klang-valley-public-catalogue-v1.json", "klang-valley-public-catalogue-v2.json",
        "venue-name-corrections-v1.json")}
    v1, v2, renames = (json.loads(p.read_text(encoding="utf-8")) for p in files.values())
    enrich = {e["key"]: e["public_facts"] for e in v2["existing_enrichments"]}
    rename_by_name = {r["old_name"]: r["new_name"] for r in renames["renames"]}

    shops = []
    for p in v1["providers"]:
        if p["category"] not in CATEGORIES:
            continue
        extra = enrich.get(p["key"], {})
        facts = extra.get("public_facts", {})
        status = facts.get("hours_status")
        hours = weekday_hours(facts.get("operating_hours"), status) if status and status.startswith("verified") else None
        offers = [{"name": o["name"], "duration_min": o["duration_minutes"], "price_rm": float(o["price_myr"]),
                   "price_basis": o["price_basis"], "source": "fyp-v1"} for o in p["prototype_offers"]]
        offers += [{"name": o["name"], "duration_min": o["duration_minutes"], "price_rm": float(o["price_myr"]),
                    "price_basis": o["price_basis"], "source": "fyp-v2-enrichment"}
                   for o in (extra.get("prototype_suggestions") or {}).get("additional_or_representative_offers", [])]
        shops.append(_shop(p["key"], p["category"], p["business_name"], p["address"], p["city"], p["town"],
                           p["latitude"], p["longitude"], p["coordinate_basis"], p["coordinate_uncertainty_m"],
                           hours, offers, p["sources"], "klang-valley-public-catalogue-v1", rename_by_name))

    for v in v2["new_venues"]:
        codes = [c for c in sorted({o["category"] for o in v["offers"]}) if c in CATEGORIES]
        if not codes:
            continue
        code = codes[0]
        pf = v.get("public_facts") or {}
        if "public_hours" in pf:  # sports venues: hours per category
            hours = weekday_hours(pf["public_hours"].get(code), "published_public_hours")
            sources = pf.get("sources", [])
        else:  # beauty venues: nested public_facts
            inner = pf.get("public_facts") or {}
            status = inner.get("hours_status")
            hours = weekday_hours(inner.get("operating_hours"), status) if status and status.startswith("verified") else None
            sources = pf.get("sources", [])
        offers = []
        for o in v["offers"]:
            if o["category"] != code:
                continue
            m = re.search(r"Price basis: ([a-z_]+)", o.get("description", ""))
            offers.append({"name": o["name"], "duration_min": o["duration_minutes"], "price_rm": float(o["price"]),
                           "price_basis": m.group(1) if m else "synthetic_fixed_quote", "source": "fyp-v2"})
        shops.append(_shop(v["key"], code, v["business_name"], v["address"], v["city"], v["town"],
                           v["latitude"], v["longitude"], v["coordinate_basis"], v["coordinate_uncertainty_m"],
                           hours, offers, sources, "klang-valley-public-catalogue-v2", rename_by_name))

    return {
        "version": "fyp-shops-c1-c6-v1",
        "purpose": "FYP2 world snapshot v3: the main FYP's C1-C6 public shop records",
        "fyp_files_sha256": {name: sha(p) for name, p in files.items()},
        "historical_validity": v1.get("historical_validity"),
        "coordinate_policy": v1.get("coordinate_policy"),
        "shops": shops,
    }


def _shop(key, code, name, address, city, town, lat, lon, basis, uncertainty, hours, offers, sources,
          record, renames):
    public = [o for o in offers if o["price_basis"] in PUBLIC_PRICE_BASES]
    shop = {
        "key": key, "category": CATEGORIES[code], "category_code": code,
        "name": renames.get(name, name), "address": address, "city": city, "town": town,
        "lat": lat, "lon": lon, "coordinate_basis": basis, "coordinate_uncertainty_m": uncertainty,
        "hours": hours, "public_packages": public,
        "dropped_generated_quotes": len(offers) - len(public),
        "sources": sources, "fyp_record": record,
    }
    if name in renames:
        shop["fyp_original_name"] = name
    return shop


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fyp", required=True, type=Path, help="path to the main FYP repository")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    data = import_shops(args.fyp)
    for s in data["shops"]:
        hours = f"{s['hours']['open']}-{s['hours']['close']}" if s["hours"] else "generated"
        print(f"{s['category_code']} {s['name']} | {s['town']} | {s['coordinate_basis']} | hours {hours} | "
              f"{len(s['public_packages'])} public packages, {s['dropped_generated_quotes']} quotes dropped")
    print(f"{len(data['shops'])} shops")
    if not args.write:
        print("Dry run: nothing written. Re-run with --write.")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("x", encoding="utf-8") as fh:  # never overwrite an earlier import
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
