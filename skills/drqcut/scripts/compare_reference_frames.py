"""Map each displayed edit frame to a spoken anchor in a reference video.

Requires NumPy, ffmpeg and ffprobe. CSV measurements help locate visual changes
for review. They do not measure the semantic correctness of a shot.
"""
import argparse
import csv
import json
import subprocess
from pathlib import Path

import numpy as np


WIDTH = 54
HEIGHT = 96
FRAME_BYTES = WIDTH * HEIGHT * 3
REGIONS = ("middle_dark_fraction", "top_change", "middle_change", "bottom_change")


def load_anchors(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        fields = ("edit_seconds", "reference_seconds")
        if not all(field in (reader.fieldnames or []) for field in fields):
            raise ValueError("Missing CSV columns: edit_seconds, reference_seconds")
        anchors = np.array([[float(row[field]) for field in fields] for row in reader])
    if len(anchors) < 2 or not np.isfinite(anchors).all():
        raise ValueError("Provide at least two pairs of finite timestamps")
    if np.any(anchors < 0) or np.any(np.diff(anchors, axis=0) <= 0):
        raise ValueError("Both timestamp columns must be nonnegative and strictly increasing")
    return anchors


def display_times(path, ffprobe):
    cmd = [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
           "frame=best_effort_timestamp_time", "-of", "json", str(path)]
    frames = json.loads(subprocess.check_output(cmd))["frames"]
    times = np.array([float(frame["best_effort_timestamp_time"]) for frame in frames])
    if len(times) < 2 or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError(f"Need at least two ordered display timestamps in {path}")
    return times - times[0]


def measure_frames(path, ffmpeg, count):
    cmd = [ffmpeg, "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf",
           f"scale={WIDTH}:{HEIGHT}:flags=area", "-fps_mode", "passthrough",
           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    measures = np.empty((count, len(REGIONS)), dtype=np.float32)
    previous = None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as process:
        try:
            for i in range(count):
                raw = process.stdout.read(FRAME_BYTES)
                if len(raw) != FRAME_BYTES:
                    raise ValueError(f"{path}: incomplete frame {i}")
                current = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3).astype(np.int16)
                dark = (current[20:75].max(axis=2) < 48).mean()
                change = np.abs(current - (previous if previous is not None else current)).mean(axis=(1, 2))
                measures[i] = (dark, change[:20].mean(), change[20:75].mean(), change[75:].mean())
                previous = current
            if process.stdout.read(1):
                raise ValueError(f"{path}: more decoded frames than display timestamps")
        except BaseException:
            process.terminate()
            raise
        finally:
            process.stdout.close()
        if process.wait():
            raise RuntimeError(f"ffmpeg could not decode {path}")
    return measures


def compare(args):
    anchors = load_anchors(args.anchors)
    ref_time = display_times(args.reference, args.ffprobe)
    edit_time = display_times(args.edit, args.ffprobe)
    if anchors[0, 0] > edit_time[0] or anchors[-1, 0] < edit_time[-1]:
        raise ValueError("Spoken anchors must cover the edit, including its first and last frames")
    mapped = np.interp(edit_time, anchors[:, 0], anchors[:, 1])
    last_interval = ref_time[-1] - ref_time[-2]
    if mapped.max() >= ref_time[-1] + last_interval + 0.001:
        raise ValueError("An edit frame maps past the end of the reference")
    ref_indices = np.searchsorted(ref_time, mapped, side="right") - 1
    ref_stats = measure_frames(args.reference, args.ffmpeg, len(ref_time))
    edit_stats = measure_frames(args.edit, args.ffmpeg, len(edit_time))
    with args.out.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["edit_frame", "edit_pts", "reference_frame", "reference_pts"] +
                        [f"{side}_{key}" for side in ("edit", "ref") for key in REGIONS])
        for i, j in enumerate(ref_indices):
            writer.writerow([i, edit_time[i], j, ref_time[j]] +
                            [round(float(x), 4) for x in (*edit_stats[i], *ref_stats[j])])
    print(json.dumps({"reference_frames_decoded": len(ref_time), "edit_frames_compared": len(edit_time)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("edit", type=Path)
    parser.add_argument("anchors", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    try:
        compare(args)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
