"""Render a frame-spotted cue sheet to a stereo WAV stem. Requires NumPy and FFmpeg."""
import argparse
import json
import math
import subprocess
import tempfile
import wave
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np


def seconds_to_samples(seconds, rate):
    return round(seconds * rate)


def render(plan_path, output, ffmpeg):
    if output.suffix.lower() != ".wav" or output.resolve() == plan_path.resolve():
        raise ValueError("Choose a WAV output distinct from the project plan")
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    rate = int(plan.get("sample_rate", 48000))
    fps = Fraction(str(plan["fps"]))
    frames = plan["frames"]
    if rate < 8000 or fps <= 0 or not isinstance(frames, int) or frames <= 0:
        raise ValueError("Expected a positive frame count, frame rate and audio rate")
    length = seconds_to_samples(frames / fps, rate)
    stem = np.zeros((length, 2), dtype=np.float32)

    @lru_cache(maxsize=8)
    def samples(file):
        raw = subprocess.check_output([
            ffmpeg, "-v", "error", "-i", str(file), "-map", "0:a:0", "-ac", "1",
            "-ar", str(rate), "-f", "f32le", "-",
        ])
        return np.frombuffer(raw, dtype="<f4")

    for index, cue in enumerate(plan["cues"], start=1):
        try:
            asset = (plan_path.parent / cue["file"]).resolve()
            if asset == output.resolve():
                raise ValueError("Output would overwrite a cue source")
            src = samples(asset)
            start, anchor, end = [
                seconds_to_samples(float(cue[key]) / 1000, rate)
                for key in ("in_ms", "anchor_ms", "out_ms")
            ]
            frame = cue["frame"]
            if not isinstance(frame, int) or not 0 <= frame < frames:
                raise ValueError("Visual frame outside the timeline")
            if not 0 <= start <= anchor < end <= len(src):
                raise ValueError("Source anchor or trim outside the decoded audio")
            pos = seconds_to_samples(frame / fps, rate) - (anchor - start)
            snd = src[start:end].copy()
            pan = float(cue.get("pan", 0))
            peak_db = float(cue["peak_dbfs"])
            if not -1 <= pan <= 1 or not math.isfinite(peak_db) or peak_db > 0:
                raise ValueError("Invalid pan or target peak")
            fades = [seconds_to_samples(float(cue.get(k, default)) / 1000, rate)
                     for k, default in (("fade_in_ms", 3), ("fade_out_ms", 18))]
            if min(fades) < 0 or sum(fades) > len(snd):
                raise ValueError("Fades exceed the cue duration")
            a, b = fades
            if a:
                snd[:a] *= np.linspace(0, 1, a)
            if b:
                snd[-b:] *= np.linspace(1, 0, b)
            amp = float(np.max(np.abs(snd)))
            if not math.isfinite(amp) or amp < 1e-8:
                raise ValueError("Empty or non-finite cue")
            snd *= 10 ** (peak_db / 20) / amp
            left = max(0, -pos)
            right = min(len(snd), length - pos)
            angle = (pan + 1) * math.pi / 4
            for channel, gain in enumerate((math.cos(angle), math.sin(angle))):
                stem[pos+left:pos+right, channel] += snd[left:right] * gain
        except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as exc:
            raise ValueError(f"Cue {index} ({cue.get('action', '')}): {exc}") from exc

    peak = float(np.max(np.abs(stem)))
    if peak >= 1:
        raise ValueError("Summed stem clips. Lower the levels of overlapping cues")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        temp = Path(work) / "foley.wav"
        with wave.open(str(temp), "wb") as dest:
            dest.setparams((2, 3, rate, 0, "NONE", "not compressed"))
            for start in range(0, length, rate):
                block = np.rint(stem[start:start+rate] * 8388607).astype("<i4")
                dest.writeframesraw(block.view(np.uint8).reshape(-1, 4)[:, :3].copy().tobytes())
        temp.replace(output)
    return len(plan["cues"]), length, peak


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("plan", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--ffmpeg", default="ffmpeg")
    args = cli.parse_args()
    if args.output.resolve() == args.plan.resolve():
        cli.error("Plan and output need distinct paths")
    count, total, maximum = render(args.plan, args.output, args.ffmpeg)
    print(f"{count} cues, {total} stereo samples, peak {maximum:.4f}")
