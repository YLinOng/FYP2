import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from dotenv import load_dotenv

from common.paths import OPTION_A

load_dotenv()

SYSTEM_PROMPT = """You are a synthetic user-query generator creating realistic customer messages for a Kuala Lumpur multi-service booking assistant.

Convert the provided JSON booking specification into ONE natural message a customer would type into a chat box.

STRICT FIDELITY RULES:
1. Express EVERY non-null constraint accurately (services, date, time window, service order, RM budget, km distance from central KL, and any-vendor preference).
2. NEVER invent constraints that are null or absent. Do not add a clock time, date, RM budget, km distance, shop name, or order unless explicitly provided.
3. Reference clock is Tuesday, 15 July 2025 (Malaysia time). Any relative date ("tomorrow", "this Thursday") must resolve unambiguously to `date`.
4. Follow `style_profile` and `stratum_directive` strictly.
5. Do NOT output bullet lists, JSON keys, or robotic template wording.
6. DAYPART PRECISION: Only use named dayparts ("morning", "afternoon", "evening", "night") if `time_window` matches Malaysia dayparts exactly: morning = 06:00-12:00, afternoon = 12:00-17:00, evening = 17:00-20:00, night = 20:00-24:00. For any other window (e.g., 13:30-17:00 or 13:00-19:00), always state the exact start and end clock times.
7. ORDER FIDELITY: If `canonical_intent.order` is empty, the customer has NO sequencing preference. Do not imply any sequence: no "then", "followed by", "first", "after that", "before", "finally", or listing that implies a sequence. Join the services with "and", "plus", or "also". Only express an order when `order` lists explicit pairs (or when `injected_edge_condition` demands a contradictory or unclear order).

Return ONLY valid JSON:
{
  "raw_request_text": "string",
  "expressed_constraints": ["list of constraints verbalized"],
  "unexpressed_or_ambiguous_elements": ["intentional ambiguities per directive, if any"]
}"""

STRATUM_DIRECTIVES = {
    "S1": "State all constraints clearly using standard service names and explicit dates/times. No filler or ambiguity.",
    "S2": "Paraphrase service names naturally, express order informally without arrows, and include one brief harmless conversational remark that never contradicts explicit constraints.",
    "S3": "Keep every numeric constraint (RM budget, km limit, clock window, sequence) exact and unambiguous while varying phrasing naturally.",
    "S4": "Express all constraints naturally as a normal booking request; do not hint that the request is tight or impossible.",
    "S5": "Follow `injected_edge_condition` strictly so the request remains genuinely ambiguous, incomplete, or conflicting; do NOT resolve the ambiguity.",
    "S6": "Realize the request naturally while preserving the exact boundary trigger in `injected_edge_condition`.",
}


def mins_to_hhmm(m: int) -> str:
    day_suffix = " (+1 day)" if m >= 1440 else ""
    m_mod = m % 1440
    return f"{m_mod // 60:02d}:{m_mod % 60:02d}{day_suffix}"


def format_payload(case: dict) -> dict:
    ci = case["canonical_intent"]
    svcs = ci.get("services", [])
    tw = ci.get("time_window")
    tw_fmt = None
    if tw:
        tw_fmt = {
            "start": mins_to_hhmm(tw["start_min"]),
            "end": mins_to_hhmm(tw["end_min"]),
            "crosses_midnight": bool(tw.get("end_day_offset", 0)),
        }
    order_named = [[svcs[u], svcs[v]] for u, v in ci.get("order_edges", [])]
    return {
        "reference_clock_myt": "2025-07-15T09:00:00+08:00 (Tuesday)",
        "style_profile": case["style_profile"],
        "stratum": case["stratum"],
        "stratum_directive": STRATUM_DIRECTIVES[case["stratum"]],
        "injected_edge_condition": case.get("injected_edge_condition"),
        "canonical_intent": {
            "services": svcs,
            "date": ci.get("date"),
            "time_window": tw_fmt,
            "order": order_named,
            "budget_rm": ci.get("budget_rm"),
            "distance_km": ci.get("distance_km"),
            "any_vendor_preference": ci.get("any_vendor_preference", False),
        },
    }


GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")


def call_llm(user_payload: dict) -> dict:
    api_key = os.environ["GEMINI_API_KEY"]
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        data=json.dumps({
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps(user_payload)}]}],
            "generationConfig": {
                "temperature": 0.7,
                "responseMimeType": "application/json",
            },
        }).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = json.loads(resp.read().decode("utf-8"))["candidates"][0]["content"]["parts"][0]["text"]

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    return json.loads(cleaned)


