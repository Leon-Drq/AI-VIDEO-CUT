"""Compare the inside of a circular presenter window to mapped source frames."""
import argparse
import csv
import math
from collections import Counter
from pathlib import Path

import cv2
import numpy as np


class Frames:
    def __init__(self, path):
        self.reader = cv2.VideoCapture(str(path))
        if not self.reader.isOpened():
            raise ValueError(f"Cannot open {path}")
        self.previous = -1
        self.image = None

    def get(self, number):
        if number < 0:
            raise ValueError(f"Negative frame index {number}")
        if number == self.previous:
            return self.image
        if number != self.previous + 1:
            if not self.reader.set(cv2.CAP_PROP_POS_FRAMES, number):
                raise ValueError(f"Cannot seek to frame {number}")
        ok, self.image = self.reader.read()
        if not ok:
            raise ValueError(f"Cannot read frame {number}")
        self.previous = number
        return self.image


def square(frame, x, y, size):
    h, w = frame.shape[:2]
    if size < 16 or min(x, y) < 0 or x + size > w or y + size > h:
        raise ValueError(f"Invalid square {(x, y, size)} in {w}x{h} frame")
    return frame[y:y + size, x:x + size]


def compare(source, window):
    size = window.shape[0]
    expected = cv2.resize(source, (size, size), interpolation=cv2.INTER_AREA)
    # Exclude antialiasing and the optional border from photometric measurements.
    y, x = np.ogrid[:size, :size]
    center = (size - 1) / 2
    inside = (x - center)**2 + (y - center)**2 <= (size * .42)**2
    a = cv2.cvtColor(expected, cv2.COLOR_BGR2GRAY)[inside].astype(np.float32)
    b = cv2.cvtColor(window, cv2.COLOR_BGR2GRAY)[inside].astype(np.float32)
    mae = float(np.mean(np.abs(a - b)))
    a -= a.mean()
    b -= b.mean()
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    similarity = float(np.dot(a, b) / norm) if norm else 0.0
    return mae, similarity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("master", "source", "mapping"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--max-mae", type=float, default=12.0)
    parser.add_argument("--min-correlation", type=float, default=.94)
    args = parser.parse_args()
    if not math.isfinite(args.max_mae) or args.max_mae < 0 or not -1 <= args.min_correlation <= 1:
        parser.error("Invalid quality thresholds")
    master = Frames(args.master)
    source = Frames(args.source)
    totals = Counter()
    worst_error, lowest_similarity = 0., 1.
    failures = []
    previous = -1
    try:
        with args.mapping.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                index, original, cx, cy, cw, x, y, diameter = (
                    int(row[k]) for k in ("output_frame", "source_frame", "crop_x", "crop_y",
                                           "crop_size", "window_x", "window_y", "diameter")
                )
                if index <= previous:
                    raise ValueError("Output frames must be strictly increasing")
                previous = index
                roi = square(master.get(index), x, y, diameter)
                crop = square(source.get(original), cx, cy, cw)
                error, similarity = compare(crop, roi)
                totals["frames"] += 1
                worst_error = max(worst_error, error)
                lowest_similarity = min(lowest_similarity, similarity)
                if error > args.max_mae or similarity < args.min_correlation:
                    totals["failed"] += 1
                    if len(failures) < 10:
                        failures.append(index)
    finally:
        master.reader.release()
        source.reader.release()
    if not totals["frames"]:
        raise ValueError("Mapping contains no frames")
    print(f"frames={totals['frames']} failed={totals['failed']} "
          f"max_mae={worst_error:.2f} min_correlation={lowest_similarity:.4f} "
          f"first_failed_frames={failures}")
    return int(totals["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
