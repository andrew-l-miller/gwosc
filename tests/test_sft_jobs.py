import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gwosc_cw.jobs import prepare_sft_jobs


class TestDailySFTJobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.launcher = self.root/"gwosc-cw"
        which = patch("gwosc_cw.jobs.shutil.which", return_value=str(self.launcher))
        which.start()
        self.addCleanup(which.stop)
        self.frames = self.root/"O3a"/"H1"
        self.frames.mkdir(parents=True)
        self.cache = self.root/"cache"
        self.cache.mkdir()
        self.out = self.root/"out"
        self.start = 1238770818
        self.end = self.start+4*86400
        self.job = self.root/"jobs"
        d = 86400
        for flag, rows in {
            "H1_DATA": [[self.start,self.start+7200],
                        [self.start+d,self.start+d+1800],
                        [self.start+2*d,self.start+2*d+3600],
                        [self.start+3*d,self.start+3*d+1800]],
            "H1_NO_CW_HW_INJ": [[self.start+1800,self.start+3600],
                                [self.start+d,self.start+d+1800]],
        }.items():
            p = self.cache/f"O3a_O3a_4KHZ_R1_{flag}_{self.start}_{self.end}.json"
            p.write_text(json.dumps(dict(run="O3a", detector="H1", flag=flag,
                                         dataset="O3a_4KHZ_R1",
                                         coverage=[self.start,self.end], segments=rows)))

    def prepare(self, **kwargs):
        return prepare_sft_jobs(
            "O3a", "H1", self.start, 4,
            frame_dir=str(self.root)+"/{run}/{ifo}", cache_dir=self.cache,
            outdir=self.out, job_dir=self.job,
            accounting_group="test.group", accounting_user="test.user", **kwargs)

    def test_plans_pending_days_only_and_snapshots_flags(self):
        existing = self.out/f"{self.start+2*86400}-{self.start+3*86400}"
        existing.mkdir(parents=True)
        with patch("gwosc_cw.jobs._validate_daily_sfts") as validate, \
                patch("gwosc_cw.jobs.subprocess.run") as submit:
            sub = self.prepare(request_memory=3500, request_disk=900, batch_name="test_batch")
            submit.assert_not_called()
        self.assertEqual(validate.call_args.args[0], existing)
        self.assertEqual(validate.call_args.args[2], [self.start+2*86400,self.start+2*86400+1800])
        self.assertEqual((self.job/"days.txt").read_text(),
                         f"{self.start} 3\n{self.start+3*86400} 1\n")
        for source in self.cache.iterdir():
            self.assertEqual((self.job/"segments"/source.name).read_bytes(), source.read_bytes())
        text = sub.read_text()
        for expected in (
            '+accounting_group = "test.group"', "accounting_group_user = test.user",
            "batch_name = test_batch", "request_memory = 3500MB", "request_disk = 900MB",
            f"--frame-dir {self.frames}", f"--outdir {self.out}",
            f"--cache-dir {self.job/'segments'}", "--gps-start $(gps) --days 1",
            f"executable = {self.launcher}", "arguments = make-sfts O3a H1",
            "queue gps, expected from", "should_transfer_files = NO",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("--online-segments", text)
        self.assertNotIn("-m gwosc_cw.cli", text)

    def test_submit_is_explicit_and_can_limit_to_one_job(self):
        with patch("gwosc_cw.jobs.subprocess.run") as submit:
            sub = self.prepare(max_jobs=1, submit=True)
        submit.assert_called_once_with(["condor_submit",str(sub)], check=True, cwd=self.job)
        self.assertEqual((self.job/"days.txt").read_text(), f"{self.start} 3\n")

    def test_unknown_cache_fails_before_submission(self):
        next(self.cache.glob("*NO_CW*")).unlink()
        with patch("gwosc_cw.jobs.subprocess.run") as submit:
            with self.assertRaises(FileNotFoundError):
                self.prepare(submit=True)
        submit.assert_not_called()
        self.assertFalse(self.job.exists())

    def test_missing_launcher_fails_before_submission(self):
        with patch("gwosc_cw.jobs.shutil.which", return_value=None), \
                patch("gwosc_cw.jobs.subprocess.run") as submit:
            with self.assertRaisesRegex(FileNotFoundError, "gwosc-cw is not on PATH"):
                self.prepare(submit=True)
        submit.assert_not_called()
        self.assertFalse(self.job.exists())

    def test_invalid_existing_day_fails(self):
        (self.out/f"{self.start}-{self.start+86400}").mkdir(parents=True)
        with patch("gwosc_cw.jobs._validate_daily_sfts", side_effect=ValueError("invalid")):
            with self.assertRaisesRegex(ValueError, "invalid"):
                self.prepare()
        self.assertFalse(self.job.exists())


if __name__ == "__main__":
    unittest.main()
