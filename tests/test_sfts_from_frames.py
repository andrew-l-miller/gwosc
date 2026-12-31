import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gwosc_cw.sfts import make_sfts_from_frames


class TestSFTsFromFrames(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.frames = self.root/"frames"
        self.cache = self.root/"cache"
        self.output = self.root/"out"
        self.cache.mkdir()
        self.start = 1238770818
        for flag, rows in {
            "H1_DATA": [[self.start, self.start+7200]],
            "H1_NO_CW_HW_INJ": [[self.start+1800, self.start+3600]],
        }.items():
            (self.cache/f"O3a_O3a_4KHZ_R1_{flag}_test.json").write_text(
                json.dumps(dict(run="O3a", detector="H1", flag=flag,
                                dataset="O3a_4KHZ_R1",
                                coverage=[self.start,self.start+86400], segments=rows)))
        self.paths = []
        for i, start in enumerate((self.start-100, self.start+3996)):
            folder = self.frames/str(i)
            folder.mkdir(parents=True)
            path = folder/f"H-H1_GWOSC_O3a_4KHZ_R1-{start}-4096.gwf"
            path.write_bytes(b"mock frame")
            self.paths.append(path)

    def run_generation(self):
        return make_sfts_from_frames("O3a", "H1", self.start, 1, self.frames,
                                     cache_dir=self.cache, outdir=self.output)

    def test_nested_frames_masks_and_resume(self):
        calls = []
        def fake_sfts(cache, a, b, f, band, channel, **kwargs):
            calls.append((a,b,Path(cache).read_text()))
            kwargs["sft_write_path"].mkdir(exist_ok=True)
        with patch("gwosc_cw.sfts.make_sfts", side_effect=fake_sfts), \
                patch("gwosc_cw.sfts._validate_daily_sfts") as validate:
            result = self.run_generation()
            self.assertEqual(len(result), 1)
            self.assertEqual([(a,b) for a,b,_ in calls],
                             [(self.start,self.start+1800), (self.start+3600,self.start+7200)])
            self.assertTrue(all(str(p) in calls[0][2] for p in self.paths))
            self.assertEqual(validate.call_args.args[2],
                             [self.start,self.start+3600,self.start+5400])
            self.run_generation()
            self.assertEqual(len(calls), 2)
        self.assertTrue(all(p.read_bytes() == b"mock frame" for p in self.paths))

    def test_missing_coverage_fails_before_creation(self):
        self.paths[-1].unlink()
        with patch("gwosc_cw.sfts.make_sfts") as make:
            with self.assertRaisesRegex(IOError, "Missing frame coverage"):
                self.run_generation()
            make.assert_not_called()

    def test_failed_validation_does_not_publish_day(self):
        def fake_sfts(*args, **kwargs):
            kwargs["sft_write_path"].mkdir(exist_ok=True)
        with patch("gwosc_cw.sfts.make_sfts", side_effect=fake_sfts), \
                patch("gwosc_cw.sfts._validate_daily_sfts", side_effect=ValueError("bad")):
            with self.assertRaisesRegex(ValueError, "bad"):
                self.run_generation()
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertTrue(all(p.is_file() for p in self.paths))


if __name__ == "__main__":
    unittest.main()
