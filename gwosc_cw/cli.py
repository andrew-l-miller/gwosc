"""Command-line entry points for GW data preparation."""
import argparse
from dataclasses import asdict
import json
import logging

from .creation import create_sfdb, make_ffl, make_input_file
from .segments import convert_sciseg_file, resolve_segments, export_segments
from .sfdb import index_sfdb, validate_sfdb, verify_roundtrip


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gwosc-cw")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create", help="Run the existing C SFDB generator")
    p.add_argument("input_file")
    p.add_argument("--executable", required=True)
    p.add_argument("--workdir")
    p = sub.add_parser("make-ffl", help="List detector .gwf files")
    p.add_argument("directory")
    p.add_argument("output")
    p.add_argument("--detector", default="H1", choices=["H1", "L1"])
    p.add_argument("--absolute", action="store_true")
    p = sub.add_parser("segments", help="Convert science segments to C input format")
    p.add_argument("input")
    p.add_argument("output")
    p = sub.add_parser("download-segments", help="Resolve local science segments or download from GWOSC")
    p.add_argument("run")
    p.add_argument("detector", choices=["H1", "L1", "V1", "K1"])
    p.add_argument("--gps-start", type=int)
    p.add_argument("--gps-end", type=int)
    p.add_argument("--flag", default="CW_CAT1")
    p.add_argument("--dataset")
    p.add_argument("--segment-dir", default="segments")
    p.add_argument("--cache-dir")
    p.add_argument("--local-file")
    p.add_argument("--local-coverage", nargs=2, type=int, metavar=("START", "END"))
    p.add_argument("--local-flag")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--public-only", action="store_true")
    p.add_argument("--output", help="Export a new two-column file and provenance sidecar")
    p = sub.add_parser("make-input", help="Create the C generator's input file")
    for name in ("detector", "ffl", "segments", "channel", "output"):
        p.add_argument(name)
    p.add_argument("--nsamples", type=int, default=4194304)
    p.add_argument("--subsample", type=int, default=1)
    p.add_argument("--overlap", type=int, choices=[1,2], default=2)
    p.add_argument("--window", type=int, default=5)
    for command in ("index", "validate", "roundtrip"):
        p = sub.add_parser(command)
        p.add_argument("path")
        p.add_argument("--endian", choices=["little", "big"], default="little")
    p = sub.add_parser("download", help="Download public GWOSC frame files")
    p.add_argument("channel")
    p.add_argument("detector")
    p.add_argument("directory")
    p.add_argument("--gps-start", type=int)
    p.add_argument("--gps-end", type=int)

    p = sub.add_parser("make-sfts", help="Create hardware-injection SFTs from existing public frames")
    p.add_argument("run")
    p.add_argument("detector", choices=["H1", "L1"])
    p.add_argument("--gps-start", type=int, required=True)
    p.add_argument("--days", type=int, default=1)
    p.add_argument("--frame-dir", required=True)
    p.add_argument("--cache-dir", default="segments/.gwosc-cache")
    p.add_argument("--outdir")
    p.add_argument("--start-freq", type=float, default=145.0)
    p.add_argument("--band", type=float, default=1.0)
    p.add_argument("--sft-duration", type=int, default=1800)
    p.add_argument("--online-segments", action="store_true",
                   help="Allow GWOSC segment queries if no covering cache exists")

    from .jobs import CVMFS_FRAME_DIR, IGWN_ENV
    p = sub.add_parser("submit-sfts", help="Prepare independent daily HTCondor SFT jobs")
    p.add_argument("run")
    p.add_argument("detector", choices=["H1", "L1"])
    p.add_argument("--gps-start", type=int, required=True)
    p.add_argument("--days", type=int, default=1)
    p.add_argument("--frame-dir", default=CVMFS_FRAME_DIR,
                   help="Frame directory; may include {run}, {detector} or {ifo}")
    p.add_argument("--cache-dir", default="segments/.gwosc-cache")
    p.add_argument("--outdir")
    p.add_argument("--job-dir", help="New directory for submit file, job list and logs")
    p.add_argument("--start-freq", type=float, default=145.0)
    p.add_argument("--band", type=float, default=1.0)
    p.add_argument("--sft-duration", type=int, default=1800)
    p.add_argument("--accounting-group", required=True)
    p.add_argument("--accounting-user", required=True)
    p.add_argument("--request-cpus", type=int, default=1, help="CPU cores per job (default 1)")
    p.add_argument("--request-memory", type=int, default=4000, help="RAM per job in MB")
    p.add_argument("--backend", choices=["shared", "distributed"], default="shared",
                   help="Shared filesystem (CNAF) or distributed IGWN file transfers")
    p.add_argument("--igwn-env", default=IGWN_ENV,
                   help="Versioned CVMFS environment for distributed jobs")
    p.add_argument("--include-sites",
                   help="Distributed only: comma-separated GLIDEIN_Site names to allow")
    p.add_argument("--exclude-sites",
                   help="Distributed only: comma-separated GLIDEIN_Site names to exclude")
    p.add_argument("--max-retries", type=int,
                   help="Distributed only: retries after failed exits (0 disables; omit for site default)")
    p.add_argument("--request-disk", type=int,
                   help="Disk in MB (distributed default 1000; shared uses site default)")
    p.add_argument("--primary-unix-group", help="Unix group (default: CONDOR_SHARE if set)")
    spool = p.add_mutually_exclusive_group()
    spool.add_argument("--spool", dest="spool", action="store_true", default=None,
                       help="Use condor_submit -spool (automatic with CONDOR_SHARE)")
    spool.add_argument("--no-spool", dest="spool", action="store_false",
                       help="Disable automatic spooling")
    p.add_argument("--schedd", help="HTCondor scheduler name for both queue check and submission")
    p.add_argument("--check-queue", action="store_true",
                   help="Check queued jobs even when only preparing files (automatic with --submit)")
    p.add_argument("--batch-name")
    p.add_argument("--max-jobs", type=int, help="Limit this submission to the first N pending days")
    p.add_argument("--online-segments", action="store_true",
                   help="Allow segment API queries during preparation only")
    p.add_argument("--submit", action="store_true", help="Actually call condor_submit")

    a = parser.parse_args(argv)
    if a.command == "create":
        create_sfdb(a.input_file, a.executable, workdir=a.workdir)
    elif a.command == "make-ffl":
        make_ffl(a.directory, a.output, a.detector, a.absolute)
    elif a.command == "segments":
        convert_sciseg_file(a.input, a.output)
    elif a.command == "download-segments":
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        result = resolve_segments(a.run, a.detector, a.gps_start, a.gps_end,
                                  flag=a.flag, dataset=a.dataset,
                                  segment_dir=a.segment_dir, cache_dir=a.cache_dir,
                                  local_file=a.local_file, local_coverage=a.local_coverage,
                                  local_flag=a.local_flag, offline=a.offline,
                                  public_only=a.public_only)
        print(f"Source: {result.source} ({result.flag}) | {result.path}")
        print(f"Coverage: [{result.start}, {result.end}) | "
              f"{len(result.segments)} science segments | "
              f"{result.livetime:,} s livetime")
        if a.output:
            print(f"Exported: {export_segments(result, a.output)}")
        elif result.source != "local":
            print("Use --output to export a two-column science-segment file.")
    elif a.command == "make-input":
        make_input_file(a.detector, a.ffl, a.segments, a.channel, a.output,
                        a.subsample, a.nsamples, a.overlap, a.window)
    elif a.command == "download":
        from .download import download_gwf
        download_gwf(a.channel, a.detector, a.directory, a.gps_start, a.gps_end)
    elif a.command == "make-sfts":
        from .sfts import make_sfts_from_frames
        days = make_sfts_from_frames(a.run, a.detector, a.gps_start, a.days,
                                     a.frame_dir, cache_dir=a.cache_dir,
                                     outdir=a.outdir, start_freq=a.start_freq,
                                     band=a.band, sft_duration=a.sft_duration,
                                     offline=not a.online_segments)
        print(f"Completed {len(days)} daily directories in {days[0].parent}")
    elif a.command == "submit-sfts":
        from .jobs import prepare_sft_jobs
        prepare_sft_jobs(
            a.run, a.detector, a.gps_start, a.days, frame_dir=a.frame_dir,
            cache_dir=a.cache_dir, outdir=a.outdir, job_dir=a.job_dir,
            start_freq=a.start_freq, band=a.band, sft_duration=a.sft_duration,
            accounting_group=a.accounting_group, accounting_user=a.accounting_user,
            request_cpus=a.request_cpus, request_memory=a.request_memory,
            request_disk=a.request_disk, batch_name=a.batch_name, max_jobs=a.max_jobs,
            primary_unix_group=a.primary_unix_group, spool=a.spool,
            schedd=a.schedd, check_queue=a.check_queue,
            online_segments=a.online_segments, submit=a.submit,
            backend=a.backend, igwn_env=a.igwn_env,
            include_sites=a.include_sites, exclude_sites=a.exclude_sites,
            max_retries=a.max_retries,
        )
    elif a.command == "index":
        print(json.dumps([asdict(e) for e in index_sfdb(a.path,endian="<" if a.endian=="little" else ">")]))
    elif a.command == "roundtrip":
        print(f"PASS: {verify_roundtrip(a.path,endian='<' if a.endian=='little' else '>')} byte-identical FFT records")
    elif a.command == "validate":
        print(f"PASS: {validate_sfdb(a.path,endian='<' if a.endian=='little' else '>')} FFT records")


if __name__ == "__main__":
    main()
