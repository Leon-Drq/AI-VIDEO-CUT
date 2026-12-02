"""Check actual source-frame reads against independently marked shot boundaries."""
import argparse
import json
from pathlib import Path


def is_frame(value):
    return type(value) is int and value >= 0


def interval(value):
    return (isinstance(value, list) and len(value) == 2 and
            all(is_frame(n) for n in value) and value[0] < value[1])


def audit(plan, trace):
    if not isinstance(plan, dict) or not plan or not isinstance(trace, dict):
        raise ValueError("Expected a nonempty clip plan and a trace keyed by clip ID.")
    errors = []
    checked = 0
    bad_frames = 0
    for key in trace.keys() - plan.keys():
        errors.append(f"{key}: traced clip missing from plan")
    for key, clip in plan.items():
        if not isinstance(clip, dict):
            raise ValueError(f"{key}: expected a clip object")
        asset = clip.get("asset")
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError(f"{key}: missing expected asset ID")
        if not interval(clip.get("output")) or not interval(clip.get("source")):
            raise ValueError(f"{key}: use nonempty half-open frame intervals")
        start, end = clip["output"]
        first, stop = clip["source"]
        actual = trace.get(key)
        if not isinstance(actual, dict) or actual.get("asset") != asset:
            errors.append(f"{key}: missing trace or unexpected source asset")
            continue
        reads = actual.get("reads")
        if actual.get("start") != start or not is_frame(actual.get("start")):
            errors.append(f"{key}: wrong trace start, expected output frame {start}")
            continue
        if not isinstance(reads, list) or len(reads) != end - start:
            errors.append(f"{key}: expected {end - start} consecutive output-frame reads")
            continue
        examples = []
        count = 0
        for frame, read in enumerate(reads, start):
            contributors = read if isinstance(read, list) else [read]
            if not contributors or any(not is_frame(n) for n in contributors):
                raise ValueError(f"{key}: invalid source frame(s) at output frame {frame}")
            checked += 1
            if any(n < first or n >= stop for n in contributors):
                count += 1
                if len(examples) < 8:
                    examples.append(f"output {frame} -> source {contributors}")
        if count:
            bad_frames += count
            errors.append(f"{key}: {count} outside [{first}, {stop}): " + ", ".join(examples))
    return {"verdict": "FAIL" if errors else "PASS", "clips_planned": len(plan),
            "clip_frames_checked": checked, "clip_frames_outside": bad_frames, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        report = audit(json.loads(args.plan.read_text(encoding="utf-8-sig")),
                       json.loads(args.trace.read_text(encoding="utf-8-sig")))
    except (ValueError, OSError) as exc:
        report = {"verdict": "FAIL", "errors": [str(exc)]}
    result = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(result + "\n", encoding="utf-8")
    print(result)
    return int(report["verdict"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
