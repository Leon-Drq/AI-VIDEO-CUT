"""Frame-based keyframes for an entering layer. Coordinates use the caller's pixel space."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    scale: float = 1.0
    rotation: float = 0.0
    opacity: float = 1.0


def entrance_pose(frame, start, contact, settle, origin, landing, rebound=0.045):
    """Return a pose at a frame; start, contact and settle are distinct animation keys.

    A layer arrives at its destination exactly at contact. A short, damped follow-through
    continues in the original direction and returns to the landing pose at settle.
    Opacity is clamped; scale stays positive. An invisible pre-roll is allowed.
    """
    if not start < contact <= settle:
        raise ValueError("Expected start < contact <= settle")
    if not 0 <= rebound <= 0.3:
        raise ValueError("Rebound should be a fraction in [0, 0.3]")
    if frame < start:
        return Pose(origin.x, origin.y, origin.scale, origin.rotation, 0.0)
    if frame >= settle:
        return landing
    if frame <= contact:
        u = (frame - start) / (contact - start)
        q = u * u * (2.65 - 1.65 * u)
    else:
        u = (frame - contact) / (settle - contact)
        q = 1.0 + rebound * math.sin(math.pi * u) * (1.0 - u) ** 2 * 2.5

    def blend(a, b):
        return a + (b - a) * q

    return Pose(blend(origin.x, landing.x), blend(origin.y, landing.y),
                max(0.001, blend(origin.scale, landing.scale)),
                blend(origin.rotation, landing.rotation),
                min(1.0, max(0.0, blend(origin.opacity, landing.opacity))))

def main():
    import argparse
    import subprocess
    from pathlib import Path
    from PIL import Image, ImageOps

    parser = argparse.ArgumentParser(description="Render a transparent QuickTime entrance layer")
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--canvas", nargs=2, type=int, default=(1080, 1920), metavar=("W", "H"))
    parser.add_argument("--width", type=int, required=True, help="Landing width of the asset in pixels")
    parser.add_argument("--center", nargs=2, type=int, required=True, metavar=("X", "Y"))
    parser.add_argument("--preset", choices=["slide", "rise", "pop", "unfold"], default="rise")
    parser.add_argument("--keys", nargs=3, type=int, default=(0, 7, 11),
                        metavar=("START", "CONTACT", "SETTLE"))
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--fps", type=float, default=25)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    start, contact, settle = args.keys
    if not 0 <= start < contact <= settle < args.frames:
        parser.error("Keep the entry and its settling frame inside the clip")
    if min(*args.canvas, args.width, args.fps) <= 0 or args.output.suffix.lower() != ".mov":
        parser.error("Use positive dimensions and a .mov output path")
    with Image.open(args.image) as image:
        sprite = ImageOps.exif_transpose(image).convert("RGBA")
    x, y = args.center
    width, height = args.width, max(1, round(args.width * sprite.height / sprite.width))
    canvas_w, canvas_h = args.canvas
    origins = {"slide": Pose(-width / 2, y, .92, -8), "rise": Pose(x, canvas_h + height / 2, .9, 4),
               "pop": Pose(x, y + height * .15, .16, -10), "unfold": Pose(x, y, .01)}
    landing = Pose(x, y)
    cmd = [args.ffmpeg, "-n", "-loglevel", "error", "-f", "rawvideo", "-pixel_format", "rgba",
           "-video_size", f"{canvas_w}x{canvas_h}", "-framerate", str(args.fps), "-i", "pipe:0",
           "-an", "-c:v", "qtrle", "-pix_fmt", "argb", str(args.output)]
    encode = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for frame in range(args.frames):
            pose = entrance_pose(frame, start, contact, settle, origins[args.preset], landing)
            layer = Image.new("RGBA", args.canvas)
            if pose.opacity > 0:
                w = width if args.preset == "unfold" else max(1, round(width * pose.scale))
                h = max(1, round(height * pose.scale))
                image = sprite.resize((w, h), Image.Resampling.LANCZOS)
                if pose.rotation:
                    image = image.rotate(pose.rotation, Image.Resampling.BICUBIC, expand=True)
                top = y - height / 2 if args.preset == "unfold" else pose.y - image.height / 2
                layer.alpha_composite(image, (round(pose.x - image.width / 2), round(top)))
            encode.stdin.write(layer.tobytes())
    finally:
        encode.stdin.close()
        status = encode.wait()
    if status:
        raise SystemExit(status)


if __name__ == "__main__":
    main()
