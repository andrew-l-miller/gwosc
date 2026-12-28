"""Backward-compatible GWOSC frame download interface."""
import argparse
from gwosc_cw.download import fetch_run_gps_times, fetch_strain_list, download_strain_file, download_gwf


def main():
    parser = argparse.ArgumentParser(description="Download GWOSC strain data")
    parser.add_argument("channel", nargs="?", default="O3b_4KHZ_R1")
    parser.add_argument("detector", nargs="?", default="H1")
    parser.add_argument("save_dir", nargs="?", default="./data/")
    parser.add_argument("--gps-start", type=int)
    parser.add_argument("--gps-end", type=int)
    args = parser.parse_args()
    download_gwf(args.channel, args.detector, args.save_dir, args.gps_start, args.gps_end)


if __name__ == "__main__":
    main()
