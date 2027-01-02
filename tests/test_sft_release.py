import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from gwosc_cw.sft_release import create_sft_release, prepare_sfts_from_release, _unpack


class TestSFTRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gps = 1238166018
        self.cache = self.root/"cache"
        self.cache.mkdir()
        self.out = self.root/"original"
        self.day = self.out/f"{self.gps}-{self.gps+86400}"
        self.day.mkdir(parents=True)
        (self.day/"frame.sft").write_bytes(b"test SFT")
        # 1800 seconds of usable time on day one; day two is empty.
        for flag, segments in {"DATA": [[self.gps,self.gps+3600]],
                               "NO_CW_HW_INJ": [[self.gps+1800,self.gps+3600]]}.items():
            (self.cache/f"O3a_O3a_4KHZ_R1_L1_{flag}_test.json").write_text(
                json.dumps(dict(run="O3a", detector="L1", dataset="O3a_4KHZ_R1",
                                flag="L1_"+flag, coverage=[self.gps,self.gps+172800],
                                segments=segments)))
        self.validate = patch("gwosc_cw.sfts._validate_daily_sfts").start()
        self.addCleanup(patch.stopall)
        self.archive = self.root/"release.zip"
        self.target = self.root/"installed"
        self.target_cache = self.root/"installed_cache"
        self.args = dict(run="O3a", detector="L1", gps_start=self.gps, n_days=2,
                         selection="hardware_injection")

    def package(self, **kwargs):
        return create_sft_release(self.archive, **self.args,
                                  cache_dir=self.cache,outdir=self.out, **kwargs)

    def install(self, **kwargs):
        settings = dict(self.args)
        settings.update(kwargs)
        return prepare_sfts_from_release(**settings, release_url=self.archive,
                                         outdir=self.target, cache_dir=self.target_cache)

    def test_create_install_and_reuse(self):
        (self.day/"unrelated.gwf").write_bytes(b"not archive data")
        self.package(expected_count=1)
        with ZipFile(self.archive) as z:
            self.assertEqual(len(z.namelist()),4)
            self.assertFalse(any(n.endswith(".gwf") for n in z.namelist()))
            self.assertEqual(json.loads(z.read("manifest.json"))["n_sfts"],1)
        science, usable, dirs = self.install(n_days=1)
        self.assertEqual(usable, ((self.gps,self.gps+1800),))
        self.assertEqual(science, ((self.gps,self.gps+3600),))
        self.assertEqual(len(dirs),1)
        self.assertEqual((dirs[0]/"frame.sft").read_bytes(),b"test SFT")
        self.validate.assert_any_call(dirs[0],"L1",[self.gps],145.0,1.0,1800)
        with patch("gwosc_cw.sft_release._fetch",side_effect=AssertionError("download")):
            self.assertEqual(self.install(n_days=1)[2],dirs)

    def test_invalid_archive_checksum(self):
        self.package()
        with self.archive.open("ab") as f:
            f.write(b"tampered")
        with self.assertRaisesRegex(ValueError,"SHA256"):
            self.install()
        self.assertFalse(self.target.exists())

    def test_incompatible_release(self):
        self.package()
        with self.assertRaisesRegex(ValueError,"detector"):
            self.install(detector="H1")
        self.assertFalse(self.target.exists())

    def test_refuse_conflicting_day(self):
        self.package()
        day = self.target/self.day.name
        day.mkdir(parents=True)
        (day/"frame.sft").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError,"differs"):
            self.install()
        self.assertEqual((day/"frame.sft").read_bytes(),b"other")

    def test_bad_count_and_traversal(self):
        with self.assertRaisesRegex(ValueError,"Expected 99"):
            self.package(expected_count=99)
        self.assertFalse(self.archive.exists())
        with ZipFile(self.archive,"w") as z:
            z.writestr("../escape.sft",b"bad")
        with self.assertRaisesRegex(ValueError,"Unexpected"):
            _unpack(self.archive,self.root/"staging")
        self.assertFalse((self.root/"escape.sft").exists())
