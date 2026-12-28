"""Public GWOSC frame download helpers; no dependency on PyHough."""
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import requests


def fetch_run_gps_times(run):
    response = requests.get("https://gwosc.org/archive/all/json/", timeout=60)
    response.raise_for_status()
    runs = response.json()["runs"]
    if run not in runs:
        raise ValueError(f"Unknown run {run}; available: {list(runs)}")
    return runs[run]["GPSstart"], runs[run]["GPSend"]


def fetch_strain_list(run, detector, gps_start=None, gps_end=None):
    if gps_start is None or gps_end is None:
        start, end = fetch_run_gps_times(run)
        gps_start = start if gps_start is None else gps_start
        gps_end = end if gps_end is None else gps_end
    if gps_start >= gps_end:
        raise ValueError("GPS start must precede end")
    url = f"https://gwosc.org/archive/links/{run}/{detector}/{gps_start}/{gps_end}/json/"
    response = requests.get(url, timeout=60)
    response.raise_for_status()
    return response.json()["strain"]


def download_strain_file(download_url, outdir="./"):
    """Download to a temporary file, then publish the complete file atomically.

    Existing nonempty files are left intact (not a checksum verification).
    An empty existing file is treated as interrupted and replaced.
    """
    name = Path(urlsplit(download_url).path).name
    if not name or name in (".", ".."):
        raise ValueError("URL has no file name")
    directory = Path(outdir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    if target.is_file() and target.stat().st_size:
        return name
    temporary = None
    try:
        with requests.get(download_url, stream=True, timeout=(30,120)) as response:
            response.raise_for_status()
            with NamedTemporaryFile(dir=directory, prefix=".download-", delete=False) as stream:
                temporary = Path(stream.name)
                for chunk in response.iter_content(chunk_size=1024*1024):
                    if chunk:
                        stream.write(chunk)
        if temporary.stat().st_size == 0:
            raise IOError("Empty download")
        temporary.replace(target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return name


def download_gwf(channel="O3b_4KHZ_R1", detector="H1", save_dir="./data/",
                 gps_start=None, gps_end=None):
    """Resume based on actual files in save_dir, not a global filesdone.txt."""
    files = fetch_strain_list(channel, detector, gps_start, gps_end)
    print(f"Found {len(files)} entries")
    for entry in files:
        if entry["format"] == "gwf":
            print(f"Frame: {entry['url']}")
            download_strain_file(entry["url"], save_dir)
