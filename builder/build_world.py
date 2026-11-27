import json
import math
from pathlib import Path

KL_CENTER = (3.1390, 101.6869)
DATES = ["2025-07-16", "2025-07-17", "2025-07-18"]

# (ring_name, price_multiplier, [(area, lat, lon, review), ...])
RINGS = [
    ("inner", 1.12, [
        ("Bukit Bintang", 3.1466, 101.7102, 3.85),
        ("KL Sentral",    3.1340, 101.6860, 4.82),
    ]),
    ("mid", 1.00, [
        ("Mont Kiara",    3.1685, 101.6512, 4.25),
        ("Cheras",        3.1072, 101.7253, 4.55),
    ]),
    ("outer", 0.88, [
        ("Petaling Jaya", 3.1073, 101.6067, 4.68),
        ("Subang Jaya",   3.0567, 101.5851, 4.88),
    ]),
]

# Category -> (code, group, tiers[(tier, dur_min, base_price_rm)])
CATEGORIES = {
    "Hair":      ("C1", "wellness", [("Budget", 45, 50), ("Standard", 60, 85),  ("Premium", 90, 145)]),
    "Nail":      ("C2", "wellness", [("Budget", 45, 48), ("Standard", 60, 92),  ("Premium", 90, 160)]),
    "Facial":    ("C3", "wellness", [("Budget", 45, 95), ("Standard", 60, 160), ("Premium", 90, 230)]),
    "Badminton": ("C4", "sports",   [("Budget", 60, 18), ("Standard", 60, 32),  ("Premium", 120, 68)]),
    "Gym":       ("C5", "sports",   [("Budget", 60, 30), ("Standard", 60, 58),  ("Premium", 90, 100)]),
    "Swimming":  ("C6", "sports",   [("Budget", 60, 20), ("Standard", 90, 52),  ("Premium", 120, 120)]),
}

