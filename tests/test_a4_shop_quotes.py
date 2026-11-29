"""A4 fallback: a proposal is rejected only when its quote comes from a shop name in the request."""

import json

import pytest

from evaluation.adapter import GeminiMeaningFallback

SHOPS = ["Bukit Bintang Gym Hub", "KL Sentral Hair Studio", "Studio 5 Hair & Nails"]


def _validate(request_text, *proposals):
    parsed = {"proposals": [
        {"field": field, "value_json": json.dumps(value), "source_quote": quote}
        for field, value, quote in proposals
    ]}
    return GeminiMeaningFallback._validate_proposals(parsed, request_text, SHOPS)


def test_service_word_shared_with_shop_names_is_kept():
    # "gym" and "hair" occur in catalogue shop names, but the customer wrote no shop name
    kept, dropped = _validate("need gym and hair tmrw arvo", ("services", ["Gym", "Hair"], "gym and hair"))
    assert dropped == 0
    assert kept == [{"field": "services", "value": ["Gym", "Hair"], "source_quote": "gym and hair"}]


def test_quote_only_inside_written_shop_name_is_dropped():
    kept, dropped = _validate("book Bukit Bintang Gym Hub tomorrow", ("services", ["Gym"], "Gym"))
    assert (kept, dropped) == ([], 1)


def test_quote_partly_overlapping_written_shop_name_is_dropped():
    kept, dropped = _validate("book Bukit Bintang Gym Hub tomorrow", ("services", ["Gym"], "Gym Hub tomorrow"))
    assert (kept, dropped) == ([], 1)


def test_quote_also_written_outside_the_shop_name_is_kept():
    text = "Gym at Bukit Bintang Gym Hub tomorrow"
    kept, dropped = _validate(text, ("services", ["Gym"], "Gym"))
    assert dropped == 0
    assert [p["source_quote"] for p in kept] == ["Gym"]


def test_shop_name_matching_ignores_case_but_needs_whole_words():
    kept, dropped = _validate("bukit bintang gym hub please, 3pm", ("services", ["Gym"], "gym"))
    assert (kept, dropped) == ([], 1)
    # "Hair Studios" is not the shop "KL Sentral Hair Studio", so "Hair" stays grounded
    kept, dropped = _validate("any KL Sentral Hair Studios place", ("services", ["Hair"], "Hair"))
    assert dropped == 0 and len(kept) == 1


def test_only_shop_quoted_proposals_are_dropped():
    text = "Studio 5 Hair & Nails then nails tomorrow"
    kept, dropped = _validate(
        text,
        ("services", ["Hair"], "Hair"),       # only inside the shop name
        ("services", ["Nail"], "nails"),      # written by the customer outside it
    )
    assert dropped == 1
    assert [p["source_quote"] for p in kept] == ["nails"]


def test_unverified_quote_still_rejects_the_reply():
    with pytest.raises(ValueError):
        _validate("gym tomorrow", ("services", ["Gym"], "GYM"))
