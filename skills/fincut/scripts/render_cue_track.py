"""Render a stereo effects stem using picture-frame cues and local source audio."""
import argparse
import json
import math
import subprocess
import wave
from pathlib import Path

import numpy as np


def synth(name, rate):
    """Original short materials for an offline cut. Each call is deterministic."""
    rng = np.random.default_rng(1482)
    t = np.arange(round(rate * .54)) / rate
    grains = rng.normal(size=len(t))
    grains = np.convolve(grains, np.ones(3) / 3, "same") - np.convolve(grains, np.ones(15) / 15, "same")
    if name == "paper":
        env = np.exp(-.5 * ((t - .13) / .075) ** 2) * (1 + .45 * np.cos(t * 195 + 4 * np.sin(t * 42)))
        return (env * grains).astype(np.float32)
    if name == "swish":
        env = np.sin(np.pi * np.clip(t / .32, 0, 1)) ** 2
        return (grains * env * (.45 + .55 * t / .32)).astype(np.float32)
    if name not in ("latch", "thump"):
        raise ValueError(f"Unknown built-in material: {name}")
    frequency = 720 if name == "latch" else 125
    sound = np.zeros_like(t)
    for at, gain in ((.02, .65), (.069, 1.0), (.117, .24)):
        dt = np.maximum(0, t - at)
        resonant = np.sin(2 * math.pi * (frequency * dt + 1.1 * (1 - np.exp(-50 * dt))))
        sound += (t >= at) * gain * (resonant * np.exp(-dt * 45) + grains * np.exp(-dt * 115))
    return sound.astype(np.float32)


def material(path, ffmpeg, rate):
    data = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(path), "-vn",
                                    "-ar", str(rate), "-ac", "1", "-f", "f32le", "-"])
    samples = np.frombuffer(data, dtype="<f4")
    if samples.size == 0:
        raise ValueError(f"Empty audio file: {path}")
    return samples


def strongest_attack(samples, rate):
    """Index of the strongest 8 ms energy window, useful for swells and soft hits."""
    width = max(1, round(0.008 * rate))
    power = np.cumsum(np.r_[0.0, samples.astype(np.float64) ** 2])
    if len(samples) <= width:
        return int(np.argmax(np.abs(samples)))
    return int(np.argmax(power[width:] - power[:-width])) + width // 2


def render(plan, folder, output, ffmpeg):
    fps = float(plan["fps"])
    rate = int(plan.get("sample_rate", 48000))
    duration = float(plan["duration"])
    if fps <= 0 or rate < 8000 or duration <= 0:
        raise ValueError("Check fps, sample_rate and duration")
    mix = np.zeros((round(duration * rate), 2), np.float32)
    library = {}
    for cue in plan["events"]:
        key = cue["source"]
        if key not in library:
            location = plan["sources"][key]
            library[key] = (synth(location[6:], rate) if location.startswith("synth:")
                            else material(folder / location, ffmpeg, rate))
        source = library[key]
        start = round(float(cue.get("in", 0)) * rate)
        stop = round(float(cue.get("out", len(source) / rate)) * rate)
        if not 0 <= start < stop <= len(source):
            raise ValueError(f"Invalid source trim for {key}")
        speed = float(cue.get("speed", 1))
        if not 0.25 <= speed <= 4:
            raise ValueError(f"Invalid playback speed for {key}")
        indices = np.arange(0, stop - start, speed)
        clip = np.interp(indices, np.arange(stop - start), source[start:stop]).astype(np.float32)
        fade = min(len(clip) // 2, round(rate * 0.006))
        if fade:
            clip[:fade] *= np.linspace(0, 1, fade)
            clip[-fade:] *= np.linspace(1, 0, fade)
        anchor = cue.get("anchor", "attack")
        if anchor == "attack":
            offset = strongest_attack(clip, rate)
        elif anchor == "start":
            offset = 0
        elif isinstance(anchor, (float, int)) and 0 <= anchor < (stop - start) / rate:
            offset = round(anchor * rate / speed)
        else:
            raise ValueError(f"Invalid anchor for {key}")
        frame = cue["frame"]
        if type(frame) is not int or not 0 <= frame < math.ceil(duration * fps):
            raise ValueError(f"Invalid event frame for {key}")
        begin = round(frame * rate / fps) - offset
        left = max(0, begin)
        right = min(len(mix), begin + len(clip))
        if left >= right:
            raise ValueError(f"Event misses the timeline: {key}")
        pan = float(cue.get("pan", 0))
        db = float(cue["peak_db"])
        if not -1 <= pan <= 1 or not math.isfinite(db) or db > 0:
            raise ValueError(f"Check pan and peak_db for {key}")
        gain = 10 ** (db / 20) / max(1e-8, np.max(np.abs(clip)))
        theta = (pan + 1) * math.pi / 4
        channels = np.array([math.cos(theta), math.sin(theta)], dtype=np.float32)
        mix[left:right] += clip[left - begin:right - begin, None] * channels * gain
    peak = float(np.max(np.abs(mix)))
    if peak > 1:
        raise ValueError(f"Effects bus clips at {20 * math.log10(peak):.1f} dBFS")
    with wave.open(str(output), "wb") as wav:
        wav.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(np.round(mix * 32767).astype("<i2").tobytes())
    return peak


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    peak = render(plan, args.plan.parent, args.output, args.ffmpeg)
    print(f"{len(plan['events'])} cues, stem peak {20*math.log10(max(peak, 1e-12)):.1f} dBFS")


if __name__ == "__main__":
    main()
