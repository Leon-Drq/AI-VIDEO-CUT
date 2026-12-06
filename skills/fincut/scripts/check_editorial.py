"""Check annotated evidence intervals and timed reveals on the final edit clock."""
import argparse
from array import array
import json
import math
from pathlib import Path
import subprocess
import sys


def number(value, field):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return value


def label(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} needs a nonempty label")
    return value.strip()


def check_fields(row, allowed):
    if not isinstance(row, dict):
        raise ValueError("expected a record")
    unknown = set(row) - allowed
    if unknown:
        raise ValueError(f"unknown fields: {sorted(unknown)}")


def interval(start, end, duration):
    if not 0 <= number(start, "start") < number(end, "end") <= duration:
        raise ValueError(f"invalid interval [{start}, {end})")
    return start, end


def read_rows(plan, field, duration):
    rows = plan.get(field, [])
    if not isinstance(rows, list):
        raise ValueError(f"{field} must be a list")
    parsed = []
    fields = {"name", "start", "end", "scope", "lane"}
    if field == "evidence":
        fields.add("source")
    for row in rows:
        check_fields(row, fields)
        start, end = interval(row["start"], row["end"], duration)
        scope = row["scope"]
        if not isinstance(scope, dict) or not {"subject", "measure"} <= scope.keys():
            raise ValueError("scope needs subject and measure")
        scope = {label(k, "scope key"): label(v, k) for k, v in scope.items()}
        item = dict(start=start, end=end, scope=scope, lane=label(row.get("lane", "main"), "lane"),
                    name=label(row["name"], "name"))
        if field == "evidence":
            source = row.get("source", "")
            if not isinstance(source, str):
                raise ValueError("source must be a text locator")
            item["source"] = source.strip()
        parsed.append(item)
    return parsed


def check_claims(claims, plates):
    findings = []
    plates = sorted(plates, key=lambda item: item["start"])
    for claim in claims:
        left, right = claim["start"], claim["end"]
        cursor = left
        for plate in plates:
            start = max(left, plate["start"])
            end = min(right, plate["end"])
            if plate["lane"] != claim["lane"] or start >= end:
                continue
            if start > cursor:
                findings.append(dict(issue="missing_evidence", claim=claim["name"], span=[cursor, start]))
            cursor = max(cursor, end)
            expected, shown = claim["scope"], plate["scope"]
            differences = {key: [expected.get(key), shown.get(key)] for key in sorted(expected.keys() | shown.keys())
                           if expected.get(key) != shown.get(key)}
            location = dict(claim=claim["name"], evidence=plate["name"], span=[start, end])
            if differences:
                findings.append(dict(issue="scope_mismatch", differences=differences, **location))
            if not plate["source"]:
                findings.append(dict(issue="missing_source", **location))
        if cursor < right:
            findings.append(dict(issue="missing_evidence", claim=claim["name"], span=[cursor, right]))
    return findings


def impact_peak(path, start, end, ffmpeg):
    # Preserve separate channels so a wide impact will not disappear in a mono sum.
    rate, channels = 48000, 2
    args = [ffmpeg, "-nostdin", "-v", "error", "-ss", str(start), "-i", str(path),
            "-t", str(end - start), "-map", "0:a:0", "-vn", "-ac", str(channels),
            "-ar", str(rate), "-f", "f32le", "-"]
    raw = subprocess.check_output(args)
    samples = array("f")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if len(samples) // channels < round((end - start) * rate) - 1 or not samples:
        raise ValueError("foley track does not span the marked impact window")
    index = max(range(len(samples)), key=lambda j: abs(samples[j]))
    if abs(samples[index]) < 1e-7:
        return None
    return start + (index // channels) / rate


def check_reveals(rows, duration, fps, track, ffmpeg):
    measurements, findings = [], []
    if not isinstance(rows, list):
        raise ValueError("reveals must be a list")
    for row in rows:
        check_fields(row, {"name", "anchor", "visible", "tolerance_frames", "impact_window"})
        name = label(row["name"], "name")
        anchor = number(row["anchor"], "anchor")
        visible = number(row["visible"], "visible")
        tolerance = number(row.get("tolerance_frames", 2), "tolerance_frames")
        if not (0 <= anchor < duration and 0 <= visible < duration and tolerance >= 0):
            raise ValueError(f"invalid reveal timing for {name}")
        observations = {"visible": visible}
        if "impact_window" in row:
            window = row["impact_window"]
            if not isinstance(window, list) or len(window) != 2 or track is None:
                raise ValueError("impact_window needs two times and --foley")
            start, end = interval(*window, duration)
            observations["impact"] = impact_peak(track, start, end, ffmpeg)
        for event, observed in observations.items():
            result = dict(reveal=name, event=event, anchor=anchor, tolerance_frames=tolerance)
            if observed is None:
                findings.append(dict(issue="silent_impact_window", **result))
                continue
            delta = observed - anchor
            result.update(observed=round(observed, 6), delta_s=round(delta, 6),
                          delta_frames=round(delta * fps, 2))
            measurements.append(result)
            if abs(delta * fps) > tolerance + 1e-7:
                findings.append(dict(issue="early" if delta < 0 else "late", **result))
    return measurements, findings


def audit(plan, track=None, ffmpeg="ffmpeg"):
    check_fields(plan, {"duration", "fps", "claims", "evidence", "reveals"})
    duration, fps = number(plan["duration"], "duration"), number(plan["fps"], "fps")
    if duration <= 0 or fps <= 0:
        raise ValueError("duration and fps must be positive")
    claims = read_rows(plan, "claims", duration)
    plates = read_rows(plan, "evidence", duration)
    reveals = plan.get("reveals", [])
    if not claims and not reveals:
        raise ValueError("supply at least one claim or reveal")
    findings = check_claims(claims, plates)
    measurements, timing_issues = check_reveals(reveals, duration, fps, track, ffmpeg)
    return dict(checked_claims=len(claims), checked_reveals=len(reveals),
                observations=measurements, findings=findings + timing_issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path, help="JSON with annotated claims, evidence and/or reveals")
    parser.add_argument("--foley", type=Path, help="time-aligned isolated effects track, starting at zero")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    try:
        plan = json.loads(args.review.read_text(encoding="utf-8-sig"))
        result = audit(plan, args.foley, args.ffmpeg)
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
