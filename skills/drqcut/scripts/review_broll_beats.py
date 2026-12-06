"""Plan B-roll from final subtitles and check each cue against the actual edit's usage CSV."""
import argparse
import csv
import json
import math
import re
from fractions import Fraction
from pathlib import Path

from measure_broll_density import interval, read_table

COLUMNS = ("cue", "text", "treatment", "asset_ids", "visual_test", "start_move", "settled", "read_until")
USAGE = ("asset_id", "kind", "in_frame", "out_frame", "motion_out_frame")
CLOCK = r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})"


def seconds(parts):
    h, m, s, ms = map(int, parts)
    return Fraction(((h * 60 + m) * 60 + s) * 1000 + ms, 1000)


def subtitles(path):
    result = {}
    data = path.read_text(encoding="utf-8-sig").strip()
    for block in re.split(r"\n[ \t]*\n", data):
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdecimal():
            raise ValueError("Invalid numbered SRT block")
        cue = int(lines[0])
        times = re.fullmatch(CLOCK + r"\s*-->\s*" + CLOCK + r"(?:\s+.*)?", lines[1].strip())
        if not times or cue in result:
            raise ValueError(f"Invalid time or duplicate SRT cue {cue}")
        a, b = seconds(times.groups()[:4]), seconds(times.groups()[4:])
        text = " ".join(line.strip() for line in lines[2:]).strip()
        if a >= b or not text:
            raise ValueError(f"Empty cue or reversed times at {cue}")
        result[cue] = (a, b, text)
    return result


def write_plan(cues, path):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS + ("source_excerpt", "cut_on", "shot_sequence", "cut_away_when", "source_quality"))
        writer.writeheader()
        for cue, (_, _, text) in cues.items():
            writer.writerow({"cue": cue, "text": text})


def edit_usage(path, frames):
    placements = {}
    for row in read_table(path, USAGE):
        a, b = interval(row, frames)
        asset = row["asset_id"].strip()
        stop = int(row["motion_out_frame"]) if row["motion_out_frame"].strip() else a
        if not asset or not a <= stop <= b or (row["motion_out_frame"].strip() and stop == a):
            raise ValueError(f"Invalid placement in {path.name}")
        placements.setdefault(asset, []).append((a, b, stop))
    return placements


def review(cues, rows, placements, fps, frames):
    if fps <= 0 or frames <= 0:
        raise ValueError("Positive fps and frame count required")
    issues = []
    seen = set()
    for row in rows:
        cue = int(row["cue"])
        if cue not in cues or cue in seen:
            raise ValueError(f"Unknown or duplicate planned cue {cue}")
        seen.add(cue)
        a, b, text = cues[cue]
        start, end = (math.ceil(value * fps) for value in (a, b))
        if start >= frames or end > frames + 1:
            raise ValueError(f"Cue {cue} exceeds the edit")
        end = min(frames, end)
        def flag(problem):
            issues.append({"cue": cue, "time": float(a), "text": text, "issue": problem})
        if row["text"].strip() != text:
            flag("字幕已改动，重新对齐分镜")
        view = row["treatment"].strip()
        if view not in ("action", "evidence", "graphic", "presenter"):
            flag("选择展示动作、实证、图解或真人")
            continue
        if not row["visual_test"].strip():
            flag("补写观众能看见什么，或此处保留真人的原因")
        expected = [v.strip() for v in row["asset_ids"].split("|") if v.strip()]
        if view != "presenter" and not expected:
            flag("具体素材待取")
        for asset in expected:
            spans = [s for s in placements.get(asset, ()) if s[0] < end and s[1] > start]
            if not spans:
                flag(f"此句看不到指定素材 {asset}")
            elif view == "action" and not any(min(end, s[2]) - max(start, s[0]) >= 2 for s in spans):
                flag(f"此句的动作素材只有定帧 {asset}")
        timing = [row[k].strip() for k in ("start_move", "settled", "read_until")]
        if any(timing):
            if not all(n.isdecimal() for n in timing):
                flag("依次填写动画启动、落稳和阅读结束的输出帧")
            else:
                first, landed, last = map(int, timing)
                if not (start <= first < end and first < landed < last <= frames):
                    flag("检查触发词、落稳及阅读停留的顺序")
                elif expected and not any(s[0] <= first and last <= s[1] for key in expected for s in placements.get(key, ())):
                    flag("承载动效的素材没有持续到阅读结束")
    for cue in sorted(set(cues) - seen):
        issues.append({"cue": cue, "time": float(cues[cue][0]), "text": cues[cue][2], "issue": "这句还没有分镜"})
    return {"cues": len(cues), "planned": len(seen), "issues": sorted(issues, key=lambda x: x["time"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    check = sub.add_parser("check")
    for cmd in (prep, check):
        cmd.add_argument("srt", type=Path)
        cmd.add_argument("plan", type=Path)
    check.add_argument("usage", type=Path)
    check.add_argument("--fps", type=Fraction, required=True)
    check.add_argument("--frames", type=int, required=True)
    check.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        cues = subtitles(args.srt)
        if args.command == "prepare":
            write_plan(cues, args.plan)
            return 0
        result = review(cues, read_table(args.plan, COLUMNS), edit_usage(args.usage, args.frames), args.fps, args.frames)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        args.out.write_text(report + "\n", encoding="utf8")
    else:
        print(report)
    return int(bool(result["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
