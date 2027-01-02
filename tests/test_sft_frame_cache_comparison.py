import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

import numpy as np

from make_sfts.compare_frame_caches import frame_lists, compare_frame_caches


class TestFrameCacheSelection(unittest.TestCase):
    def test_stretch_keeps_boundary_frames_and_excludes_unrelated_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = []
            for gps in (10000, 14096, 18192, 22288, 26384):
                path = root/f"L-L1_GWOSC_O3a_4KHZ_R1-{gps}-4096.gwf"
                path.touch()
                paths.append(path)
            broad, narrow = frame_lists(root, "O3a", "L1", 10000, 15000, 22288)
            self.assertEqual(broad, paths)
            self.assertEqual(narrow, paths[1:3])  # end exactly on a frame boundary
            with self.assertRaisesRegex(IOError, "Missing frame coverage"):
                paths[2].unlink()
                frame_lists(root, "O3a", "L1", 10000, 15000, 22288)

    def test_rejects_vacuous_test_and_outside_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root/"L-L1_GWOSC_O3a_4KHZ_R1-10000-4096.gwf").touch()
            with self.assertRaisesRegex(ValueError, "identical"):
                frame_lists(root, "O3a", "L1", 10000, 10000, 11800)
            with self.assertRaisesRegex(ValueError, "within"):
                frame_lists(root, "O3a", "L1", 10000, 9999, 11799)

    def test_comparison_rejects_changed_coefficients(self):
        # Exercise the comparison logic, not LALSuite's actual FFT algorithm.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for gps in (10000, 14096, 18192):
                (root/f"L-L1_GWOSC_O3a_4KHZ_R1-{gps}-4096.gwf").touch()

            def run_comparison(change):
                calls = []
                def fake_make(cache, start, end, freq, band, channel, **kwargs):
                    calls.append((Path(cache).read_text(), start, end, freq, band, channel, kwargs))
                def load(pattern, *_):
                    offset = change if "/stretch/" in pattern else 0
                    sft = SimpleNamespace(epoch=15000, name="L1", deltaF=1/1800, f0=145,
                                          data=SimpleNamespace(data=np.full(1800, 1+offset+1j)))
                    return SimpleNamespace(length=1, data=[SimpleNamespace(length=1, data=[sft])])
                lal = SimpleNamespace(SFTdataFind=lambda pattern, _: pattern, LoadMultiSFTs=load)
                with patch.dict(sys.modules, {"lalpulsar": lal}), \
                        patch("make_sfts.compare_frame_caches.make_sfts", side_effect=fake_make):
                    compare_frame_caches(root, "O3a", "L1", 10000, 15000, 16800)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][1:6], calls[1][1:6])
                self.assertEqual(len(calls[0][0].splitlines()), 3)
                self.assertEqual(len(calls[1][0].splitlines()), 1)

            run_comparison(0)
            with self.assertRaises(AssertionError):
                run_comparison(1)
