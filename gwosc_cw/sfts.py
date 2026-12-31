"""FFT preparation and the existing LALSuite MakeSFTs adapter."""
import numpy as np
from make_sfts.utils import make_cache_file, make_sfts


def fft_from_strain(strain, sample_rate, window=None):
    """Return raw positive-frequency FFT (excluding Nyquist), normd, normw.

    ASD for interior bins is sqrt(2)*normd*normw*abs(FFT).
    No filtering, resampling, gap filling or spectral estimation is implied.
    Supply the exact window used in your analysis; None is rectangular.
    """
    x = np.asarray(strain)
    if (x.ndim != 1 or len(x) < 2 or len(x) % 2 or np.iscomplexobj(x)
            or not np.all(np.isfinite(x)) or not np.isfinite(sample_rate)
            or sample_rate <= 0):
        raise ValueError("Need finite, real, even-length strain and positive sample rate")
    w = np.ones(len(x)) if window is None else np.asarray(window, dtype=float)
    if w.shape != x.shape or not np.all(np.isfinite(w)) or not np.any(w):
        raise ValueError("Invalid window")
    return (np.fft.rfft(x*w)[:-1], np.sqrt(1/(sample_rate*len(x))),
            np.sqrt(len(x)/np.dot(w,w)))


def _usable_segments(science, off):
    """Subtract injection-off intervals from the sorted public DATA intervals."""
    # Subtract injection-off segments, retaining the exact original boundaries.
    usable = []
    for a, b in science:
        cursor = a
        for x, y in off:
            if y <= cursor:
                continue
            if x >= b:
                break
            if cursor < x:
                usable.append((cursor, x))
            cursor = max(cursor, y)
            if cursor >= b:
                break
        if cursor < b:
            usable.append((cursor, b))
    return usable



