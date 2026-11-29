"""Look up coordinates for the new FYP2 shops with TomTom Search (user decision 29 Nov 2026).

Run from the repo root:
    python -m builder.geocode_new_shops            # dry run: list the queries, no API calls
    python -m builder.geocode_new_shops --fetch    # call TomTom (needs TOMTOM_API_KEY)

Reads data/snapshot/sources/new_shops_v3.json (never modified). A shop whose source page publishes
GPS coordinates keeps them and is not looked up. Every other shop's `geocode_query` goes to the
TomTom Fuzzy Search endpoint (countrySet=MY, limit=1). The result type, score, matched address and
POI name are stored so each point can be reviewed. A result outside the Klang Valley box stops the
run. Output: data/snapshot/sources/new_shops_v3_geocoded.json (never overwritten).
The key is read from the environment or .env (builder.tomtom_matrix.load_key) and never printed.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from builder.tomtom_matrix import load_key
from common.paths import SNAPSHOT_DIR

SOURCE = SNAPSHOT_DIR / "sources" / "new_shops_v3.json"
OUTPUT = SNAPSHOT_DIR / "sources" / "new_shops_v3_geocoded.json"
RETRIES = SNAPSHOT_DIR / "sources" / "new_shops_v3_geocode_retries.json"
ENDPOINT = "https://api.tomtom.com/search/2/search"
KLANG_VALLEY = {"lat": (2.80, 3.40), "lon": (101.30, 101.95)}
# Nominal uncertainty by TomTom result type (assumptions, not measured error)
UNCERTAINTY_M = {"POI": 150, "Point Address": 150, "Address Range": 300, "Street": 500, "Cross Street": 500}


class GeocodeError(Exception):
    """Safe error: carries a reason code only, never a URL or key."""


def search(query, key, opener=urllib.request.urlopen):
    params = urllib.parse.urlencode({"key": key, "countrySet": "MY", "limit": 1, "language": "en-GB"})
    url = f"{ENDPOINT}/{urllib.parse.quote(query, safe='')}.json?{params}"
    try:
        with opener(url, timeout=20) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        raise GeocodeError(f"provider_http_{error.code}") from None
    except (urllib.error.URLError, TimeoutError):
        raise GeocodeError("provider_network") from None
    except ValueError:
        raise GeocodeError("invalid_response") from None
    results = data.get("results") if isinstance(data, dict) else None
    if not results:
        raise GeocodeError("no_result")
    top = results[0]
    pos = top.get("position") or {}
    lat, lon = pos.get("lat"), pos.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        raise GeocodeError("invalid_response")
    return {
        "lat": round(float(lat), 6), "lon": round(float(lon), 6),
        "result_type": top.get("type"), "score": top.get("score"),
        "match_confidence": (top.get("matchConfidence") or {}).get("score"),
        "matched_address": (top.get("address") or {}).get("freeformAddress"),
        "poi_name": (top.get("poi") or {}).get("name"),
    }


def in_klang_valley(lat, lon):
    return KLANG_VALLEY["lat"][0] <= lat <= KLANG_VALLEY["lat"][1] and KLANG_VALLEY["lon"][0] <= lon <= KLANG_VALLEY["lon"][1]


def geocode(shops, key, fetch=search, sleep=time.sleep):
    out = []
    for shop in shops:
        pub = shop.get("published_coordinates")
        if pub:
            out.append({"key": shop["key"], "lat": pub["lat"], "lon": pub["lon"],
                        "coordinate_basis": "published_gps_on_source_page", "coordinate_uncertainty_m": 100,
                        "published_as": pub["published_as"]})
            continue
        try:
            hit = fetch(shop["geocode_query"], key)
        except GeocodeError as error:
            raise SystemExit(f"Stopped at {shop['key']}: {error}. Nothing written.")
        if not in_klang_valley(hit["lat"], hit["lon"]):
            raise SystemExit(f"Stopped at {shop['key']}: result {hit['lat']},{hit['lon']} is outside the Klang Valley. Nothing written.")
        out.append({"key": shop["key"], "lat": hit["lat"], "lon": hit["lon"],
                    "coordinate_basis": "tomtom_search_geocoded",
                    "coordinate_uncertainty_m": UNCERTAINTY_M.get(hit["result_type"], 1000),
                    "query": shop["geocode_query"], "tomtom": hit,
                    "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        sleep(0.25)
    return out


def retry(shops, key, fetch=search, sleep=time.sleep):
    """Re-look-up shops whose first result was reviewed as wrong (`geocode_query_retry` in the source).

    Results are appended to RETRIES; the first output is kept unchanged. A shop already in
    RETRIES with the same query is not looked up again.
    """
    data = json.loads(RETRIES.read_text(encoding="utf-8")) if RETRIES.exists() else {
        "version": "new-shops-v3-geocode-retries", "source": SOURCE.name,
        "provider": "TomTom Search API v2 (fuzzy search)", "retries": []}
    done = {(r["key"], r["query"]) for r in data["retries"]}
    todo = [s for s in shops if s.get("geocode_query_retry") and (s["key"], s["geocode_query_retry"]) not in done]
    for shop in todo:
        try:
            hit = fetch(shop["geocode_query_retry"], key)
        except GeocodeError as error:
            raise SystemExit(f"Stopped at {shop['key']}: {error}. Earlier retries kept.")
        if not in_klang_valley(hit["lat"], hit["lon"]):
            raise SystemExit(f"Stopped at {shop['key']}: result outside the Klang Valley. Earlier retries kept.")
        data["retries"].append({"key": shop["key"], "lat": hit["lat"], "lon": hit["lon"],
                                "coordinate_basis": "tomtom_search_geocoded",
                                "coordinate_uncertainty_m": UNCERTAINTY_M.get(hit["result_type"], 1000),
                                "query": shop["geocode_query_retry"], "reason": shop.get("geocode_review"),
                                "tomtom": hit, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        RETRIES.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        sleep(0.25)
    return data["retries"], len(todo)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fetch", action="store_true", help="call TomTom; without it only lists the queries")
    parser.add_argument("--retry", action="store_true",
                        help="call TomTom for shops with a reviewed `geocode_query_retry` (appends to the retries file)")
    args = parser.parse_args(argv)
    shops = json.loads(SOURCE.read_text(encoding="utf-8"))["shops"]
    if args.retry:
        key = load_key()
        if not key:
            print("TOMTOM_API_KEY is not set (environment or .env).", file=sys.stderr)
            return 1
        rows, n = retry(shops, key)
        for r in rows:
            t = r["tomtom"]
            print(f"{r['key']}: {r['lat']},{r['lon']} {t['result_type']} score={t['score']} | "
                  f"{t.get('poi_name') or ''} | {t.get('matched_address')}")
        print(f"{n} new lookups; {len(rows)} retries recorded in {RETRIES.name}")
        return 0
    lookups = [s for s in shops if not s.get("published_coordinates")]
    for s in shops:
        print(f"{s['key']}: " + ("published GPS" if s.get("published_coordinates") else f"query {s['geocode_query']!r}"))
    if not args.fetch:
        print(f"Dry run: {len(lookups)} TomTom lookups needed. Use --fetch.")
        return 0
    if OUTPUT.exists():
        raise SystemExit(f"{OUTPUT.name} already exists; it is never overwritten.")
    key = load_key()
    if not key:
        print("TOMTOM_API_KEY is not set (environment or .env).", file=sys.stderr)
        return 1
    rows = geocode(shops, key)
    with OUTPUT.open("x", encoding="utf-8") as fh:
        json.dump({"version": "new-shops-v3-geocoded", "source": SOURCE.name, "provider": "TomTom Search API v2 (fuzzy search)",
                   "shops": rows}, fh, ensure_ascii=False, indent=1)
    for r in rows:
        t = r.get("tomtom") or {}
        print(f"{r['key']}: {r['lat']},{r['lon']} {r['coordinate_basis']} {t.get('result_type', '')} "
              f"score={t.get('score', '')} | {t.get('poi_name') or ''} | {t.get('matched_address') or r.get('published_as')}")
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
