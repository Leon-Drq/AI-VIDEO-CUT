"""Locate picture changes and audio transients in one spoken phrase.
Times in the report are seconds on the input media clock. Candidates require review.
"""
import argparse
import json
import math
import subprocess
from pathlib import Path

import numpy as np


def cluster_peaks(scores, indices, distance):
    """Keep the strongest local event inside each short run."""
    peaks = []
    previous = None
    for i in indices:
        i = int(i)
        if previous is None or i - previous > distance:
            peaks.append(i)
        elif scores[i] > scores[peaks[-1]]:
            peaks[-1] = i
        previous = i
    return peaks


def picture_changes(frames, fps, area, threshold):
    left, top, right, bottom = area
    block = frames[:, int(top * 144):math.ceil(bottom * 144),
                   int(left * 96):math.ceil(right * 96)]
    scores = np.zeros(len(frames))
    for i in range(1, len(frames)):
        scores[i] = np.abs(block[i].astype(np.int16) - block[i-1]).mean() / 255
    candidates = scores >= threshold
    # A single white flash often creates two boundaries with the same shot on either side.
    for i in range(1, len(frames) - 1):
        if candidates[i] and candidates[i + 1]:
            return_change = np.abs(block[i-1].astype(np.int16) - block[i+1]).mean() / 255
            if return_change < threshold * .45:
                candidates[i:i+2] = False
    peaks = cluster_peaks(scores, np.flatnonzero(candidates), max(1, round(.08 * fps)))
    return [i / fps for i in peaks]


def transients(stereo, rate):
    if len(stereo) < 512:
        return "insufficient audio", []
    mid = (stereo[:, 0] + stereo[:, 1]) * .5
    side = (stereo[:, 0] - stereo[:, 1]) * .5
    side_ok = np.mean(side**2) > max(1e-10, np.mean(mid**2) * .003)
    signal = side if side_ok else mid
    mode = "stereo difference" if side_ok else "full mix"
    window, hop = 512, 160
    slices = np.lib.stride_tricks.sliding_window_view(signal, window)[::hop]
    spectrum = np.abs(np.fft.rfft(slices * np.hanning(window)))
    spectrum = np.log1p(spectrum[:, 2:220])
    flux = np.maximum(0, np.diff(spectrum, axis=0, prepend=spectrum[:1])).mean(axis=1)
    local = np.zeros(len(flux), dtype=bool)
    for i in range(1, len(flux) - 1):
        baseline = np.median(flux[max(0, i-16):i+17])
        local[i] = (flux[i] >= flux[i-1] and flux[i] > flux[i+1]
                    and flux[i] > max(.003, baseline * 2.6))
    peaks = cluster_peaks(flux, np.flatnonzero(local), 7)
    return mode, [(p * hop + window / 2) / rate for p in peaks]


def audit(media, start, end, fps, area, threshold, ffmpeg, ffprobe):
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        raise ValueError("Use finite start and end times in ascending order.")
    if not (1 <= fps <= 120 and 0 < threshold < 1):
        raise ValueError("Check the analysis frame rate and threshold.")
    left, top, right, bottom = area
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("Region must be a nonempty normalized rectangle.")
    meta = json.loads(subprocess.check_output(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration",
         "-of", "json", str(media)]))
    streams = meta["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"), None)
    if video is None:
        raise ValueError("A video stream is required.")
    duration = video.get("duration", "N/A")
    if duration == "N/A":
        duration = meta["format"]["duration"]
    if end > float(duration) + .001:
        raise ValueError("The review interval extends beyond the video.")
    base = [ffmpeg, "-v", "error", "-ss", str(start), "-i", str(media), "-t", str(end - start)]
    raw = subprocess.check_output(base + ["-map", "0:v:0", "-an", "-vf", f"fps={fps},scale=96:144",
                                          "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 144, 96, 3)
    if not len(frames):
        raise ValueError("Interval is shorter than one analysis frame.")
    changes = picture_changes(frames, fps, area, threshold)
    mode, events = "no audio stream", []
    if any(s["codec_type"] == "audio" for s in streams):
        data = subprocess.check_output(base + ["-map", "0:a:0", "-vn", "-ar", "16000",
                                              "-ac", "2", "-f", "f32le", "-"])
        mode, events = transients(np.frombuffer(data, "<f4").reshape(-1, 2), 16000)
    return {
        "start": start, "end": end, "analysis_fps": fps, "region": area,
        "picture_change_threshold": threshold, "audio_analysis": mode,
        "picture_candidates_s": [round(start+t, 3) for t in changes],
        "audio_candidates_s": [round(start+t, 3) for t in events],
        "picture_gaps_including_edges_s": [round(b-a, 3) for a, b in
                                            zip([0, *changes], [*changes, end-start])],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("start", type=float)
    parser.add_argument("end", type=float)
    parser.add_argument("--fps", type=float, default=30, help="Sampling rate on the analysis grid.")
    parser.add_argument("--region", type=float, nargs=4, default=[.08, .22, .92, .72],
                        metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    parser.add_argument("--threshold", type=float, default=.105)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = audit(args.media, args.start, args.end, args.fps, args.region,
                   args.threshold, args.ffmpeg, args.ffprobe)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        if args.output.resolve() == args.media.resolve():
            parser.error("Choose a different file for the JSON report.")
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
