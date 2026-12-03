"""EasyBook demo API: accounts, and the rule that one customer's bookings never clash."""

import unittest
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # starlette's TestClient warns about httpx
    from fastapi.testclient import TestClient

from server.app import create_app
from server.world import load_world

WORLD = load_world()


def _abs(slot):
    return WORLD.abs_minutes(slot)


def _pair(kind):
    """Two slots at different shops on 16 July that overlap ("overlap") or sit closer than the drive ("travel")."""
    day = [s for s in WORLD.slots.values() if s["date"] == "2025-07-16"]
    for a in day:
        for b in day:
            if a["vendor_id"] == b["vendor_id"]:
                continue
            a_start, a_end = _abs(a)
            b_start, b_end = _abs(b)
            travel, _ = WORLD.travel(a["vendor_id"], b["vendor_id"])
            if kind == "overlap" and a_start < b_start < a_end:
                return a, b
            if kind == "travel" and 0 <= b_start - a_end < travel:
                return a, b
            if kind == "apart" and b_start - a_end >= travel + 60:
                return a, b
    raise AssertionError(f"no {kind} pair in the world")


class BookingApiTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(":memory:", WORLD))

    def account(self, email="ann@example.com"):
        r = self.client.post("/accounts/register", json={"email": email, "password": "password1", "full_name": "Ann"})
        self.assertEqual(r.status_code, 201, r.text)
        token = self.client.post("/accounts/login", data={"username": email, "password": "password1"}).json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def book(self, headers, *slots):
        return self.client.post("/bookings", json={"slot_ids": [s["slot_id"] for s in slots]}, headers=headers)

    def test_register_login_and_auth_required(self):
        self.account()
        dup = self.client.post("/accounts/register", json={"email": "ANN@example.com", "password": "password1", "full_name": "A"})
        self.assertEqual(dup.status_code, 409)
        wrong = self.client.post("/accounts/login", data={"username": "ann@example.com", "password": "nope-nope"})
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(self.client.get("/bookings").status_code, 401)
        self.assertEqual(self.client.post("/iars/requests", json={"text": "gym on 17 July"}).status_code, 401)

    def test_overlapping_booking_is_rejected(self):
        h = self.account()
        a, b = _pair("overlap")
        self.assertEqual(self.book(h, a).status_code, 201)
        r = self.book(h, b)
        self.assertEqual(r.status_code, 409)
        self.assertIn("overlaps your", " ".join(r.json()["problems"]))
        self.assertEqual(len(self.client.get("/bookings", headers=h).json()), 1)

    def test_too_little_travel_time_is_rejected(self):
        h = self.account()
        a, b = _pair("travel")
        self.assertEqual(self.book(h, a).status_code, 201)
        r = self.book(h, b)
        self.assertEqual(r.status_code, 409)
        self.assertIn("the drive takes", " ".join(r.json()["problems"]))

    def test_a_plan_that_clashes_with_itself_is_rejected(self):
        h = self.account()
        a, b = _pair("overlap")
        r = self.book(h, a, b)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.client.get("/bookings", headers=h).json(), [])

    def test_short_travel_is_allowed_once_the_customer_accepts_it(self):
        h = self.account()
        a, b = _pair("travel")
        r = self.client.post("/bookings", json={"slot_ids": [a["slot_id"], b["slot_id"]], "allow_short_travel": True}, headers=h)
        self.assertEqual(r.status_code, 201, r.text)

    def test_short_travel_against_an_existing_booking_is_allowed_once_accepted(self):
        h = self.account()
        a, b = _pair("travel")
        self.assertEqual(self.book(h, a).status_code, 201)
        r = self.client.post("/bookings", json={"slot_ids": [b["slot_id"]], "allow_short_travel": True}, headers=h)
        self.assertEqual(r.status_code, 201, r.text)

    def test_overlap_is_rejected_even_when_short_travel_is_accepted(self):
        h = self.account()
        a, b = _pair("overlap")
        r = self.client.post("/bookings", json={"slot_ids": [a["slot_id"], b["slot_id"]], "allow_short_travel": True}, headers=h)
        self.assertEqual(r.status_code, 409)

    def test_bookings_far_enough_apart_are_allowed(self):
        h = self.account()
        a, b = _pair("apart")
        self.assertEqual(self.book(h, a).status_code, 201)
        self.assertEqual(self.book(h, b).status_code, 201)

    def test_other_customers_only_block_the_same_staff_or_resource(self):
        ann, bob = self.account(), self.account("bob@example.com")
        a, b = _pair("overlap")
        self.assertEqual(self.book(ann, a).status_code, 201)
        self.assertEqual(self.book(bob, a).status_code, 409)       # Ann holds that staff member
        self.assertEqual(self.book(bob, b).status_code, 201)       # a different shop at the same time is fine

    def test_cancelling_frees_the_time(self):
        h = self.account()
        a, b = _pair("overlap")
        booking = self.book(h, a).json()["bookings"][0]
        self.assertEqual(self.client.post(f"/bookings/{booking['id']}/cancel", headers=h).json()["status"], "cancelled")
        self.assertEqual(self.book(h, b).status_code, 201)

    def test_plan_search_leaves_out_clashing_times(self):
        h = self.account()
        first = self.client.post("/iars/requests", json={"text": "manicure on 16 July between 2pm and 6pm"}, headers=h).json()
        self.assertEqual(first["status"], "ready")
        chosen = first["plans"][0]["slots"][0]
        self.assertEqual(self.client.post("/bookings", json={"slot_ids": [chosen["slot_id"]]}, headers=h).status_code, 201)

        again = self.client.post("/iars/requests", json={"text": "badminton on 16 July between 2pm and 6pm"}, headers=h).json()
        held = WORLD.slots[chosen["slot_id"]]
        h_start, h_end = _abs(held)
        for plan in again["plans"]:
            for slot in plan["slots"]:
                s_start, s_end = _abs(WORLD.slots[slot["slot_id"]])
                self.assertFalse(s_start < h_end and h_start < s_end, "a plan overlaps the held booking")
                gap = s_start - h_end if s_start >= h_end else h_start - s_end
                self.assertGreaterEqual(gap, WORLD.travel(held["vendor_id"], slot["vendor_id"])[0])
        self.assertGreater(again["summary"]["pools"]["Badminton"]["clash"], 0)

    def test_follow_up_fills_the_missing_field(self):
        h = self.account()
        first = self.client.post("/iars/requests", json={"text": "gym on friday morning"}, headers=h).json()
        self.assertEqual(first["status"], "clarification")
        reply = self.client.post("/iars/requests", json={"text": "between 9am and 12pm", "previous_intent": first["intent"]},
                                 headers=h).json()
        self.assertEqual(reply["status"], "ready")
        self.assertEqual(reply["intent"]["time"], {"start": "09:00", "end": "12:00"})

    def test_form_search_checks_the_intent(self):
        h = self.account()
        bad = self.client.post("/iars/search", json={"intent": {"services": ["Hair", "Nail", "Gym", "Facial"], "date": "2025-07-17"}},
                               headers=h).json()
        self.assertEqual(bad["status"], "clarification")
        self.assertTrue(bad["status_reason"].startswith("too_many_services"))
        past = self.client.post("/iars/search", json={"intent": {"services": ["Hair"], "date": "2025-07-10"}}, headers=h).json()
        self.assertEqual(past["status_reason"], "past_date")
        ok = self.client.post("/iars/search", json={"intent": {"services": ["Hair"], "date": "2025-07-17", "budget": 80}},
                              headers=h).json()
        self.assertEqual(ok["status"], "ready")
        self.assertTrue(all(p["total_price"] <= 80 for p in ok["plans"]))


if __name__ == "__main__":
    unittest.main()
