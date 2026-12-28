"""Small example of downloading one public frame."""
import argparse
from create_sfdbs.functions_to_download_data import fetch_strain_list, download_strain_file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("save_dir")
    args = parser.parse_args()
    files = fetch_strain_list("O3b_4KHZ_R1", "H1", 1264525312, 1264550417)
    for entry in files:
        if entry["GPSstart"] == 1264525312 and entry["format"] == "gwf":
            download_strain_file(entry["url"], args.save_dir)


if __name__ == "__main__":
    main()
