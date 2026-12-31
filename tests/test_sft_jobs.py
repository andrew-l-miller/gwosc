import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock, call

from gwosc_cw.jobs import prepare_sft_jobs


class TestDailySFTJobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"CONDOR_SHARE": ""})
        env.start()
        self.addCleanup(env.stop)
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
            sub = self.prepare(request_cpus=2, request_memory=3500, request_disk=900, batch_name="test_batch")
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
            "batch_name = test_batch", "request_cpus = 2", "request_memory = 3500MB", "request_disk = 900MB",
            f"--frame-dir {self.frames}", f"--outdir {self.out}",
            f"--cache-dir {self.job/'segments'}", "--gps-start $(gps) --days 1",
            f"executable = {self.launcher}", "arguments = make-sfts O3a H1",
            "queue gps, expected from", "should_transfer_files = NO",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("--online-segments", text)
        self.assertNotIn("-m gwosc_cw.cli", text)

    def test_submit_is_explicit_and_can_limit_to_one_job(self):
        with patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout="[]")) as submit:
            sub = self.prepare(max_jobs=1, submit=True)
        self.assertEqual(submit.call_count, 2)
        self.assertEqual(submit.call_args, call(["condor_submit",str(sub)], check=True, cwd=self.job))
        self.assertNotIn("request_disk =", sub.read_text())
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
                patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout="[]")) as submit:
            with self.assertRaisesRegex(FileNotFoundError, "gwosc-cw is not on PATH"):
                self.prepare(submit=True)
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(submit.call_args.args[0][0], "condor_q")
        self.assertFalse(self.job.exists())

    def job_ad(self, start, status=1, outdir=None, old=False):
        args = f"make-sfts O3a H1 --gps-start {start} --days 1 --outdir {outdir or self.out}"
        return {"Args" if old else "Arguments":
                ("-m gwosc_cw.cli " if old else "") + args,
                "JobStatus": status, "ClusterId": 123, "ProcId": 0}

    def test_skips_existing_queue_and_reuses_cnaf_settings(self):
        ads = [
            self.job_ad(self.start, old=True),
            self.job_ad(self.start+2*86400, status=2),
            self.job_ad(self.start+3*86400, status=1, outdir=self.root/"other"),
            self.job_ad(self.start+3*86400, status=3),
        ]
        with patch.dict(os.environ, {"CONDOR_SHARE": "virgo"}), \
                patch("gwosc_cw.jobs.subprocess.run",
                      return_value=Mock(stdout=json.dumps(ads))) as run:
            sub = self.prepare(submit=True, schedd="test-schedd", max_jobs=1)
        self.assertEqual((self.job/"days.txt").read_text(), f"{self.start+3*86400} 1\n")
        self.assertIn("primary_unix_group = virgo", sub.read_text())
        self.assertEqual(run.call_args_list[0].args[0][:3],
                         ["condor_q", "-name", "test-schedd"])
        self.assertEqual(run.call_args, call(
            ["condor_submit", "-name", "test-schedd", "-spool", str(sub)],
            check=True, cwd=self.job))

    def test_all_days_already_queued_including_held_jobs(self):
        ads = [self.job_ad(self.start, status=5),
               self.job_ad(self.start+2*86400, status=2),
               self.job_ad(self.start+3*86400)]
        with patch("gwosc_cw.jobs.subprocess.run",
                   return_value=Mock(stdout=json.dumps(ads))) as run:
            self.assertIsNone(self.prepare(submit=True))
        self.assertEqual(run.call_count, 1)
        self.assertFalse(self.job.exists())

    def test_prepare_only_can_check_queue_without_submitting(self):
        with patch("gwosc_cw.jobs.subprocess.run",
                   return_value=Mock(stdout=json.dumps([self.job_ad(self.start)]))) as run:
            sub = self.prepare(check_queue=True, primary_unix_group="other")
        self.assertEqual(run.call_count, 1)
        self.assertIn("primary_unix_group = other", sub.read_text())
        self.assertNotIn(str(self.start)+" ", (self.job/"days.txt").read_text())

    def test_override_group_and_spool(self):
        with patch.dict(os.environ, {"CONDOR_SHARE": "virgo"}), \
                patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout="[]")) as run:
            sub = self.prepare(submit=True, primary_unix_group="other", spool=False)
        self.assertIn("primary_unix_group = other", sub.read_text())
        self.assertEqual(run.call_args, call(["condor_submit", str(sub)], check=True, cwd=self.job))

    def test_queue_failure_does_not_submit(self):
        for failure in (subprocess.CalledProcessError(1, ["condor_q"]), OSError("not installed")):
            with patch("gwosc_cw.jobs.subprocess.run", side_effect=failure) as run:
                with self.assertRaisesRegex(RuntimeError, "Cannot check HTCondor queue"):
                    self.prepare(submit=True)
            self.assertEqual(run.call_count, 1)
            self.assertFalse(self.job.exists())
        with patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout="not JSON")) as run:
            with self.assertRaisesRegex(RuntimeError, "Cannot check HTCondor queue"):
                self.prepare(submit=True)
        self.assertEqual(run.call_count, 1)
        self.assertFalse(self.job.exists())

    def test_cli_forwards_resource_and_site_options(self):
        from gwosc_cw.cli import main
        with patch("gwosc_cw.jobs.prepare_sft_jobs") as prepare:
            main(["submit-sfts", "O3a", "H1", "--gps-start", str(self.start),
                  "--accounting-group", "group", "--accounting-user", "user",
                  "--request-cpus", "3", "--request-memory", "2000",
                  "--request-disk", "500", "--primary-unix-group", "virgo",
                  "--spool", "--schedd", "scheduler", "--check-queue"])
        kwargs = prepare.call_args.kwargs
        self.assertEqual((kwargs["request_cpus"], kwargs["request_memory"],
                          kwargs["request_disk"]), (3, 2000, 500))
        self.assertEqual(kwargs["primary_unix_group"], "virgo")
        self.assertTrue(kwargs["spool"])
        self.assertEqual(kwargs["schedd"], "scheduler")
        self.assertTrue(kwargs["check_queue"])
        self.assertFalse(kwargs["submit"])

    def test_invalid_existing_day_fails(self):
        (self.out/f"{self.start}-{self.start+86400}").mkdir(parents=True)
        with patch("gwosc_cw.jobs._validate_daily_sfts", side_effect=ValueError("invalid")):
            with self.assertRaisesRegex(ValueError, "invalid"):
                self.prepare()
        self.assertFalse(self.job.exists())


if __name__ == "__main__":
    unittest.main()
