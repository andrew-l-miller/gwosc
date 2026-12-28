"""Command-line entry points for GW data preparation."""
import argparse
from dataclasses import asdict
import json

from .creation import create_sfdb, make_ffl, make_input_file
from .segments import convert_sciseg_file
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

    a = parser.parse_args(argv)
    if a.command == "create":
        create_sfdb(a.input_file, a.executable, workdir=a.workdir)
    elif a.command == "make-ffl":
        make_ffl(a.directory, a.output, a.detector, a.absolute)
    elif a.command == "segments":
        convert_sciseg_file(a.input, a.output)
    elif a.command == "make-input":
        make_input_file(a.detector, a.ffl, a.segments, a.channel, a.output,
                        a.subsample, a.nsamples, a.overlap, a.window)
    elif a.command == "download":
        from .download import download_gwf
        download_gwf(a.channel, a.detector, a.directory, a.gps_start, a.gps_end)
    elif a.command == "index":
        print(json.dumps([asdict(e) for e in index_sfdb(a.path,endian="<" if a.endian=="little" else ">")]))
    elif a.command == "roundtrip":
        print(f"PASS: {verify_roundtrip(a.path,endian='<' if a.endian=='little' else '>')} byte-identical FFT records")
    elif a.command == "validate":
        print(f"PASS: {validate_sfdb(a.path,endian='<' if a.endian=='little' else '>')} FFT records")


if __name__ == "__main__":
    main()