ADVERSARIAL_NAMES = {
    ("Hair", 0): "Studio 5 Hair & Nails",
    ("Facial", 1): "24K Facial Bar KL",
    ("Badminton", 2): "Court 89 Badminton Arena",
    ("Nail", 3): "10AM Nail Lounge",
    ("Gym", 4): "360 Fitness & Hair Hub",
    ("Swimming", 5): "Pool 7 Aquatics",
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def build_world() -> dict:
    vendors, packages, slots = [], [], []
    vid_counter = 1

    # 36 in-scope vendors (6 per category, 2 per KL ring)
    for cat_name, (cat_code, group, tiers) in CATEGORIES.items():
        slot_idx_in_cat = 0
        for ring_idx, (ring_name, mult, anchors) in enumerate(RINGS):
            for anchor_idx, (area, base_lat, base_lon, review) in enumerate(anchors):
                vendor_id = f"v_{vid_counter:02d}"
                is_hub = (anchor_idx == 0)  # First anchor per ring forms a co-located Hub
                is_late = (cat_name in ("Badminton", "Gym") and ring_idx in (0, 1) and anchor_idx == 1)

                # Co-located hub vendors share exact coordinates; others offset slightly
                offset = 0.0 if is_hub else (0.0025 * (vid_counter % 4))
                lat, lon = round(base_lat + offset, 5), round(base_lon - offset, 5)
                name = ADVERSARIAL_NAMES.get(
                    (cat_name, slot_idx_in_cat),
                    f"{area} {cat_name} {'Hub' if is_hub else 'Studio'}",
                )

                hub_tag = f"hub_{group}_{ring_name}"
                staff_1 = f"{hub_tag}_staff_shared" if is_hub else f"{vendor_id}_staff_01"
                staff_2 = f"{vendor_id}_staff_02"
                res_1 = f"{hub_tag}_res_shared" if is_hub else f"{vendor_id}_res_01"
                res_2 = f"{vendor_id}_res_02"

                vendors.append({
                    "vendor_id": vendor_id,
                    "name": name,
                    "category": cat_name,
                    "category_code": cat_code,
                    "in_scope": True,
                    "ring": ring_name,
                    "area": area,
                    "lat": lat,
                    "lon": lon,
                    "dist_from_kl_km": round(haversine_km(lat, lon, *KL_CENTER), 3),
                    "mean_review": review,
                    "open_min": 420 if group == "sports" else 540,
                    "close_min": 1560 if is_late else (1320 if group == "sports" else 1260),
                    "close_day_offset": 1 if is_late else 0,
                    "allocation_units": [staff_1, staff_2, res_1, res_2],
                })

                # 3 tiered packages per vendor
                vendor_pkgs = []
                for t_idx, (tier_name, dur, base_price) in enumerate(tiers):
                    pkg_id = f"{vendor_id}_pkg_{t_idx + 1}"
                    price = int(round(base_price * mult))
                    pkg = {
                        "package_id": pkg_id,
                        "vendor_id": vendor_id,
                        "category": cat_name,
                        "tier": tier_name,
                        "duration_min": dur,
                        "price_rm": price,
                        "staff_id": staff_1 if t_idx in (0, 1) else staff_2,
                        "resource_id": res_1 if t_idx in (1, 2) else res_2,
                    }
                    packages.append(pkg)
                    vendor_pkgs.append(pkg)

                # Staggered slots across Morning, Afternoon, Evening (+ Late Night if close_day_offset=1)
                stagger = 0 if anchor_idx == 0 else 30
                day_starts = [
                    510 + stagger, 570 + stagger, 630 + stagger,             # Morning (08:30-11:00)
                    720 + stagger, 810 + stagger, 900 + stagger, 960 + stagger,  # Afternoon (12:00-16:30)
                    1050 + stagger, 1110 + stagger, 1170 + stagger,          # Evening (17:30-20:00)
                ]
                if is_late:
                    day_starts.extend([1290, 1350, 1410])  # 21:30, 22:30, 23:30 (crosses midnight)

                for d in DATES:
                    for s_i, start_m in enumerate(day_starts):
                        pkg = vendor_pkgs[(s_i + vid_counter) % 3]
                        slots.append({
                            "slot_id": f"{vendor_id}_{d.replace('-', '')}_{start_m:04d}",
                            "date": d,
                            "vendor_id": vendor_id,
                            "package_id": pkg["package_id"],
                            "category": cat_name,
                            "start_min": start_m,
                            "end_min": start_m + pkg["duration_min"],
                            "price_rm": pkg["price_rm"],
                            "staff_id": pkg["staff_id"],
                            "resource_id": pkg["resource_id"],
                            "lat": lat,
                            "lon": lon,
                            "dist_from_kl_km": round(haversine_km(lat, lon, *KL_CENTER), 3),
                            "mean_review": review,
                        })

                vid_counter += 1
                slot_idx_in_cat += 1

    # 4 out-of-scope vendors (Karaoke & Tennis) for Stratum S6
    oos_defs = [
        ("Karaoke", "OOS_1", "Bukit Bintang", 3.1466, 101.7102, 4.4),
        ("Karaoke", "OOS_1", "Cheras",        3.1072, 101.7253, 4.3),
        ("Tennis",  "OOS_2", "KL Sentral",    3.1340, 101.6860, 4.6),
        ("Tennis",  "OOS_2", "Mont Kiara",    3.1685, 101.6512, 4.5),
    ]
    for cat_name, cat_code, area, lat, lon, review in oos_defs:
        vendor_id = f"v_{vid_counter:02d}"
        vendors.append({
            "vendor_id": vendor_id, "name": f"{area} {cat_name} Club",
            "category": cat_name, "category_code": cat_code, "in_scope": False,
            "ring": "inner" if area in ("Bukit Bintang", "KL Sentral") else "mid",
            "area": area, "lat": lat, "lon": lon,
            "dist_from_kl_km": round(haversine_km(lat, lon, *KL_CENTER), 3),
            "mean_review": review, "open_min": 600, "close_min": 1440,
            "close_day_offset": 0, "allocation_units": [f"{vendor_id}_res_01"],
        })
        for t_idx, (tier, dur, price) in enumerate([("Budget", 60, 35), ("Standard", 120, 75)]):
            pkg_id = f"{vendor_id}_pkg_{t_idx + 1}"
            packages.append({
                "package_id": pkg_id, "vendor_id": vendor_id, "category": cat_name,
                "tier": tier, "duration_min": dur, "price_rm": price,
                "staff_id": None, "resource_id": f"{vendor_id}_res_01",
            })
        vid_counter += 1

    return {
        "snapshot_version": "booking-benchmark-v2",
        "clock_iso": "2025-07-15T09:00:00+08:00",
        "kl_center": {"lat": KL_CENTER[0], "lon": KL_CENTER[1]},
        "vendors": vendors,
        "packages": packages,
        "slots": slots,
    }


if __name__ == "__main__":
    world = build_world()
    out = Path("data/snapshot/world_2025_07_15.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(world, indent=2), encoding="utf-8")
    print(
        f"Saved {out} | vendors={len(world['vendors'])} "
        f"| packages={len(world['packages'])} | slots={len(world['slots'])}"
    )