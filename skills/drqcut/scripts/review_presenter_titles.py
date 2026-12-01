"""Build a phone-size review sheet for every registered presenter headline in a CFR export."""
import argparse
import json
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def check_entries(entries, frames, width, bounds):
    if not isinstance(entries, list) or not entries:
        raise ValueError("Provide the non-empty headline list from the picture timeline.")
    if bounds and not 0 < bounds[0] <= bounds[1] <= 1:
        raise ValueError("The width range must be in (0, 1].")
    samples = []
    previous_end = 0
    for item in entries:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ValueError("Every entry needs its headline text.")
        label = item["text"]
        times = [item.get(k) for k in ("in_frame", "settled_frame", "check_frame", "out_frame")]
        if any(type(value) is not int for value in times):
            raise ValueError(f"{label}: use integer frame numbers.")
        start, settled, check, end = times
        if not previous_end <= start <= settled <= check < end <= frames:
            raise ValueError(f"{label}: check the frame order, overlaps, and export length.")
        ink = item.get("ink_width_px")
        if type(ink) not in (int, float) or not 0 < ink <= width:
            raise ValueError(f"{label}: measure ink_width_px on the settled, unmasked title.")
        if bounds and not bounds[0] <= ink / width <= bounds[1]:
            raise ValueError(f"{label}: ink width {ink / width:.1%} falls outside the selected range.")
        samples.append([start, (start + settled) // 2, settled, check])
        previous_end = end
    return samples


def create_sheet(args):
    probe = subprocess.check_output([
        args.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,r_frame_rate,avg_frame_rate,nb_frames", "-of", "json", str(args.video)
    ])
    stream = json.loads(probe)["streams"][0]
    if Fraction(stream["r_frame_rate"]) != Fraction(stream["avg_frame_rate"]):
        raise ValueError("Use the constant-frame-rate delivery master and its final frame numbers.")
    entries = json.loads(args.titles.read_text(encoding="utf-8-sig"))
    width, height = stream["width"], stream["height"]
    samples = check_entries(entries, int(stream["nb_frames"]), width, args.width_range)
    needed = sorted({n for row in samples for n in row})
    thumb_width = 360
    thumb_height = round(height * thumb_width / width)
    row_height = thumb_height + 62
    sheet = Image.new("RGB", (4 * thumb_width, row_height * len(entries)), "#171717")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(args.font), size=18) if args.font else ImageFont.load_default()
    stages = ("in", "moving", "settled", "occlusion")
    with tempfile.TemporaryDirectory() as folder:
        expr = "+".join(f"eq(n\\,{n})" for n in needed)
        subprocess.run([
            args.ffmpeg, "-nostdin", "-v", "error", "-i", str(args.video), "-map", "0:v:0",
            "-vf", f"select={expr},scale={thumb_width}:{thumb_height}", "-an", "-fps_mode", "vfr",
            "-q:v", "2", str(Path(folder) / "%06d.jpg")
        ], check=True)
        files = sorted(Path(folder).glob("*.jpg"))
        if len(files) != len(needed):
            raise ValueError(f"Decoded {len(files)} thumbnails for {len(needed)} distinct frames.")
        index = dict(zip(needed, files))
        for row, (entry, shots) in enumerate(zip(entries, samples)):
            y = row * row_height
            title = entry["text"] if args.font else f"Title {row + 1}"
            draw.text((8, y + 2), f"{title}   {entry['ink_width_px'] / width:.1%}", font=font, fill="white")
            for col, n in enumerate(shots):
                x = col * thumb_width
                with Image.open(index[n]) as frame:
                    sheet.paste(frame, (x, y + 29))
                draw.text((x + 8, y + 30 + thumb_height), f"{stages[col]}  f{n}", font=font, fill="white")
    args.sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.sheet, quality=92)
    print(f"{len(entries)} headlines; {len(needed)} distinct frames; {args.sheet}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("titles", type=Path)
    parser.add_argument("--sheet", type=Path, required=True, help="Output JPG or PNG.")
    parser.add_argument("--font", type=Path, help="CJK font for the row headings.")
    parser.add_argument("--width-range", nargs=2, type=float, metavar=("MIN", "MAX"),
                        help="Optional approved ink-width fractions for this group of peer titles.")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    try:
        create_sheet(args)
    except (ValueError, KeyError, IndexError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Title review failed: {error}\n")


if __name__ == "__main__":
    main()