def _daily_stretches(usable, start, end, duration):
    """Trim selected intervals to complete, non-overlapping SFTs."""
    from .segments import intersect_segments
    return [(a, a + (b-a)//duration*duration)
            for a,b in intersect_segments(usable, [(start,end)])
            if b-a >= duration]


def make_sfts_from_frames(run, detector, gps_start, n_days, frame_dir, *,
                          start_freq=145.0, band=1.0, sft_duration=1800,
                          cache_dir="segments/.gwosc-cache", outdir=None,
                          offline=True):
    """Create daily SFTs from existing public 4 kHz R1 frames (e.g. CVMFS).

    Use the same DATA minus NO_CW_HW_INJ mask and MakeSFTs settings as
    the CW hardware-injection tutorial. Never copy or delete input frames.
    Completed days are validated before reuse; failed days are not published.
    Segment caches must cover the entire requested interval.
    """
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import re
    from .segments import resolve_segments, intersect_segments, merge_segments

    if detector not in ("H1", "L1") or not re.fullmatch(r"O[0-9]+[a-z]?", run):
        raise ValueError("Expected an observing run such as O3a and H1 or L1")
    if n_days <= 0 or sft_duration <= 0 or band <= 0:
        raise ValueError("Duration and band must be positive")
    if not np.isclose(band*sft_duration, round(band*sft_duration), rtol=0, atol=1e-8):
        raise ValueError("Band must contain an integer number of SFT bins")
    if not np.isclose(start_freq*sft_duration, round(start_freq*sft_duration), rtol=0, atol=1e-8):
        raise ValueError("Start frequency must be on an SFT bin")
    day = 86400
    gps_end = gps_start + n_days*day
    dataset = f"{run}_4KHZ_R1"
    channel = f"{detector}:GWOSC-4KHZ_R1_STRAIN"
    root = Path(frame_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(root)
    outdir = Path(outdir if outdir is not None else
                  f"hardware_sfts/{run}_{detector}_{gps_start}_{sft_duration}s_{start_freq:g}Hz_{band:g}Hz").resolve()

    def get_mask(flag):
        return resolve_segments(run, detector, gps_start, gps_end, dataset=dataset,
                                flag=flag, cache_dir=cache_dir, offline=offline,
                                public_only=True).segments

    science, off = get_mask("DATA"), get_mask("NO_CW_HW_INJ")
    usable = _usable_segments(science, off)

    pattern = re.compile(rf"{detector[0]}-{detector}_GWOSC_{run}_4KHZ_R1-(\d+)-(\d+)\.gwf")
    frames = []
    for path in root.rglob("*.gwf"):
        match = pattern.fullmatch(path.name)
        if match:
            a, duration = map(int, match.groups())
            if a < gps_end and a + duration > gps_start:
                frames.append((a, a + duration, path))
    frames.sort()
    if not frames:
        raise FileNotFoundError(f"No matching {dataset} {detector} frames under {root}")
    if len({(a,b) for a,b,_ in frames}) != len(frames):
        raise ValueError("Duplicate frame intervals in input directory")

    outdir.mkdir(parents=True, exist_ok=True)
    completed = []
    for a_day in range(gps_start, gps_end, day):
        b_day = min(a_day + day, gps_end)
        stretches = _daily_stretches(usable, a_day, b_day, sft_duration)
        if not stretches:
            continue
        expected = [t for a,b in stretches for t in range(a,b,sft_duration)]
        target = outdir / f"{a_day}-{b_day}"
        if target.is_dir():
            _validate_daily_sfts(target, detector, expected, start_freq, band, sft_duration)
            print(f"Reusing {target}", flush=True)
        else:
            selected = [(a,b,p) for a,b,p in frames if a < b_day and b > a_day]
            coverage = merge_segments((a,b) for a,b,_ in selected)
            if intersect_segments(stretches, coverage) != merge_segments(stretches):
                raise IOError(f"Missing frame coverage for {detector} day {a_day}-{b_day}")
            with TemporaryDirectory(prefix=".sfts-", dir=outdir) as temp:
                temp = Path(temp)
                ffl, cache = temp/"frames.ffl", temp/"frames.cache"
                ffl.write_text("".join(str(p)+"\n" for _,_,p in selected))
                make_cache_file(ffl, detector, channel, cache)
                for a,b in stretches:
                    make_sfts(cache, a, b, start_freq, band, channel,
                              sft_duration=sft_duration, sft_write_path=temp/"complete",
                              observing_run=int(re.match(r"O(\d+)", run).group(1)),
                              use_micromamba=False)
                _validate_daily_sfts(temp/"complete", detector, expected,
                                     start_freq, band, sft_duration)
                (temp/"complete").rename(target)
        completed.append(target)
    if not completed:
        raise RuntimeError("No complete usable SFT intervals")
    return completed


def _validate_daily_sfts(directory, detector, expected, start_freq, band, duration):
    import lalpulsar

    catalog = lalpulsar.SFTdataFind(str(directory/"*.sft"), None)
    loaded = lalpulsar.LoadMultiSFTs(catalog, -1, -1)
    if loaded.length != 1 or loaded.data[0].length != len(expected):
        raise ValueError(f"Wrong SFT detector or count in {directory}")
    sfts = loaded.data[0]
    actual = []
    for i in range(sfts.length):
        sft = sfts.data[i]
        values = np.asarray(sft.data.data)
        if (sft.name[:2] != detector or
                not np.isclose(sft.deltaF, 1/duration, rtol=1e-12, atol=0) or
                not np.isclose(sft.f0, start_freq, rtol=0, atol=1e-10) or
                len(values) != round(band*duration) or
                not np.all(np.isfinite(values)) or not np.any(values != 0)):
            raise ValueError(f"Invalid SFT in {directory} at {sft.epoch}")
        actual.append(float(sft.epoch))
    np.testing.assert_allclose(sorted(actual), expected, rtol=0, atol=1e-6)
    print(f"Validated {len(expected)} SFTs in {directory}", flush=True)
