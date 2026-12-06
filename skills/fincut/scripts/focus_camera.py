"""Perspective camera for a vertical, screen-oriented stage. Units are layout pixels.
The track key format is (time, horizontal focus, vertical focus, distance, yaw, pitch).
Angles are in degrees. Positive stage z points toward the viewer.
"""
import math
from bisect import bisect_right

def sample_track(keys, t):
    if not keys or any(len(key) != 6 or not all(math.isfinite(v) for v in key) for key in keys):
        raise ValueError("Each camera key needs six finite numbers.")
    if any(key[3] <= 0 for key in keys) or any(b[0] <= a[0] for a, b in zip(keys, keys[1:])):
        raise ValueError("Use positive distances and strictly increasing key times.")
    if not math.isfinite(t):
        raise ValueError("Sample time must be finite.")
    i = bisect_right([key[0] for key in keys], t)
    if i == 0 or i == len(keys):
        return tuple(keys[max(0, i - 1)][1:])
    a, b = keys[i - 1], keys[i]
    u = (t - a[0]) / (b[0] - a[0])
    u = u * u * (3 - 2 * u)
    return tuple(x + (y - x) * u for x, y in zip(a[1:], b[1:]))

class StageCamera:
    def __init__(self, width, height, pose, focal, center_y=.5):
        self.cx, self.cy = width * .5, height * center_y
        self.x, self.y, self.distance, yaw, pitch = pose
        self.focal = focal
        if min(width, height, focal, self.distance) <= 0:
            raise ValueError("Dimensions, focal length and distance must be positive.")
        yaw, pitch = math.radians(yaw), math.radians(pitch)
        self.sx, self.cxrot = math.sin(yaw), math.cos(yaw)
        self.sy, self.cyrot = math.sin(pitch), math.cos(pitch)

    def project(self, x, y, z=0):
        dx, dy = x - self.x, y - self.y
        horizontal = dx * self.cxrot - z * self.sx
        depth = dx * self.sx + z * self.cxrot
        vertical = dy * self.cyrot - depth * self.sy
        distance = self.distance - (dy * self.sy + depth * self.cyrot)
        if distance <= 1:
            raise ValueError("Geometry crosses the camera near plane.")
        return (self.cx + self.focal * horizontal / distance,
                self.cy + self.focal * vertical / distance)


def render_preview(spec, folder, output, ffmpeg):
    """Render a camera move from flat local artwork, back to front."""
    import subprocess
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import cv2
    import numpy as np
    from PIL import Image, ImageColor

    width, height = spec.get("size", [720, 1280])
    fps = float(spec["fps"])
    duration = float(spec["duration"])
    if any(type(value) is not int or value < 2 or value % 2 for value in (width, height)):
        raise ValueError("Use positive, even integer dimensions for yuv420p.")
    if not 0 < fps <= 240 or not math.isfinite(duration) or duration <= 0:
        raise ValueError("Use a positive finite duration and a frame rate up to 240.")
    background = ImageColor.getrgb(spec.get("background", "#17191b"))
    keys = spec["camera"]
    loaded = []
    for layer in spec["layers"]:
        with Image.open(folder / layer["image"]) as image:
            rgba = np.asarray(image.convert("RGBA"), dtype=np.float32) / 255
        if min(rgba.shape[:2]) < 2:
            raise ValueError("Layer artwork must span at least two pixels per axis.")
        rgba[:, :, :3] *= rgba[:, :, 3:4]
        x, y, z = layer["center"]
        w, h = layer["size"]
        if min(w, h) <= 0:
            raise ValueError("Layer dimensions must be positive.")
        corners = [(x-w/2, y-h/2, z), (x+w/2, y-h/2, z),
                   (x+w/2, y+h/2, z), (x-w/2, y+h/2, z)]
        ih, iw = rgba.shape[:2]
        source = np.float32([[0, 0], [iw-1, 0], [iw-1, ih-1], [0, ih-1]])
        first, last = layer.get("visible", [0, duration])
        if not 0 <= first < last <= duration:
            raise ValueError("Visible intervals must fall within the shot.")
        loaded.append((first, last, corners, source, rgba))

    # Keep the previous output intact if an image, camera pose or encoder fails.
    with TemporaryDirectory(dir=output.parent) as scratch:
        temp = Path(scratch) / "camera.mp4"
        command = [ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "-s", f"{width}x{height}", "-r", str(fps), "-i", "-", "-an",
                   "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp)]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
            try:
                for frame in range(math.ceil(duration * fps - 1e-9)):
                    t = frame / fps
                    cam = StageCamera(width, height, sample_track(keys, t),
                                      spec["focal"], spec.get("center_y", .5))
                    canvas = np.empty((height, width, 3), np.float32)
                    canvas[:] = np.asarray(background[:3]) / 255
                    for first, last, corners, source, rgba in loaded:
                        if not first <= t < last:
                            continue
                        points = np.float32([cam.project(*pt) for pt in corners])
                        left, top = np.maximum(np.floor(points.min(0)).astype(int) - 1, 0)
                        right, bottom = np.minimum(np.ceil(points.max(0)).astype(int) + 2, [width, height])
                        if left >= right or top >= bottom:
                            continue
                        transform = cv2.getPerspectiveTransform(source, points - np.float32([left, top]))
                        warped = cv2.warpPerspective(rgba, transform, (right-left, bottom-top))
                        region = canvas[top:bottom, left:right]
                        region *= 1 - warped[:, :, 3:4]
                        region += warped[:, :, :3]
                    encoder.stdin.write(np.uint8(np.clip(canvas, 0, 1) * 255 + .5).tobytes())
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("FFmpeg did not complete the camera preview.")
        temp.replace(output)


def main():
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Render a perspective move across local artwork.")
    parser.add_argument("shot", type=Path, help="UTF-8 JSON shot plan")
    parser.add_argument("output", type=Path, help="H.264 MP4 output")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".mp4":
        parser.error("Use an .mp4 output path.")
    spec = json.loads(args.shot.read_text(encoding="utf-8-sig"))
    render_preview(spec, args.shot.parent, args.output, args.ffmpeg)


if __name__ == "__main__":
    main()
