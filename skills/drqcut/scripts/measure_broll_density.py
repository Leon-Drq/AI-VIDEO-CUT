"""Measure final-edit B-roll and moving-source density from two UTF-8 CSVs."""
import argparse
import csv
import json
from collections import Counter
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from statistics import median

from audit_timeline import coverage_report


def read_table(path, required):
    with path.open(encoding="utf-8-sig", newline="") as file:
        table = csv.DictReader(file)
        missing = set(required) - set(table.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} is missing {', '.join(sorted(missing))}")
        return list(table)


def interval(row, total):
    start, end = int(row["in_frame"]), int(row["out_frame"])
    if not 0 <= start < end <= total:
        raise ValueError(f"Invalid frame interval [{start}, {end})")
    return start, end


def measure(usage_path, scenes_path, frames, fps):
    if frames <= 0 or fps <= 0:
        raise ValueError("Frame count and frame rate must be positive")
    scenes = []
    cursor = 0
    for row in read_table(scenes_path, ("section", "in_frame", "out_frame")):
        start, end = interval(row, frames)
        section = row["section"].strip()
        if not section or start != cursor:
            raise ValueError("Scene rows must cover the full edit in order")
        scenes.append((section, start, end))
        cursor = end
    if cursor != frames:
        raise ValueError("Last scene must end at the frame count of the export")

    kinds = {}
    usage = []
    moving = []
    for row in read_table(usage_path, ("asset_id", "kind", "in_frame", "out_frame", "motion_out_frame")):
        start, end = interval(row, frames)
        key, kind = row["asset_id"].strip(), row["kind"].strip()
        if not key or not kind or kinds.setdefault(key, kind) != kind:
            raise ValueError("Each nonempty source ID must have a single category")
        usage.append((key, start, end))
        if row["motion_out_frame"].strip():
            stop = int(row["motion_out_frame"])
            if not start < stop <= end:
                raise ValueError(f"Moving frames outside placement of {key}")
            moving.append((start, stop))

    def seconds(n):
        return round(float(n / fps), 3)

    def coverage(intervals, a, b):
        local = [(max(i, a)-a, min(j, b)-a) for i, j in intervals if i < b and j > a]
        # Union on the integer frame grid via the existing timeline audit.
        report = coverage_report(b-a, local)
        count = int(report["covered_seconds"])  # frame units for this call
        gaps = [(a+int(g["start"]), a+int(g["end"])) for g in report["uncovered_ranges"]]
        return count, gaps

    def metrics(group):
        a, b = group[0][1], group[-1][2]
        duration = b-a
        sources = {key for key, i, j in usage if i < b and j > a}
        covered, gaps = coverage(((i, j) for _, i, j in usage), a, b)
        motion, _ = coverage(moving, a, b)
        return {
            "start": seconds(a), "end": seconds(b),
            "scene_groups": len(group), "distinct": len(sources),
            "inventory": dict(sorted(Counter(kinds[key] for key in sources).items())),
            "coverage_seconds": seconds(covered), "coverage_percent": round(100*covered/duration, 2),
            "motion_seconds": seconds(motion), "motion_percent": round(100*motion/duration, 2),
            "unique_per_min": round(float(60*fps*len(sources)/duration), 2),
            "scenes_per_min": round(float(60*fps*len(group)/duration), 2),
            "median_scene": seconds(median([j-i for _, i, j in group])),
            "gaps": [[seconds(i), seconds(j), seconds(j-i)] for i, j in gaps],
        }

    return {
        "whole": metrics(scenes),
        "sections": [{"section": name, **metrics(list(rows))}
                     for name, rows in groupby(scenes, key=lambda row: row[0])],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path)
    parser.add_argument("scenes", type=Path)
    parser.add_argument("--frames", type=int, required=True)
    parser.add_argument("--fps", required=True, help="Examples: 25, 30000/1001")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        result = measure(args.assets, args.scenes, args.frames, Fraction(args.fps))
    except (OSError, ValueError, ZeroDivisionError) as exc:
        parser.error(str(exc))
    data = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(data + "\n", encoding="utf-8")
    else:
        print(data)


if __name__ == "__main__":
    main()
