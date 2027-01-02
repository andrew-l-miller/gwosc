"""Compare full-day and stretch-only frame caches with real LALSuite.

Run on a machine with readable frames and the same LALSuite version used
for production. This is a diagnostic only: no production SFTs are changed.
"""
import argparse
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np

from gwosc_cw.segments import merge_segments
from gwosc_cw.sfts import _validate_daily_sfts
from make_sfts.utils import make_cache_file, make_sfts


def frame_lists(root, run, detector, day_start, start, end):
    """Use the production filename convention and half-open GPS intervals."""
    if not day_start <= start < end <= day_start + 86400:
        raise ValueError("The test stretch must lie within the specified GPS day")
    if detector not in ("H1", "L1") or not re.fullmatch(r"O[0-9]+[a-z]?", run):
        raise ValueError("Expected an observing run such as O3a and H1 or L1")
    pattern = re.compile(rf"{detector[0]}-{detector}_GWOSC_{run}_4KHZ_R1-(\d+)-(\d+)\.gwf")
    rows = []
    for path in Path(root).expanduser().resolve().rglob("*.gwf"):
        match = pattern.fullmatch(path.name)
        if match:
            a, length = map(int, match.groups())
            if a < day_start + 86400 and a + length > day_start:
                rows.append((a, a + length, path))
    rows.sort()
    if len({(a, b) for a, b, _ in rows}) != len(rows):
        raise ValueError("Duplicate frame intervals in input directory")
    narrow = [(a, b, p) for a, b, p in rows if a < end and b > start]
    if not any(a <= start and b >= end for a, b in
               merge_segments((a, b) for a, b, _ in narrow)):
        raise IOError("Missing frame coverage for test stretch")
    if len(narrow) == len(rows):
        raise ValueError("Both caches would be identical; choose a shorter stretch")
    return [p for _, _, p in rows], [p for _, _, p in narrow]


def compare_frame_caches(root, run, detector, day_start, start, end, *,
                         sft_duration=1800, start_freq=145.0, band=1.0):
    """Raise if SFT metadata or any complex coefficient differs."""
    import lalpulsar

    if sft_duration <= 0 or end <= start or (end - start) % sft_duration:
        raise ValueError("Test stretch must contain complete SFT intervals")
    if band <= 0 or not all(np.isclose(v*sft_duration, round(v*sft_duration),
                                       rtol=0, atol=1e-8) for v in (start_freq, band)):
        raise ValueError("Start frequency and band must align with the SFT bins")
    broad, narrow = frame_lists(root, run, detector, day_start, start, end)
    print(f"Full-day cache: {len(broad)} frames; stretch cache: {len(narrow)} frames", flush=True)
    expected = list(range(start, end, sft_duration))
    channel = f"{detector}:GWOSC-4KHZ_R1_STRAIN"

    def generate(temp, name, paths):
        ffl, cache, output = temp/f"{name}.ffl", temp/f"{name}.cache", temp/name
        ffl.write_text("".join(f"{p}\n" for p in paths))
        make_cache_file(ffl, detector, channel, cache)
        make_sfts(cache, start, end, start_freq, band, channel,
                  sft_duration=sft_duration, sft_write_path=output,
                  observing_run=int(re.match(r"O(\d+)", run).group(1)),
                  use_micromamba=False)
        _validate_daily_sfts(output, detector, expected, start_freq, band, sft_duration)
        catalog = lalpulsar.SFTdataFind(str(output/"*.sft"), None)
        loaded = lalpulsar.LoadMultiSFTs(catalog, -1, -1)
        sfts = loaded.data[0]
        return sorted((float(sfts.data[i].epoch), np.array(sfts.data[i].data.data, copy=True))
                      for i in range(sfts.length))

    with TemporaryDirectory(prefix="gwosc-cache-comparison-") as tmp:
        full = generate(Path(tmp), "full", broad)
        short = generate(Path(tmp), "stretch", narrow)
        for (t1, x1), (t2, x2) in zip(full, short):
            np.testing.assert_equal(t1, t2)
            np.testing.assert_array_equal(x1, x2, err_msg=f"SFT differs at GPS {t1}")
    print(f"PASS: {len(expected)} SFTs, identical complex coefficients and validated grids", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("detector", choices=["H1", "L1"])
    parser.add_argument("--frame-dir", required=True)
    parser.add_argument("--day-start", type=int, required=True)
    parser.add_argument("--gps-start", type=int, required=True)
    parser.add_argument("--gps-end", type=int, required=True)
    parser.add_argument("--sft-duration", type=int, default=1800)
    parser.add_argument("--start-freq", type=float, default=145)
    parser.add_argument("--band", type=float, default=1)
    args = parser.parse_args()
    compare_frame_caches(args.frame_dir, args.run, args.detector, args.day_start,
                         args.gps_start, args.gps_end, sft_duration=args.sft_duration,
                         start_freq=args.start_freq, band=args.band)
