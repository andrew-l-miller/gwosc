import json
import os
import subprocess
import tempfile
import shutil
import sys
from zipfile import ZipFile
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
        self.assertNotIn("HAS_CVMFS_", text)
        self.assertNotIn("requirements =", text)
        self.assertNotIn("max_retries =", text)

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

    def test_distributed_submit_and_source_snapshot(self):
        with patch.dict(os.environ, {"CONDOR_SHARE": "virgo"}), \
                patch("gwosc_cw.jobs.shutil.which", return_value=None), \
                patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout="[]")) as run:
            sub = self.prepare(backend="distributed", max_jobs=1, submit=True)
        self.assertEqual(run.call_args, call(["condor_submit", str(sub)], check=True, cwd=self.job))
        day = f"{self.start}-{self.start+86400}"
        self.assertEqual((self.job/"days.txt").read_text(), f"{self.start} 3 {day}\n")
        text = sub.read_text()
        for line in (
            "accounting_group = test.group", "should_transfer_files = YES",
            "when_to_transfer_output = ON_SUCCESS", "success_exit_code = 0",
            "transfer_output_files = $(day)", f"initialdir = {self.out}",
            f"transfer_input_files = {self.job/'source.zip'},{self.job/'segments'}",
            'igwn-py312-20261216', f'+GWOSCSFTOutputDir = "{self.out}"',
            "+GWOSCSFTGPS = $(gps)", "request_disk = 1000MB",
            "queue gps, expected, day from",
        ):
            self.assertIn(line, text)
        requirements = [line for line in text.splitlines() if line.startswith("requirements =")]
        self.assertEqual(requirements, [
            "requirements = (TARGET.HAS_CVMFS_gwosc_osgstorage_org =?= true)"
            " && (TARGET.HAS_CVMFS_software_igwn_org =?= true)"
        ])
        self.assertNotIn("max_retries =", text)  # preserve site default
        for line in ("getenv", "primary_unix_group", "--online-segments"):
            self.assertNotIn(line, text)
        with ZipFile(self.job/"source.zip") as archive:
            names = archive.namelist()
            for module in ("gwosc_cw/cli.py", "gwosc_cw/sfts.py",
                           "make_sfts/utils.py", "create_sfdbs/read_sfdb.py"):
                self.assertIn(module, names)
            self.assertTrue(all(name.endswith(".py") for name in names))
        for source in self.cache.iterdir():
            self.assertEqual((self.job/"segments"/source.name).read_bytes(), source.read_bytes())

    def test_distributed_site_filters_and_explicit_retries(self):
        sub = self.prepare(backend="distributed", include_sites="NIKHEF, pic",
                           exclude_sites="IN2P3, RAL", max_retries=0)
        text = sub.read_text()
        requirements = [line for line in text.splitlines() if line.startswith("requirements =")]
        self.assertEqual(requirements, [
            'requirements = (TARGET.HAS_CVMFS_gwosc_osgstorage_org =?= true)'
            ' && (TARGET.HAS_CVMFS_software_igwn_org =?= true)'
            ' && isString(TARGET.GLIDEIN_Site) && (TARGET.GLIDEIN_Site =!= "")'
            ' && (stringListIMember(TARGET.GLIDEIN_Site, "NIKHEF,PIC", ",") =?= true)'
            ' && (stringListIMember(TARGET.GLIDEIN_Site, "IN2P3,RAL", ",") =?= false)'
        ])
        self.assertIn("max_retries = 0\n", text)
        self.assertIn("success_exit_code = 0", text)
        self.assertIn("when_to_transfer_output = ON_SUCCESS", text)

    def test_exclude_only_and_nonzero_retries(self):
        sub = self.prepare(backend="distributed", exclude_sites="IN2P3", max_retries=3)
        text = sub.read_text()
        self.assertIn('stringListIMember(TARGET.GLIDEIN_Site, "IN2P3", ",") =?= false', text)
        self.assertNotIn('stringListIMember(TARGET.GLIDEIN_Site, "IN2P3", ",") =?= true', text)
        self.assertIn("max_retries = 3\n", text)

    def test_invalid_site_filters_and_retries_fail_before_submission(self):
        invalid = [
            {"include_sites": "IN2P3", "exclude_sites": "in2p3"},
            {"exclude_sites": 'IN2P3") || true'},
            {"include_sites": "PIC,"},
            {"exclude_sites": ""},
            {"max_retries": -1},
            {"max_retries": 1.5},
            {"max_retries": True},
        ]
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs), patch("gwosc_cw.jobs.subprocess.run") as run:
                with self.assertRaises(ValueError):
                    self.prepare(backend="distributed", submit=True, **kwargs)
                run.assert_not_called()
                self.assertFalse(self.job.exists())

    def test_shared_rejects_distributed_only_options(self):
        for kwargs in ({"include_sites": "PIC"}, {"exclude_sites": "IN2P3"}, {"max_retries": 0}):
            with self.subTest(kwargs=kwargs), patch("gwosc_cw.jobs.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "require the distributed backend"):
                    self.prepare(submit=True, **kwargs)
                run.assert_not_called()
                self.assertFalse(self.job.exists())

    def test_distributed_frame_path_need_not_exist_on_submit_host(self):
        self.frames.rmdir()
        sub = self.prepare(backend="distributed", max_jobs=1)
        self.assertIn(str(self.frames), sub.read_text())

    @unittest.skipUnless(shutil.which("bash"), "requires bash")
    def test_distributed_worker_rejects_bad_frame_directory(self):
        self.prepare(backend="distributed", max_jobs=1)
        scratch = self.root/"worker"
        scratch.mkdir()
        regular_file = self.root/"not-a-directory"
        regular_file.touch()
        # No source archive or Conda setup is needed: the worker must fail
        # before starting either of them if the frame path is unusable.
        for path in (self.root/"missing", regular_file):
            with self.subTest(path=path):
                result = subprocess.run(
                    ["bash", str(self.job/"run_sfts.sh"), "O3a", "H1",
                     str(self.start), "3", f"{self.start}-{self.start+86400}",
                     str(path), "1800", "145", "1", "igwn-py312-20261216"],
                    cwd=scratch, env=dict(os.environ, _CONDOR_SCRATCH_DIR=str(scratch)),
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"Frame directory: {path}", result.stdout)
                self.assertIn(f"ERROR: Frame directory is missing or inaccessible on this worker: {path}",
                              result.stderr)
                self.assertNotIn("Activating IGWN environment", result.stdout)
                self.assertFalse(any(scratch.iterdir()))

    def test_distributed_queued_days_and_partial_transfer(self):
        day = self.out/f"{self.start}-{self.start+86400}"
        day.mkdir(parents=True)
        existing = self.out/f"{self.start+2*86400}-{self.start+3*86400}"
        existing.mkdir()
        ads = [
            {"GWOSCSFTOutputDir": str(self.out), "GWOSCSFTGPS": self.start,
             "JobStatus": 5, "ClusterId": 1, "ProcId": 0},
            {"GWOSCSFTOutputDir": str(self.out), "GWOSCSFTGPS": self.start+3*86400,
             "JobStatus": 3},
        ]
        with patch("gwosc_cw.jobs._validate_daily_sfts") as validate, \
                patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout=json.dumps(ads))):
            self.prepare(backend="distributed", check_queue=True,
                         exclude_sites="IN2P3", max_retries=1)
        self.assertEqual(validate.call_args.args[0], existing)
        self.assertEqual(validate.call_count, 1)
        start = self.start+3*86400
        self.assertEqual((self.job/"days.txt").read_text(), f"{start} 1 {start}-{start+86400}\n")

    def test_distributed_rejects_cnaf_settings_and_unpinned_environment(self):
        for kwargs in ({"spool": True}, {"primary_unix_group": "virgo"},
                       {"igwn_env": "igwn"}):
            with self.assertRaises(ValueError):
                self.prepare(backend="distributed", **kwargs)
            self.assertFalse(self.job.exists())

    def test_distributed_queue_metadata_fails_closed(self):
        ads = [{"GWOSCSFTOutputDir": str(self.out), "JobStatus": 1}]
        with patch("gwosc_cw.jobs.subprocess.run", return_value=Mock(stdout=json.dumps(ads))):
            with self.assertRaisesRegex(RuntimeError, "Cannot identify queued distributed"):
                self.prepare(backend="distributed", submit=True)
        self.assertFalse(self.job.exists())

    def test_distributed_cli_forwards_backend(self):
        from gwosc_cw.cli import main
        with patch("gwosc_cw.jobs.prepare_sft_jobs") as prepare:
            main(["submit-sfts", "O3a", "L1", "--gps-start", str(self.start),
                  "--accounting-group", "group", "--accounting-user", "user",
                  "--backend", "distributed", "--igwn-env", "igwn-py312-20261216",
                  "--include-sites", "NIKHEF,PIC", "--exclude-sites", "IN2P3",
                  "--max-retries", "0"])
        self.assertEqual(prepare.call_args.kwargs["backend"], "distributed")
        self.assertEqual(prepare.call_args.kwargs["igwn_env"], "igwn-py312-20261216")
        self.assertEqual(prepare.call_args.kwargs["include_sites"], "NIKHEF,PIC")
        self.assertEqual(prepare.call_args.kwargs["exclude_sites"], "IN2P3")
        self.assertEqual(prepare.call_args.kwargs["max_retries"], 0)

    @unittest.skipUnless(shutil.which("bash"), "requires bash")
    def test_transferred_worker_runs_offline_with_mock_lal(self):
        # Simulate Condor input transfer to a clean scratch directory. Replace
        # only CVMFS activation and LAL binaries/bindings with lightweight fakes.
        self.prepare(backend="distributed", max_jobs=1)
        scratch = self.root/"worker"
        scratch.mkdir()
        shutil.copytree(self.job/"segments", scratch/"segments")
        shutil.copy2(self.job/"source.zip", scratch/"source.zip")
        for start in (self.start-100, self.start+3996):
            (self.frames/f"H-H1_GWOSC_O3a_4KHZ_R1-{start}-4096.gwf").write_bytes(b"frame")
        fake_bin = self.root/"bin"
        fake_bin.mkdir()
        exe = fake_bin/"lalpulsar_MakeSFTs"
        exe.write_text(f"#!{sys.executable}\n" + """
import sys
from pathlib import Path
args = sys.argv
def get(flag):
    return args[args.index(flag)+1]
start, end = int(get("--gps-start-time")), int(get("--gps-end-time"))
for gps in range(start, end, int(get("--sft-duration"))):
    (Path(get("--sft-write-path")) / f"{gps}.sft").write_text(str(gps))
""")
        exe.chmod(0o755)
        fake_conda = self.root/"conda.sh"
        fake_conda.write_text('conda() { :; }\n')
        worker = (self.job/"run_sfts.sh").read_text().replace(
            "/cvmfs/software.igwn.org/conda/etc/profile.d/conda.sh", str(fake_conda))
        (scratch/"run_sfts.sh").write_text(worker)
        with ZipFile(scratch/"source.zip", "a") as archive:
            archive.writestr("lalpulsar.py", """
from glob import glob
from pathlib import Path
from types import SimpleNamespace as NS
import numpy as np
import os
import sys
assert os.environ.get("PYTHONUNBUFFERED") == "1"
assert sys.stdout.write_through
def SFTdataFind(pattern, constraints):
    files = sorted(glob(pattern))
    return NS(length=len(files), files=files)
def LoadMultiSFTs(catalog, lo, hi):
    rows = [NS(name="H1", epoch=float(Path(f).read_text()), deltaF=1/1800,
               f0=145, data=NS(data=np.ones(1800, dtype=complex)))
            for f in catalog.files]
    return NS(length=1, data=[NS(length=len(rows), data=rows)])
""")
        env = dict(os.environ, PATH=str(fake_bin)+os.pathsep+str(Path(sys.executable).parent)
                   +os.pathsep+os.environ["PATH"], _CONDOR_SCRATCH_DIR=str(scratch))
        day = f"{self.start}-{self.start+86400}"
        # Bypass this test class's which() mock to find bash on the real PATH.
        args = ["bash", str(scratch/"run_sfts.sh"), "O3a", "H1", str(self.start), "3",
                day, str(self.frames), "1800", "145", "1", "igwn-py312-20261216"]
        result = subprocess.run(args, cwd=scratch, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        for message in ("Frame directory:", "Activating IGWN environment:",
                        "Unpacking transferred Python source", "Starting SFT generation",
                        "Validated output for transfer"):
            self.assertIn(message, result.stdout)
        self.assertEqual(len(list((scratch/day).glob("*.sft"))), 3)
        self.assertFalse((self.out/day).exists())  # no shared filesystem writes
        # A different expected count must fail instead of claiming success.
        args[5] = "4"
        failed = subprocess.run(args, cwd=scratch, env=env, capture_output=True, text=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Expected 4 SFTs, got 3", failed.stderr)

    def test_invalid_existing_day_fails(self):
        (self.out/f"{self.start}-{self.start+86400}").mkdir(parents=True)
        with patch("gwosc_cw.jobs._validate_daily_sfts", side_effect=ValueError("invalid")):
            with self.assertRaisesRegex(ValueError, "invalid"):
                self.prepare()
        self.assertFalse(self.job.exists())


if __name__ == "__main__":
    unittest.main()
