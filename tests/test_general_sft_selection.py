import json
import random
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

from gwosc_cw.segments import subtract_segments, resolve_analysis_segments
from gwosc_cw import sfts
from types import SimpleNamespace


class TestSegmentSubtraction(unittest.TestCase):
    def test_half_open_and_unsorted(self):
        self.assertEqual(subtract_segments([(20,30),(0,10),(5,12)],
                                           [(4,6),(22,32),(6,8),(10,20)]),
                         ((0,4),(8,10),(20,22)))
        self.assertEqual(subtract_segments([(0,5)],[(5,7),(-2,0)]),((0,5),))
        self.assertEqual(subtract_segments([(0,5)], [(-1,6)]), ())
        self.assertEqual(subtract_segments([], [(0,5)]), ())
        self.assertEqual(subtract_segments([(0,5)], []), ((0,5),))

    def test_randomized_against_integer_membership(self):
        rng = random.Random(8)
        for _ in range(100):
            left = [tuple(sorted(rng.sample(range(30),2))) for _ in range(8)]
            right = [tuple(sorted(rng.sample(range(30),2))) for _ in range(5)]
            expected = {t for a,b in left for t in range(a,b)} - {
                t for a,b in right for t in range(a,b)}
            actual = {t for a,b in subtract_segments(left,right) for t in range(a,b)}
            self.assertEqual(actual,expected)

    def test_legacy_mask_type(self):
        self.assertEqual(sfts._usable_segments([(0,10)],[(3,4)]),[(0,3),(4,10)])


class TestGeneralPreparation(unittest.TestCase):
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

    def test_modes_and_science_without_off_flag(self):
        def resolve(selection):
            return resolve_analysis_segments("O3a","L1",self.start,self.end,
                    cache_dir=self.cache, offline=True, selection=selection)
        science, on = resolve("hardware_injection")
        _, off = resolve("no_hardware_injection")
        self.assertEqual(on, ((self.start,self.start+1800),
                              (self.start+3600,self.start+7200)))
        self.assertEqual(off, ((self.start+1800,self.start+3600),))
        next(self.cache.glob("*NO_CW_HW_INJ*")).unlink()
        self.assertEqual(resolve("science"),(science,science))
        with self.assertRaises(FileNotFoundError):
            resolve("hardware_injection")
        with self.assertRaises(ValueError):
            resolve("typo")

    def test_general_download_reuses_all_science(self):
        next(self.cache.glob("*NO_CW_HW_INJ*")).unlink()
        self.target.mkdir(parents=True)
        with patch("gwosc_cw.sfts._validate_daily_sfts") as validate:
            result = sfts.prepare_sfts_from_downloads(
                "O3a","L1",self.start,1,outdir=self.out,cache_dir=self.cache,
                offline=True,download_missing=False)
            self.assertEqual(result,[self.target])
            validate.assert_called_once_with(self.target,"L1",
                [self.start+i*1800 for i in range(4)],145.,1.,1800)
            self.download.assert_not_called()

    def test_general_frame_wrapper_and_distinct_default_paths(self):
        with patch("gwosc_cw.sfts.make_sfts_from_frames") as make:
            sfts.prepare_sfts_from_frames("O3a","L1",self.start,1,self.root)
            make.assert_called_once_with("O3a","L1",self.start,1,self.root,selection="science")
        args = ("O3a","L1",self.start,1800,145,1)
        self.assertEqual(sfts._default_outdir(*args,"hardware_injection").parent,
                         Path("hardware_sfts"))
        self.assertEqual(sfts._default_outdir(*args,"science").parent,Path("sfts/science"))
        self.assertEqual(sfts._default_outdir(*args,"no_hardware_injection").parent,
                         Path("sfts/no_hardware_injection"))

    def test_local_frames_and_injection_off(self):
        # Exercise actual selection and generation orchestration, not just the wrapper.
        frames = self.root/"frames"
        frames.mkdir()
        for gps in (self.start-100,self.start+3996):
            (frames/f"L-L1_GWOSC_O3a_4KHZ_R1-{gps}-4096.gwf").touch()
        for selection, expected in (
            ("science", [(self.start,self.start+7200)]),
            ("no_hardware_injection", [(self.start+1800,self.start+3600)]),
        ):
            calls = []
            def fake_make(cache,a,b,*args,**kwargs):
                calls.append((a,b))
                kwargs["sft_write_path"].mkdir(exist_ok=True)
            with patch("gwosc_cw.sfts.make_sfts",side_effect=fake_make), \
                 patch("gwosc_cw.sfts._validate_daily_sfts"):
                sfts.prepare_sfts_from_frames(
                    "O3a","L1",self.start,1,frames, selection=selection,
                    cache_dir=self.cache,outdir=self.out/selection)
            self.assertEqual(calls,expected)
