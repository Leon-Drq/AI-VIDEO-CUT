"""Regression cases for claim changes, reveals, and an encoded effects fixture."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
from check_editorial import audit


class EditorialReviewTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads((SKILL / "references/review-example.json").read_text(encoding="utf-8"))

    def test_reference_example(self):
        self.assertEqual(audit(self.plan)["findings"], [])

    def test_stale_total_and_uncovered_tail(self):
        self.plan["evidence"] = self.plan["evidence"][:1]
        self.plan["evidence"][0]["end"] = 5.2
        mismatch, missing = audit(self.plan)["findings"]
        self.assertEqual(mismatch["span"], [4, 5.2])
        self.assertEqual(set(mismatch["differences"]), {"subject", "value"})
        self.assertEqual(missing["span"], [5.2, 6])

    def test_denominator_source_and_comparison_lanes(self):
        plate = self.plan["evidence"][0]
        plate["scope"]["base"] = "会员订单"
        plate["source"] = ""
        other_lane = deepcopy(plate)
        other_lane.update(lane="other", end=6)
        self.plan["evidence"].append(other_lane)
        mismatch, missing = audit(self.plan)["findings"]
        self.assertEqual(mismatch["differences"]["base"], [None, "会员订单"])
        self.assertEqual(missing["issue"], "missing_source")

    def test_timing_boundary(self):
        self.plan["reveals"] = [dict(name="answer", anchor=2, visible=1.92, tolerance_frames=2)]
        self.assertEqual(audit(self.plan)["findings"], [])
        self.plan["reveals"][0]["visible"] = 1.88
        self.assertEqual(audit(self.plan)["findings"][0]["delta_frames"], -3)

    def test_invalid_input(self):
        for bad in [dict(fps=True), dict(duration=1), dict(unknown="typo")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audit(dict(self.plan, **bad))
        with self.assertRaises(ValueError):
            audit(dict(duration=12, fps=25))

    def test_misspelled_window(self):
        self.plan["reveals"][0]["impact_widow"] = [3, 5]
        with self.assertRaisesRegex(ValueError, "impact_widow"):
            audit(self.plan)

    def test_isolated_stereo_impact(self):
        ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("FFmpeg required for the audio fixture")
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "single-hit.wav"
            lossless = wav.with_suffix(".flac")
            rate = 48000
            raw = bytearray(rate * 4)
            struct.pack_into("<hh", raw, int(.32 * rate) * 4, 8000, -8000)
            with wave.open(str(wav), "wb") as stream:
                stream.setparams((2, 2, rate, 0, "NONE", "not compressed"))
                stream.writeframes(raw)
            subprocess.run([ffmpeg, "-v", "error", "-i", str(wav), str(lossless)], check=True)
            reveal = dict(name="contact", anchor=.52, visible=.52, impact_window=[.1, .8])
            plan = dict(duration=1, fps=25, reveals=[reveal])
            finding, = audit(plan, lossless, ffmpeg)["findings"]
            self.assertEqual(finding["event"], "impact")
            self.assertAlmostEqual(finding["delta_s"], -.2, places=4)
            reveal.update(anchor=.32, visible=.32)
            self.assertEqual(audit(plan, lossless, ffmpeg)["findings"], [])
            reveal.update(impact_window=[.5, .9])
            self.assertEqual(audit(plan, lossless, ffmpeg)["findings"][0]["issue"], "silent_impact_window")
            reveal.update(impact_window=[.5, 1.5])
            with self.assertRaises(ValueError):
                audit(dict(plan, duration=2), lossless, ffmpeg)


if __name__ == "__main__":
    unittest.main()
