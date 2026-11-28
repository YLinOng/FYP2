"""Build a stored vendor-to-vendor car travel-time matrix with TomTom Routing v1.

Mirrors the FYP product's maintenance-only policy: traffic=false and the strict
`noTrafficTravelTimeInSeconds` field (never `travelTimeInSeconds`, which may
include historic delays). The snapshot is read only and never modified.

    python -m builder.tomtom_matrix              # dry run: count pairs, no API calls
    python -m builder.tomtom_matrix --fetch      # call TomTom (needs TOMTOM_API_KEY)

Results are written after every pair, so an interrupted run resumes where it
stopped. The key is read from the environment or .env and is never printed.
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from common.paths import ENV_FILE, ROOT, SNAPSHOT
from common.paths import TRAVEL_MATRIX as OUTPUT

ENDPOINT = "https://api.tomtom.com/routing/1/calculateRoute"
PROFILE_VERSION = "tomtom-v1-car-no-traffic-v1"
ATTEMPTS = 3          # first try + two retries, 429 only
MIN_INTERVAL = 0.25   # seconds between requests (conservative pacing)
TIMEOUT = 20


class RoutingUnavailable(Exception):
    """Safe error: carries a reason code only, never a provider body or key."""

    def __init__(self, reason_code):
        super().__init__(reason_code)
        self.reason_code = reason_code


def load_key():
    key = os.environ.get("TOMTOM_API_KEY", "").strip()
    env = ENV_FILE
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "TOMTOM_API_KEY":
                key = value.strip().strip('"').strip("'")
    return key


def parse_estimate(data):
    """Return (meters, seconds) or raise RoutingUnavailable."""
    if not isinstance(data, dict) or data.get("error") or data.get("detailedError"):
        raise RoutingUnavailable("provider_error")
    routes = data.get("routes")
    if not isinstance(routes, list) or len(routes) != 1 or not isinstance(routes[0], dict):
        raise RoutingUnavailable("invalid_response")
    summary = routes[0].get("summary")
    if not isinstance(summary, dict):
        raise RoutingUnavailable("invalid_response")
    meters, seconds = summary.get("lengthInMeters"), summary.get("noTrafficTravelTimeInSeconds")
    if type(meters) not in (int, float) or type(seconds) not in (int, float):
        raise RoutingUnavailable("invalid_response")
    if not (math.isfinite(meters) and math.isfinite(seconds)) or meters < 0 or seconds < 0 or (meters > 0 and seconds == 0):
        raise RoutingUnavailable("invalid_response")
    return meters, seconds


def request_route(origin, destination, key, opener=urllib.request.urlopen, sleep=time.sleep):
    locations = ":".join(f"{lat},{lon}" for lat, lon in (origin, destination))
    query = ("travelMode=car&routeType=fastest&traffic=false&computeTravelTimeFor=all"
             f"&routeRepresentation=summaryOnly&key={key}")
    url = f"{ENDPOINT}/{locations}/json?{query}"
    for attempt in range(ATTEMPTS):
        try:
            with opener(url, timeout=TIMEOUT) as response:
                return parse_estimate(json.load(response))
        except urllib.error.HTTPError as error:
            if error.code == 429 and attempt < ATTEMPTS - 1:
                try:
                    delay = float(error.headers.get("Retry-After", ""))
                except (TypeError, ValueError):
                    delay = 0
                sleep(max(2.0 ** attempt, delay))
                continue
            raise RoutingUnavailable(f"provider_http_{error.code}") from None
        except (urllib.error.URLError, TimeoutError):
            raise RoutingUnavailable("provider_network") from None
        except ValueError:
            raise RoutingUnavailable("invalid_response") from None


def directed_pairs(vendors):
    return [(a, b) for a in vendors for b in vendors if a["vendor_id"] != b["vendor_id"]]


def load_output(path=OUTPUT):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"profile": PROFILE_VERSION, "snapshot_version": None, "pairs": {}}


def save_output(data, path=OUTPUT):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def build(vendors, snapshot_version, key, path=OUTPUT, fetch=request_route, sleep=time.sleep, log=print):
    data = load_output(path)
    if data["snapshot_version"] not in (None, snapshot_version):
        raise SystemExit("Existing matrix was built from a different snapshot; move it aside first.")
    data["snapshot_version"] = snapshot_version
    todo = [(a, b) for a, b in directed_pairs(vendors) if f"{a['vendor_id']}>{b['vendor_id']}" not in data["pairs"]]
    log(f"{len(todo)} pairs to fetch, {len(data['pairs'])} already stored")
    for done, (a, b) in enumerate(todo, 1):
        try:
            meters, seconds = fetch((a["lat"], a["lon"]), (b["lat"], b["lon"]), key)
        except RoutingUnavailable as error:
            save_output(data, path)
            raise SystemExit(f"Stopped after {done - 1} pairs: {error.reason_code}. Re-run to resume.")
        data["pairs"][f"{a['vendor_id']}>{b['vendor_id']}"] = {
            "meters": meters, "seconds": seconds, "minutes": math.ceil(seconds / 60),
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        save_output(data, path)
        if done % 50 == 0:
            log(f"{done}/{len(todo)}")
        sleep(MIN_INTERVAL)
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fetch", action="store_true", help="call TomTom; without it only counts pairs")
    args = parser.parse_args(argv)
    world = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    vendors = world["vendors"]
    pairs = len(directed_pairs(vendors))
    if not args.fetch:
        stored = len(load_output()["pairs"])
        print(f"Dry run: {len(vendors)} vendors, {pairs} directed pairs, {stored} stored. Use --fetch to call TomTom.")
        return 0
    key = load_key()
    if not key:
        print("TOMTOM_API_KEY is not set (environment or .env).", file=sys.stderr)
        return 1
    build(vendors, world["snapshot_version"], key)
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
