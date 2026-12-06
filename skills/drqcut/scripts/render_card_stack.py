"""Render a layered stack of real evidence images on the output frame grid."""
import argparse
import json
import math
import os
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps


def ease(frame, start, duration):
    t = min(1, max(0, (frame - start) / duration))
    return t * t * (3 - 2 * t)


def load_card(root, spec):
    with Image.open(root / spec["file"]) as file:
        source = ImageOps.exif_transpose(file).convert("RGBA")
    if "crop" in spec:
        x, y, w, h = spec["crop"]
        if min(x, y) < 0 or min(w, h) <= 0 or x+w > source.width or y+h > source.height:
            raise ValueError("crop must be within the oriented source")
        source = source.crop((x, y, x+w, y+h))
    _, _, w, h = spec["rect"]
    if min(w, h) < 4:
        raise ValueError("card width and height must be at least four pixels")
    plate = Image.new("RGBA", (w, h), spec.get("paper", "white"))
    fit = ImageOps.contain(source, (w, h), Image.Resampling.LANCZOS)
    plate.alpha_composite(fit, ((w-fit.width)//2, (h-fit.height)//2))
    mask = Image.new("L", (w, h))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w-1, h-1), radius=min(12, w//20, h//20), fill=255)
    plate.putalpha(mask)
    return plate


def project(screen, spec, width, height, entrance, retreat):
    x, y, w, h = spec["rect"]
    side = spec.get("side", 1)
    if side not in (-1, 1):
        raise ValueError("side must be +1 or -1")
    focal = max(width, height) * 1.3
    left = 1 - entrance
    yaw = math.radians(side * 21 * left - 7 * retreat)
    pitch = math.radians(-10 * left + 3 * retreat)
    corners = []
    for u, v in [(-w/2, -h/2), (w/2, -h/2), (w/2, h/2), (-w/2, h/2)]:
        z = -u * math.sin(yaw)
        dx = x + w/2 - width/2 + u * math.cos(yaw) + w*(side*.15*left-.035*retreat)
        dy = y + h/2 - height/2 + v * math.cos(pitch) - z * math.sin(pitch) + h*(.20*left-.035*retreat)
        dz = z * math.cos(pitch) + v * math.sin(pitch) - focal*(.07*left+.065*retreat)
        k = focal / (focal - dz)
        corners.append((width/2 + k*dx, height/2 + k*dy))
    # Restrict the resampling work to the projected area, including rotated corners.
    points = np.asarray(corners)
    ox, oy = np.floor(points.min(axis=0)).astype(int) - 1
    ex, ey = np.ceil(points.max(axis=0)).astype(int) + 1
    matrix = []
    targets = []
    for (px, py), (sx, sy) in zip(points - (ox, oy), [(0,0),(w,0),(w,h),(0,h)]):
        matrix.extend(([px, py, 1, 0, 0, 0, -px*sx, -py*sx],
                       [0, 0, 0, px, py, 1, -px*sy, -py*sy]))
        targets.extend((sx, sy))
    coeffs = np.linalg.solve(matrix, targets)
    layer = screen.transform((ex-ox, ey-oy), Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC)
    return layer, (int(ox), int(oy))


def composite(frame, plate, spec, number, following):
    speed = spec.get("move_frames", 12)
    entrance = ease(number, spec["frame"], speed)
    retreat = ease(number, following["frame"], following.get("move_frames", 12)) if following else 0
    layer, (x, y) = project(plate, spec, *frame.size, entrance, retreat)
    margin = max(8, int(min(frame.size)*.04))
    alpha = layer.getchannel("A")
    shade = Image.new("L", (layer.width+2*margin, layer.height+2*margin))
    shade.paste(alpha.point(lambda value: value*.32), (margin, margin))
    shade = shade.filter(ImageFilter.GaussianBlur(margin*.3))
    frame.paste((11, 16, 30), (x-margin+3, y-margin+8), shade)
    frame.paste(layer, (x, y), alpha)


def render(plan_file, output, ffmpeg):
    plan = json.loads(plan_file.read_text(encoding="utf-8-sig"))
    width, height = plan["size"]
    fps = Fraction(str(plan["fps"]))
    length = plan["frames"]
    if fps <= 0 or not isinstance(length, int) or length < 1 or min(width, height) < 4 or width%2 or height%2:
        raise ValueError("Expected positive FPS, frame count and even canvas dimensions")
    specs = plan["cards"]
    marks = [s["frame"] for s in specs]
    if not marks or any(type(m) is not int or not 0 <= m < length for m in marks) or marks != sorted(marks):
        raise ValueError("Cards need ordered entry frames within the timeline")
    if any(not isinstance(s.get("move_frames", 12), int) or s.get("move_frames", 12) < 1 for s in specs):
        raise ValueError("move_frames must be a positive integer")
    plates = [load_card(plan_file.parent, s) for s in specs]
    if "background" in plan and "background_image" not in plan:
        background = Image.new("RGB", (width, height), plan["background"])
    else:
        background_file = (plan_file.parent / plan["background_image"] if "background_image" in plan
                           else Path(__file__).resolve().parents[1] / "assets" / "graphite.png")
        with Image.open(background_file) as file:
            background = ImageOps.fit(ImageOps.exif_transpose(file).convert("RGB"), (width, height), Image.Resampling.LANCZOS)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        temp = Path(directory) / "encoded.mp4"
        cmd = [ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size",
               f"{width}x{height}", "-framerate", str(fps), "-i", "-", "-an", "-c:v", "libx264",
               "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            with proc.stdin as pipe:
                for n in range(length):
                    frame = background.copy()
                    for j, card in enumerate(specs):
                        if n < card["frame"]:
                            break
                        following = specs[j+1] if j+1 < len(specs) else None
                        composite(frame, plates[j], card, n, following)
                    pipe.write(frame.tobytes())
            if proc.wait():
                raise RuntimeError("FFmpeg failed to encode the card stack")
        if os.name == "nt":
            os.rename(temp, output)
        else:
            os.link(temp, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".mp4" or args.output.exists():
        parser.error("Choose a new .mp4 output path")
    render(args.plan, args.output, args.ffmpeg)
