"""Gold reference uses the 4 active codes and never reads existing bookings."""

from builder.verify_cpsat import classify_plan, cpsat_feasible_set, evaluate_pools


def _slot(slot_id, vendor, start, end, staff="st", resource="res"):
    return {"slot_id": slot_id, "vendor_id": vendor, "start_min": start, "end_min": end, "price_rm": 50,
            "dist_from_kl_km": 1.0, "mean_review": 4.0, "staff_id": staff, "resource_id": resource}


INTENT = {"services": ["Hair", "Nail"], "order_edges": [], "budget_rm": None, "distance_km": None}


def test_overlapping_services_in_one_plan_are_customer_overlap():
    hair, nail = _slot("h", "v_01", 600, 660), _slot("n", "v_01", 630, 690)  # 10:00-11:00 and 10:30-11:30
    assert "customer-overlap" in classify_plan((hair, nail), INTENT, [], "c")


def test_shared_staff_and_resource_are_not_codes():
    hair, nail = _slot("h", "v_01", 600, 660), _slot("n", "v_01", 630, 690)
    assert classify_plan((hair, nail), INTENT, [], "c") <= {"customer-overlap", "travel-buffer"}


def test_existing_bookings_are_ignored():
    hair, nail = _slot("h", "v_01", 600, 660), _slot("n", "v_01", 660, 720)
    booking = {"booking_id": "b", "status": "confirmed", "customer_id": "c", "staff_id": "st",
               "resource_id": "res", "start_min": 600, "end_min": 720}
    assert classify_plan((hair, nail), INTENT, [booking], "c") == set()
    pools = [[hair], [nail]]
    assert cpsat_feasible_set(pools, INTENT, [booking], "c") == evaluate_pools(pools, INTENT, [booking], "c")["feasible_set"] == {("h", "n")}
