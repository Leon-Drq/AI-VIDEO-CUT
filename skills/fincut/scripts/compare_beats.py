"""Compare matched spoken beats at their own timestamps. Requires FFmpeg and Pillow."""
import argparse
import io
import json
import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def duration(probe, path):
    command = [probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=duration:format=duration", "-of", "json", str(path)]
    info = json.loads(subprocess.check_output(command))
    if not info.get("streams"):
        raise ValueError(f"No video stream in {path}")
    value = info["streams"][0].get("duration", "N/A")
    return float(info["format"]["duration"] if value == "N/A" else value)


def font_for_review(custom):
    for name in (custom, "msyh.ttc", "PingFang.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans.ttf"):
        if name:
            try:
                return ImageFont.truetype(str(name), 17)
            except OSError:
                if name == custom:
                    raise
    return ImageFont.load_default()


def check_times(values, limit, name):
    if not isinstance(values, list) or len(values) < 2:
        raise ValueError(f"{name} needs at least two timestamps")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v < limit for v in values):
        raise ValueError(f"{name} contains a timestamp outside the video")
    if any(b <= a for a, b in zip(values, values[1:])):
        raise ValueError(f"{name} timestamps must increase")


def extract(ffmpeg, source, time):
    command = [ffmpeg, "-v", "error", "-ss", str(time), "-i", str(source), "-map", "0:v:0",
               "-frames:v", "1", "-vf", "scale=240:426:force_original_aspect_ratio=decrease",
               "-c:v", "png", "-f", "image2pipe", "-"]
    frame = subprocess.check_output(command)
    if not frame:
        raise ValueError(f"Could not decode {source} at {time} s")
    with Image.open(io.BytesIO(frame)) as image:
        return ImageOps.pad(image.convert("RGB"), (240, 426), color="#12151a")


def sheet(ffmpeg, sources, beat, font, destination):
    width = 240
    row = 464
    columns = len(beat["cut"])
    page = Image.new("RGB", (width * columns, row * 2 + 36), "#181b20")
    draw = ImageDraw.Draw(page)
    draw.text((9, 7), beat["name"], font=font, fill="white")
    for index, (role, source) in enumerate(zip(("reference", "cut"), sources)):
        for col, time in enumerate(beat[role]):
            x, y = col * width, index * row + 36
            page.paste(extract(ffmpeg, source, time), (x, y))
            draw.text((x + 7, y + 432), f"{role}   {time:.2f} s", font=font, fill="#efcd92")
    page.save(destination, quality=90)


def play_pair(ffmpeg, sources, beat, destination):
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n"]
    lengths = []
    for key, path in zip(("reference", "cut"), sources):
        times = beat[key]
        length = times[-1] - times[0]
        lengths.append(length)
        command.extend(["-ss", str(times[0]), "-t", str(length), "-i", str(path)])
    longest = max(lengths)
    filters = []
    for i, length in enumerate(lengths):
        filters.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps=25,"
                       "scale=360:640:force_original_aspect_ratio=decrease,"
                       "pad=360:640:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                       f"tpad=stop_mode=add:stop_duration={longest-length:.6f}:color=black[v{i}]")
    filters.append("[v0][v1]hstack=inputs=2[v]")
    command.extend(["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "1:a:0?",
                    "-t", str(longest), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(destination)])
    subprocess.run(command, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("cut", type=Path)
    parser.add_argument("beats", type=Path, help="UTF-8 JSON array with name, reference and cut")
    parser.add_argument("out", type=Path)
    parser.add_argument("--clips", action="store_true", help="Also export real-time side-by-side MP4s")
    parser.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    parser.add_argument("--ffprobe", default=shutil.which("ffprobe") or "ffprobe")
    parser.add_argument("--font", help="A TrueType or OpenType font for beat titles")
    args = parser.parse_args()
    sources = [args.reference, args.cut]
    limits = [duration(args.ffprobe, source) for source in sources]
    beats = json.loads(args.beats.read_text(encoding="utf-8-sig"))
    if not isinstance(beats, list) or not beats:
        parser.error("Supply at least one beat")
    for beat in beats:
        if not isinstance(beat, dict) or not isinstance(beat.get("name"), str):
            parser.error("Each beat needs a name")
        for role, limit in zip(("reference", "cut"), limits):
            check_times(beat.get(role), limit, role)
        if len(beat["reference"]) != len(beat["cut"]):
            parser.error("Pair the same number of action states on each side")
    args.out.mkdir(parents=True, exist_ok=True)
    font = font_for_review(args.font)
    for i, beat in enumerate(beats, 1):
        stem = f"beat-{i:02d}"
        sheet(args.ffmpeg, sources, beat, font, args.out / f"{stem}.jpg")
        if args.clips:
            play_pair(args.ffmpeg, sources, beat, args.out / f"{stem}.mp4")


if __name__ == "__main__":
    main()
