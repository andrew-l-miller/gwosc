"""Prepare independent daily SFT jobs for a shared-filesystem HTCondor pool."""
from pathlib import Path
from tempfile import mkdtemp
import json
import os
import re
import shlex
import shutil
import subprocess

import numpy as np

from .segments import resolve_segments
from .sfts import _usable_segments, _daily_stretches, _validate_daily_sfts

CVMFS_FRAME_DIR = "/cvmfs/gwosc.osgstorage.org/gwdata/{run}/strain.4k/frame.v1/{detector}"


def _token(value):
    """Reject paths/values requiring Condor escaping rather than misparse them."""
    value = str(value)
    if not re.fullmatch(r"[A-Za-z0-9_./:@=+,-]+", value):
        raise ValueError(f"Unsupported characters in HTCondor argument: {value!r}")
    return value


def _condor_command(command, schedd):
    return [command, "-name", schedd] if schedd else [command]


def _queued_days(outdir, schedd=None):
    """Find outstanding jobs that would write to this output directory.

    Inspect the actual worker arguments, including those of older submit files,
    instead of matching batch names (which can change between submissions).
    Held jobs also count as outstanding until removed or released.
    """
    cmd = _condor_command("condor_q", schedd) + [
        "-json", "-attributes", "Args,Arguments,Iwd,JobStatus,ClusterId,ProcId"
    ]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
        ads = json.loads(result.stdout or "[]")
        if not isinstance(ads, list) or not all(isinstance(ad, dict) for ad in ads):
            raise ValueError("Expected a JSON list of job ads")
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise RuntimeError("Cannot check HTCondor queue; not preparing duplicate jobs") from exc

    queued = {}
    for ad in ads:
        if ad.get("JobStatus") == 3:  # Removed job
            continue
        raw = ad.get("Args") or ad.get("Arguments") or ""
        # Our commands use simple, whitespace-free argument tokens.
        if "make-sfts" not in raw:
            continue
        try:
            args = shlex.split(raw)
            if "make-sfts" not in args:
                continue
            target = Path(args[args.index("--outdir")+1])
            if not target.is_absolute():
                target = Path(ad["Iwd"]) / target
            if target.resolve() != outdir:
                continue
            gps = int(args[args.index("--gps-start")+1])
            days = int(args[args.index("--days")+1])
            if days <= 0:
                raise ValueError("Non-positive day count")
        except (ValueError, IndexError, KeyError, TypeError) as exc:
            raise RuntimeError("Cannot identify queued SFT job from its arguments") from exc
        jobid = f"{ad.get('ClusterId', '?')}.{ad.get('ProcId', '?')}"
        for start in range(gps, gps + days*86400, 86400):
            queued[start] = jobid
    return queued