def audit_text(case: dict, text: str) -> list[str]:
    flags = []
    ci = case["canonical_intent"]
    low = text.lower()

    if not text.strip():
        return ["empty_text"]

    # Budget drop / hallucination check
    budget = ci.get("budget_rm")
    if budget is not None:
        if str(int(budget)) not in text:
            flags.append(f"missing_budget_{budget}")
    elif re.search(r"\brm\s*\d+|\$\s*\d+|\bringgit\b", low):
        flags.append("hallucinated_budget")

    # Distance drop / hallucination check
    dist = ci.get("distance_km")
    if dist is not None:
        d_str = str(int(dist)) if float(dist).is_integer() else str(dist)
        if d_str not in text:
            flags.append(f"missing_distance_{dist}")
    elif re.search(r"\b\d+(?:\.\d+)?\s*km\b", low):
        flags.append("hallucinated_distance")

    # Prevent accidental ambiguity in crisp strata
    if case["stratum"] in ("S1", "S3", "S4"):
        if re.search(r"\b(ish|around\s+\d|after lunch|after work)\b", low):
            flags.append("unintended_vague_time")

    return flags


def process_split(in_path: Path, out_path: Path, flags_out: Path, limit: int) -> int:
    """Generate up to `limit` new cases. Returns how many were generated."""
    done = {}
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                done[row["case_id"]] = row

    cases = [json.loads(l) for l in in_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    generated = 0

    with out_path.open("a", encoding="utf-8") as fout:
        for idx, case in enumerate(cases, 1):
            cid = case["case_id"]
            if cid in done:
                continue
            if generated >= limit:
                break

            payload = format_payload(case)
            result = None
            for attempt in range(6):
                try:
                    result = call_llm(payload)
                    break
                except Exception as exc:
                    wait = 5 * 2 ** attempt
                    print(f"  [{cid}] attempt {attempt + 1} failed: {exc} (retry in {wait}s)")
                    time.sleep(wait)

            if result is None:
                raise RuntimeError(f"Generation failed for {cid}")

            text = result["raw_request_text"].strip()
            flags = audit_text(case, text)
            if flags:
                with flags_out.open("a", encoding="utf-8") as ff:
                    ff.write(json.dumps({"case_id": cid, "stratum": case["stratum"], "flags": flags, "text": text}, ensure_ascii=False) + "\n")

            enriched = {
                **case,
                "raw_request_text": text,
                "generator_notes": {
                    "expressed_constraints": result.get("expressed_constraints", []),
                    "unexpressed_or_ambiguous_elements": result.get("unexpressed_or_ambiguous_elements", []),
                    "auto_audit_flags": flags,
                },
            }
            fout.write(json.dumps(enriched, ensure_ascii=False) + "\n")
            fout.flush()
            generated += 1
            print(f"[{idx:03d}/{len(cases):03d}] {cid} | flags={flags}")
    return generated


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    batch = int(os.getenv("BATCH_SIZE", "20"))
    base = OPTION_A
    flags_path = base / "audit_flags.jsonl"

    dev_out = base / "dev_40_prompted.jsonl"
    test_out = base / "test_200_prompted.jsonl"

    remaining = batch
    remaining -= process_split(base / "dev_40.jsonl", dev_out, flags_path, remaining)
    if remaining > 0:
        remaining -= process_split(base / "test_200.jsonl", test_out, flags_path, remaining)

    def count(path: Path) -> int:
        return sum(1 for l in path.read_text(encoding="utf-8").splitlines() if l.strip()) if path.exists() else 0

    def total(path: Path) -> int:
        return sum(1 for l in path.read_text(encoding="utf-8").splitlines() if l.strip())

    done_dev, done_test = count(dev_out), count(test_out)
    all_dev, all_test = total(base / "dev_40.jsonl"), total(base / "test_200.jsonl")
    print(f"Progress: dev {done_dev}/{all_dev}, test {done_test}/{all_test}")
    if done_dev < all_dev or done_test < all_test:
        print(f"Batch of {batch} done. Run again to continue.")
        return

    manifest_path = base / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["generator_model"] = GEMINI_MODEL
    manifest["sha256"]["dev_prompted"] = sha256_file(dev_out)
    manifest["sha256"]["test_prompted"] = sha256_file(test_out)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Updated manifest.json with prompted split SHA-256 hashes.")


if __name__ == "__main__":
    main()