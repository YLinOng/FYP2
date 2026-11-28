"""Set any_vendor_preference=true where the generated text says any vendor is acceptable.

Run from the repo root:  python -m builder.fix_any_vendor_labels [--write]

Owner review on 29 Nov 2026: dev_S3_003 ("I don't really have a preference for which vendor") and
test_S3_027 ("not sure which specific vendors I should pick yet") accept any vendor. Only the label
changes; plan feasibility does not depend on it, so gold counts and plans are unchanged. Every file
is copied to data/option_a/history/<label>/ with SHA256SUMS before writing.
"""
import argparse
import hashlib
import json
import sys

from builder.rebuild_tomtom_cases import ASCII, FILES, HISTORY, read, sha, write
from common.paths import OPTION_A

ANY_VENDOR = ("dev_S3_003", "test_S3_027")
INTENT_KEY = {"a1_forms": "intent"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    data = {name: read(OPTION_A / f"{name}.jsonl") for name in FILES}
    changed = []
    for name, rows in data.items():
        for row in rows:
            intent = row.get(INTENT_KEY.get(name, "canonical_intent"))
            if row["case_id"] in ANY_VENDOR and intent is not None and intent.get("any_vendor_preference") is not True:
                intent["any_vendor_preference"] = True
                changed.append((name, row["case_id"]))
    for name, cid in changed:
        print(f"{name}: {cid} any_vendor_preference -> true")
    if not changed:
        print("Nothing to change.")
        return 0
    if not args.write:
        print("Dry run: nothing written. Re-run with --write.")
        return 0

    stamp = hashlib.sha256(b"".join(sha(OPTION_A / f"{n}.jsonl").encode() for n in FILES)).hexdigest()[:12]
    folder = HISTORY / f"before-any-vendor-fix-{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    sums = []
    for src in [OPTION_A / f"{n}.jsonl" for n in FILES] + [OPTION_A / "manifest.json"]:
        with (folder / src.name).open("xb") as fh:  # exclusive create: never overwrite a kept copy
            fh.write(src.read_bytes())
        sums.append(f"{sha(src)}  {src.name}\n")
    (folder / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
    for name in {n for n, _ in changed}:
        write(OPTION_A / f"{name}.jsonl", data[name], ASCII.get(name, True))

    manifest_path = OPTION_A / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    keys = {"dev_40": "dev", "test_200": "test", "a1_forms": "a1_forms", "gold_reference": "gold",
            "dev_40_prompted": "dev_prompted", "test_200_prompted": "test_prompted"}
    manifest["sha256"].update({keys[n]: sha(OPTION_A / f"{n}.jsonl") for n in FILES})
    manifest["any_vendor_fix"] = {"cases": list(ANY_VENDOR), "previous_files": f"history/{folder.name}"}
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {len({n for n, _ in changed})} files; previous copies in history/{folder.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