def prepare_sft_jobs(run, detector, gps_start, n_days, *,
                     frame_dir=CVMFS_FRAME_DIR, cache_dir="segments/.gwosc-cache",
                     outdir=None, job_dir=None, start_freq=145.0, band=1.0,
                     sft_duration=1800, accounting_group, accounting_user,
                     request_cpus=1, request_memory=4000, request_disk=None,
                     primary_unix_group=None, spool=None, schedd=None, check_queue=False,
                     batch_name=None, max_jobs=None, online_segments=False, submit=False):
    """Plan one job per usable day, using the same mask and FFT grid as make-sfts.

    The planner resolves the public flags once, snapshots them in the job
    directory and validates existing days. Workers use this snapshot offline.
    Paths and Python environment must be visible from worker nodes.
    Never submit unless explicitly requested.
    """
    if detector not in ("H1", "L1") or not re.fullmatch(r"O[0-9]+[a-z]?", run):
        raise ValueError("Expected an observing run such as O3a and H1 or L1")
    if min(n_days, sft_duration, band, request_cpus, request_memory) <= 0 or (
            request_disk is not None and request_disk <= 0):
        raise ValueError("Days, duration, band and resource requests must be positive")
    if not all(np.isfinite(v) and np.isclose(v*sft_duration, round(v*sft_duration),
                                           rtol=0, atol=1e-8)
               for v in (start_freq, band)):
        raise ValueError("Start frequency and band must align with the SFT bins")
    frame_dir = Path(str(frame_dir).format(run=run, detector=detector, ifo=detector)).expanduser().resolve()
    if not frame_dir.is_dir():
        raise FileNotFoundError(frame_dir)
    day = 86400
    end = gps_start + n_days*day
    label = f"{run}_{detector}_{gps_start}_{sft_duration}s_{start_freq:g}Hz_{band:g}Hz"
    outdir = Path(outdir or Path("hardware_sfts")/label).expanduser().resolve()
    cache_dir = Path(cache_dir).expanduser().resolve()
    batch_name = batch_name or f"{label}_{n_days}d"
    for value in (frame_dir, outdir, cache_dir, batch_name, accounting_group,
                  accounting_user, Path.cwd()):
        _token(value)

    # CNAF's htc shell alias adds these options, but subprocess does not
    # expand aliases. Respect the active module and explicit overrides.
    share = os.environ.get("CONDOR_SHARE")
    primary_unix_group = primary_unix_group or share
    if spool is None:
        spool = bool(share)
    if primary_unix_group:
        _token(primary_unix_group)
    if schedd:
        _token(schedd)
    if max_jobs is not None and max_jobs <= 0:
        raise ValueError("max_jobs must be positive")

    def mask(flag):
        return resolve_segments(run, detector, gps_start, end, flag=flag,
                                dataset=f"{run}_4KHZ_R1", cache_dir=cache_dir,
                                public_only=True, offline=not online_segments)

    science, off = mask("DATA"), mask("NO_CW_HW_INJ")
    usable = _usable_segments(science.segments, off.segments)
    pending = []
    queued = _queued_days(outdir, schedd) if submit or check_queue else {}
    empty = completed = outstanding = 0
    for start in range(gps_start, end, day):
        stop = start + day
        stretches = _daily_stretches(usable, start, stop, sft_duration)
        expected = [t for a,b in stretches for t in range(a,b,sft_duration)]
        if not expected:
            empty += 1
            continue
        target = outdir / f"{start}-{stop}"
        if target.exists():
            _validate_daily_sfts(target, detector, expected, start_freq, band, sft_duration)
            completed += 1
            continue
        if start in queued:
            print(f"Skipping {start}-{stop}: already in queue ({queued[start]})", flush=True)
            outstanding += 1
            continue
        pending.append((start, len(expected)))
    print(f"{len(pending)} pending days, {completed} verified days, {empty} empty days; "
          f"{outstanding} queued days; {sum(n for _,n in pending)} SFTs to create", flush=True)
    if not pending:
        return None
    if max_jobs is not None:
        pending = pending[:max_jobs]
        print(f"Preparing {len(pending)} jobs (limit {max_jobs})", flush=True)

    # Use the small installed CLI launcher rather than the Python binary:
    # some pools reject large executable files even on shared filesystems.
    launcher = shutil.which("gwosc-cw")
    if launcher is None:
        raise FileNotFoundError("gwosc-cw is not on PATH; activate the installed environment")
    launcher = _token(Path(launcher).absolute())

    if job_dir is None:
        base = Path("sft_jobs").resolve()
        _token(base)
        base.mkdir(exist_ok=True)
        job_dir = Path(mkdtemp(prefix=f"{label}_{n_days}d_", dir=base))
    else:
        job_dir = Path(job_dir).expanduser().resolve()
        _token(job_dir)
        job_dir.mkdir(parents=True, exist_ok=False)
    _token(job_dir)
    logs = job_dir/"logs"
    logs.mkdir()
    snapshot = job_dir/"segments"
    snapshot.mkdir()
    for result in (science, off):
        shutil.copy2(result.path, snapshot/result.path.name)
    manifest = job_dir/"days.txt"
    manifest.write_text("".join(f"{start} {count}\n" for start,count in pending))
    outdir.mkdir(parents=True, exist_ok=True)

    # All user-supplied arguments are checked above; only our own Condor
    # macros are interpolated into the argument line.
    args = (f"make-sfts {run} {detector} --gps-start $(gps) --days 1 "
            f"--frame-dir {frame_dir} --cache-dir {snapshot} --outdir {outdir} "
            f"--sft-duration {sft_duration} --start-freq {start_freq} --band {band}")
    group_line = f"primary_unix_group = {primary_unix_group}\n" if primary_unix_group else ""
    disk_line = f"request_disk = {request_disk}MB\n" if request_disk is not None else ""
    sub = job_dir/"daily.sub"
    sub.write_text(f"""universe = vanilla
+accounting_group = "{accounting_group}"
accounting_group_user = {accounting_user}
batch_name = {batch_name}
{group_line}
executable = {launcher}
arguments = {args}
initialdir = {Path.cwd()}

getenv = True
should_transfer_files = NO

request_cpus = {request_cpus}
request_memory = {request_memory}MB
{disk_line}+ExpectedSFTs = $(expected)

output = {logs}/{detector}_$(gps)_$(Cluster).$(Process).out
error = {logs}/{detector}_$(gps)_$(Cluster).$(Process).err
log = {logs}/{detector}_$(gps)_$(Cluster).$(Process).log

queue gps, expected from {manifest}
""")
    print(f"Prepared {sub}\nOutput: {outdir}", flush=True)
    if submit:
        command = _condor_command("condor_submit", schedd)
        if spool:
            command.append("-spool")
        subprocess.run(command + [str(sub)], check=True, cwd=job_dir)
    return sub
