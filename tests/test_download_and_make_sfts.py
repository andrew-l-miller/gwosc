import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
import sys

from gwosc_cw.sfts import download_and_make_sfts, resolve_hardware_injection_segments


class TestDownloadAndMakeSFTs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.start = 1238166018
        self.end = self.start + 86400
        self.cache = self.root/"cache"
        self.cache.mkdir()
        self.out = self.root/"out"
        self.target = self.out/f"{self.start}-{self.end}"
        self.raw = self.out/".raw_frames"/self.target.name
        # No network or requests dependency in these orchestration tests.
        self.download = Mock()
        fake_download = patch.dict(sys.modules, {
            "gwosc_cw.download": SimpleNamespace(download_gwf=self.download)
        })
        fake_download.start()
        self.addCleanup(fake_download.stop)
        for flag, rows in {
            "L1_DATA": [[self.start, self.start+7200]],
            "L1_NO_CW_HW_INJ": [[self.start+1800, self.start+3600]],
        }.items():
            (self.cache/f"O3a_O3a_4KHZ_R1_{flag}_test.json").write_text(
                json.dumps(dict(run="O3a", detector="L1", flag=flag,
                                dataset="O3a_4KHZ_R1",
                                coverage=[self.start,self.end], segments=rows)))

    def prepare(self, **kwargs):
        return download_and_make_sfts("O3a", "L1", self.start, 1,
                                      cache_dir=self.cache, outdir=self.out,
                                      offline=True, **kwargs)

    def test_public_masks_and_reuse(self):
        science, usable = resolve_hardware_injection_segments(
            "O3a", "L1", self.start, self.end, cache_dir=self.cache, offline=True)
        self.assertEqual(list(science), [(self.start, self.start+7200)])
        self.assertEqual(usable, [(self.start,self.start+1800),
                                  (self.start+3600,self.start+7200)])
        self.target.mkdir(parents=True)
        # An unrelated completed day outside the requested range is ignored.
        (self.out/f"{self.end}-{self.end+86400}").mkdir()
        with patch("gwosc_cw.sfts._validate_daily_sfts") as validate:
            self.assertEqual(self.prepare(download_missing=False), [self.target])
            validate.assert_called_once_with(
                self.target, "L1", [self.start,self.start+3600,self.start+5400],
                145.0, 1.0, 1800)
            self.download.assert_not_called()

    def test_download_and_validation_before_cleanup(self):
        def fake_download(dataset, detector, directory, start, end):
            self.assertEqual((dataset, detector, start, end),
                             ("O3a_4KHZ_R1","L1",self.start,self.end))
            directory.mkdir(parents=True)
            for gps in (start-100, start+3996):
                (directory/f"L-L1_GWOSC_O3a_4KHZ_R1-{gps}-4096.gwf").write_bytes(b"frame")

        calls = []
        def fake_make(cache, a, b, *args, **kwargs):
            calls.append((a,b))
            kwargs["sft_write_path"].mkdir(exist_ok=True)
        self.download.side_effect = fake_download
        with patch("gwosc_cw.sfts.make_sfts", side_effect=fake_make), \
                patch("gwosc_cw.sfts._validate_daily_sfts") as validate:
            self.assertEqual(self.prepare(), [self.target])
            self.assertEqual(calls, [(self.start,self.start+1800),
                                     (self.start+3600,self.start+7200)])
            validate.assert_called_once()
        self.assertTrue(self.target.is_dir())
        self.assertFalse(self.raw.exists())

    def test_failed_validation_retains_raw_frames(self):
        self.raw.mkdir(parents=True)
        for gps in (self.start-100, self.start+3996):
            (self.raw/f"L-L1_GWOSC_O3a_4KHZ_R1-{gps}-4096.gwf").write_bytes(b"frame")
        def fake_make(*args, **kwargs):
            kwargs["sft_write_path"].mkdir(exist_ok=True)
        with patch("gwosc_cw.sfts.make_sfts", side_effect=fake_make), \
                patch("gwosc_cw.sfts._validate_daily_sfts", side_effect=ValueError("bad")):
            with self.assertRaisesRegex(ValueError, "bad"):
                self.prepare()
        self.assertFalse(self.target.exists())
        self.assertEqual(len(list(self.raw.glob("*.gwf"))), 2)

    def test_missing_day_never_downloads_when_disabled(self):
        with self.assertRaisesRegex(FileNotFoundError, "Missing SFT day"):
            self.prepare(download_missing=False)
        self.download.assert_not_called()
