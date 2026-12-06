"""Enlarge a region from its original position while the surrounding page stays visible."""
import argparse
import math
from pathlib import Path

import cv2
import numpy as np


def _box(rect, width, height):
    x, y, w, h = rect
    if min(x, y) < 0 or min(w, h) <= 0 or x+w > width or y+h > height:
        raise ValueError(f"Rectangle {rect} falls outside {width}x{height}")
    return x, y, w, h


def focus_region(page, source, target, progress, dim=0.48):
    """Both rectangles are (x, y, width, height) in the supplied frame's pixel space."""
    if page.ndim != 3 or page.shape[2] != 3 or page.dtype != np.uint8:
        raise ValueError("Expected a uint8 BGR frame")
    if not math.isfinite(progress) or not 0 <= dim <= 1:
        raise ValueError("Invalid motion progress or dimming")
    height, width = page.shape[:2]
    sx, sy, sw, sh = _box(source, width, height)
    tx, ty, tw, th = _box(target, width, height)
    u = max(0., min(1., progress))
    if u == 0:
        return page.copy()
    u = u*u*(3-2*u)
    scale = min(tw/sw, th/sh)
    final_w, final_h = max(1, round(sw*scale)), max(1, round(sh*scale))
    final_x = tx+(tw-final_w)//2
    final_y = ty+(th-final_h)//2
    w = max(1, round(sw+(final_w-sw)*u))
    h = max(1, round(sh+(final_h-sh)*u))
    x = min(width-w, round(sx+(final_x-sx)*u))
    y = min(height-h, round(sy+(final_y-sy)*u))
    # The enlarged layer and the background are always taken from this very frame.
    result = cv2.convertScaleAbs(page, alpha=1-dim*u)
    region = page[sy:sy+sh, sx:sx+sw]
    enlarged = cv2.resize(region, (w,h), interpolation=cv2.INTER_CUBIC if w>sw else cv2.INTER_AREA)
    result[y:y+h,x:x+w] = enlarged
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("page", type=Path)
    parser.add_argument("output", type=Path, help="New PNG contact sheet: source, moving, settled")
    parser.add_argument("--source", nargs=4, required=True, type=int, metavar=("X","Y","W","H"))
    parser.add_argument("--target", nargs=4, required=True, type=int, metavar=("X","Y","W","H"))
    args = parser.parse_args()
    try:
        page = cv2.imdecode(np.fromfile(str(args.page), np.uint8), cv2.IMREAD_COLOR)
        if page is None:
            raise ValueError("Cannot decode the input page")
        frames = [focus_region(page, args.source, args.target, u) for u in (0,.5,1)]
        ok, data = cv2.imencode(".png", np.hstack(frames))
        if not ok:
            raise ValueError("Cannot encode the contact sheet")
        with args.output.open("xb") as f:
            f.write(data.tobytes())
    except (OSError, ValueError, cv2.error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
