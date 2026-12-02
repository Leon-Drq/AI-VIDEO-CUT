"""Render a short stereo coin collision cue as a 48 kHz PCM WAV."""
import argparse
import math
import random
import sys
import wave
from array import array


RATE = 48000


def render(path, hits, peak_db, seed):
    rng = random.Random(seed)
    tail = 0.34
    length = math.ceil((max(hits) + tail) * RATE)
    channels = [array("f", [0]) * length for _ in range(2)]
    for index, hit in enumerate(hits):
        # Several inharmonic modes decay at different rates as the coin settles.
        pitch = rng.uniform(0.89, 1.13)
        pan = rng.uniform(-0.50, 0.50)
        gain = 1.0 if index == 0 else rng.uniform(0.48, 0.84)
        left, right = math.sqrt((1 - pan) / 2), math.sqrt((1 + pan) / 2)
        modes = [(f * pitch, amp, decay) for f, amp, decay in
                 [(1660, .50, .068), (2637, 1.0, .085), (4170, .44, .055),
                  (5888, .28, .036), (7415, .12, .021)]]
        for tap, strength in [(0, gain), (rng.uniform(.023, .041), gain * .28)]:
            start = round((hit + tap) * RATE)
            count = min(round(.28 * RATE), length - start)
            for n in range(count):
                t = n / RATE
                ring = sum(a * math.sin(math.tau * f * t) * math.exp(-t / d)
                           for f, a, d in modes)
                attack = min(1.0, t / .0012)
                metal = ring * attack + .42 * rng.uniform(-1, 1) * math.exp(-t / .0023)
                channels[0][start + n] += strength * left * metal
                channels[1][start + n] += strength * right * metal
    peak = max(max(map(abs, channel)) for channel in channels)
    scale = 32767 * 10 ** (peak_db / 20) / peak
    stereo = array("h", (round(sample * scale) for pair in zip(*channels) for sample in pair))
    if sys.byteorder != "little":
        stereo.byteswap()
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(stereo.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("--hits", nargs="+", type=float, default=[0, .075, .23],
                        help="Collision times in seconds from the start of the cue")
    parser.add_argument("--peak-db", type=float, default=-16)
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args()
    if any(not math.isfinite(t) or t < 0 for t in args.hits):
        parser.error("hit times must be finite and nonnegative")
    if not math.isfinite(args.peak_db) or not -80 <= args.peak_db <= 0:
        parser.error("--peak-db must be between -80 and 0")
    render(args.output, args.hits, args.peak_db, args.seed)


if __name__ == "__main__":
    main()
