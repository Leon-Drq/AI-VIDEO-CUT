"""Render equal-duration, native-speed reference/edit excerpts side by side."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont


def video_duration(probe, path):
    raw = subprocess.check_output([probe, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=duration:format=duration", "-of", "json", str(path)])
    info = json.loads(raw)
    if not info.get("streams"):
        raise ValueError(f"Missing video stream in {path}")
    value = info["streams"][0].get("duration")
    if value in ("N/A", None):
        value = info["format"].get("duration")
    duration = float(value)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Unknown video duration in {path}")
    return duration


def read_beats(path, names, durations, fps):
    beats = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        required = {"label", "duration", *(n+"_seconds" for n in names)}
        if not required.issubset(rows.fieldnames or []):
            raise ValueError(f"Required columns: {sorted(required)}")
        for row in rows:
            times = [float(row[n+"_seconds"]) for n in names]
            duration = float(row["duration"])
            if not math.isfinite(duration):
                raise ValueError(f"Invalid duration on row {rows.line_num}")
            frames = round(duration * fps)
            label = row["label"].strip()
            if not label or frames < 1:
                raise ValueError(f"Invalid label or duration on row {rows.line_num}")
            for t, total in zip(times, durations):
                if not math.isfinite(t) or t < 0 or t + frames/fps > total + .0001:
                    raise ValueError(f"Excerpt exceeds source on row {rows.line_num}")
            beats.append((label, times, frames))
    if not beats:
        raise ValueError("Supply at least one comparison beat")
    return beats


def font_at(size, path):
    if path:
        return ImageFont.truetype(str(path), size)
    for name in ("msyh.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def header(path, label, names, starts, width, font):
    strip = Image.new("RGB", (width*len(names), 94), (24,26,27))
    pen = ImageDraw.Draw(strip)
    size = 31
    face = font_at(size, font)
    while pen.textlength(label, font=face) > strip.width-28 and size > 12:
        size -= 1
        face = font_at(size, font)
    if pen.textlength(label, font=face) > strip.width-28:
        raise ValueError(f"Shorten the comparison label: {label}")
    pen.text((12,3), label, font=face, fill=(246,242,225))
    english = {"reference":"Reference","previous":"Previous","edit":"Edit"}
    chinese = {"reference":"参考片","previous":"上一版","edit":"本次成片"}
    labels = chinese if font else english
    for i, (key, start) in enumerate(zip(names, starts)):
        stamp = f"{int(start)//60:02d}:{start%60:05.2f}"
        pen.text((i*width+12,53), f"{labels[key]}   {stamp}", font=font_at(21,font), fill=(209,226,214))
    strip.save(path)


def run(args):
    if args.output.exists():
        raise ValueError(f"Choose a new output path: {args.output}")
    if args.fps <= 0 or args.width < 128 or args.width%2:
        raise ValueError("Use a positive fps and an even column width of at least 128")
    paths = {"reference":args.reference}
    if args.previous:
        paths["previous"] = args.previous
    paths["edit"] = args.edit
    if args.audio != "none" and args.audio not in paths:
        raise ValueError("Selected audio column is absent")
    durations = [video_duration(args.ffprobe, p) for p in paths.values()]
    beats = read_beats(args.beats, list(paths), durations, args.fps)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    width, height = args.width, 2*round(args.width*16/18)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        work = Path(tmp)
        def ff(options):
            subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *options], check=True)
        file_list = []
        for i,(label,starts,frames) in enumerate(beats):
            head = work/"header.png"
            header(head,label,list(paths),starts,width,args.font)
            inputs = []
            filters = []
            for j,(p,t) in enumerate(zip(paths.values(),starts)):
                inputs += ["-ss",f"{t:.9f}","-i",str(p)]
                filters.append(f"[{j}:v:0]setpts=PTS-STARTPTS,fps={args.fps},"
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{j}]")
            names = "".join(f"[v{j}]" for j in range(len(paths)))
            filters += [f"{names}hstack=inputs={len(paths)}:shortest=1[body]",
                        f"[{len(paths)}:v][body]vstack=shortest=1,format=yuv420p[out]"]
            clip = work/f"clip-{i}.mp4"
            ff([*inputs,"-loop","1","-framerate",str(args.fps),"-i",str(head),"-filter_complex",";".join(filters),
                "-map","[out]","-an","-frames:v",str(frames),"-c:v","libx264","-preset","veryfast","-crf","17",str(clip)])
            if abs(video_duration(args.ffprobe,clip)-frames/args.fps) > .51/args.fps:
                raise ValueError(f"Short decode while rendering {label}")
            file_list.append(f"file '{clip.name}'\nduration {frames/args.fps:.9f}\n")
        listing = work/"list.txt"
        listing.write_text("ffconcat version 1.0\n"+"".join(file_list),encoding="ascii")
        cmd = ["-f","concat","-safe","0","-i",str(listing)]
        if args.audio != "none":
            index = list(paths).index(args.audio)
            filters = []
            for i,(_,starts,frames) in enumerate(beats):
                duration = frames/args.fps
                filters.append(f"[1:a:0]atrim=start={starts[index]:.9f}:duration={duration:.9f},"
                    f"asetpts=PTS-STARTPTS,apad,atrim=duration={duration:.9f}[s{i}]")
            streams = "".join(f"[s{i}]" for i in range(len(beats)))
            filters.append(f"{streams}concat=n={len(beats)}:v=0:a=1[sound]")
            cmd += ["-i",str(paths[args.audio]),"-filter_complex",";".join(filters),"-map","0:v:0","-map","[sound]","-c:a","aac","-b:a","160k"]
        else:
            cmd += ["-map","0:v:0","-an"]
        dest = work/"review.mp4"
        ff([*cmd,"-c:v","copy","-movflags","+faststart",str(dest)])
        # Same volume, exclusive create: a concurrent run cannot overwrite another result.
        try:
            os.link(dest,args.output)
        except FileExistsError:
            raise
        except OSError:
            # FAT/exFAT volumes and some network shares do not support hard links.
            with args.output.open("xb") as out:
                try:
                    with dest.open("rb") as source:
                        shutil.copyfileobj(source,out)
                except BaseException:
                    out.close()
                    args.output.unlink()
                    raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("reference","edit","beats","output"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--previous",type=Path)
    parser.add_argument("--fps",type=int,default=25)
    parser.add_argument("--width",type=int,default=320)
    parser.add_argument("--font",type=Path)
    parser.add_argument("--audio",choices=("none","reference","previous","edit"),default="none")
    parser.add_argument("--ffmpeg",default=shutil.which("ffmpeg") or "ffmpeg")
    parser.add_argument("--ffprobe",default=shutil.which("ffprobe") or "ffprobe")
    args = parser.parse_args()
    try:
        run(args)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
