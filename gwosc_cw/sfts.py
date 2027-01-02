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
    """Legacy injection-on mask used by the CLI and job planner."""
    from .segments import subtract_segments
    return list(subtract_segments(science, off))


def resolve_hardware_injection_segments(run, detector, gps_start, gps_end, *,
                                        cache_dir="segments/.gwosc-cache", offline=False):
    """Backward-compatible shortcut for DATA minus NO_CW_HW_INJ."""
    from .segments import resolve_analysis_segments
    science, selected = resolve_analysis_segments(
        run, detector, gps_start, gps_end, selection="hardware_injection",
        cache_dir=cache_dir, offline=offline)
    return science, list(selected)


def _default_outdir(run, detector, gps_start, sft_duration, start_freq, band, selection):
    from pathlib import Path
    name = f"{run}_{detector}_{gps_start}_{sft_duration}s_{start_freq:g}Hz_{band:g}Hz"
    # Keep the old archive layout for the injection campaign. Never put
    # other selection modes in that directory unless explicitly requested.
    root = Path("hardware_sfts") if selection == "hardware_injection" else Path("sfts")/selection
    return root/name


def _resolve_usable(run, detector, start, end, selection, usable_segments, cache_dir, offline):
    from .segments import merge_segments, resolve_analysis_segments
    if selection not in ("science", "hardware_injection", "no_hardware_injection"):
        raise ValueError("Unknown analysis segment selection: " + str(selection))
    if usable_segments is None:
        _, usable_segments = resolve_analysis_segments(
            run, detector, start, end, selection=selection, cache_dir=cache_dir,
            offline=offline)
    return merge_segments(usable_segments, start, end)


def _daily_stretches(usable, start, end, duration):
    """Trim selected intervals to complete, non-overlapping SFTs."""
    from .segments import intersect_segments
    return [(a, a + (b-a)//duration*duration)
            for a,b in intersect_segments(usable, [(start,end)])
            if b-a >= duration]


def make_sfts_from_frames(run, detector, gps_start, n_days, frame_dir, *,
                          start_freq=145.0, band=1.0, sft_duration=1800,
                          cache_dir="segments/.gwosc-cache", outdir=None,
                          offline=True, usable_segments=None,
                          selection="hardware_injection"):
    """Create daily SFTs from existing public 4 kHz R1 frames (e.g. CVMFS).

    Legacy default: DATA minus NO_CW_HW_INJ. Use selection="science"
    for all DATA, or "no_hardware_injection" for injection-off data.
    Explicit usable_segments overrides flag resolution; choose a distinct
    outdir for custom masks. Never copy or delete input frames.
    Completed days are validated before reuse; failed days are not published.
    """
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import re
    from .segments import intersect_segments, merge_segments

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
    usable = _resolve_usable(run, detector, gps_start, gps_end, selection,
                             usable_segments, cache_dir, offline)
    outdir = Path(outdir if outdir is not None else _default_outdir(
        run, detector, gps_start, sft_duration, start_freq, band, selection)).resolve()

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



def download_and_make_sfts(run, detector, gps_start, n_days, *,
                           start_freq=145.0, band=1.0, sft_duration=1800,
                           cache_dir="segments/.gwosc-cache", outdir=None,
                           offline=False, usable_segments=None, download_missing=True,
                           selection="hardware_injection"):
    """Download public frames one day at a time and produce validated SFTs.

    Existing daily SFTs are validated and reused before any strain download.
    Missing-frame downloads use download_gwf's built-in retry policy.
    The day's downloaded frames are removed only after SFT validation and
    publication succeed. Failed downloads/generation retain frames for resume.
    Set download_missing=False to use only existing SFTs (fail if a day is
    missing); offline=True prevents segment API requests, not strain downloads.
    Legacy default: hardware-injection times. See make_sfts_from_frames
    for selection modes and the explicit usable_segments override.
    Returns only the usable daily directories within the requested GPS range.
    """
    from pathlib import Path
    import re
    import shutil

    if detector not in ("H1", "L1") or not re.fullmatch(r"O[0-9]+[a-z]?", run):
        raise ValueError("Expected an observing run such as O3a and H1 or L1")
    if min(n_days, sft_duration, band) <= 0 or not all(
            np.isfinite(v) and np.isclose(v*sft_duration, round(v*sft_duration),
                                          rtol=0, atol=1e-8) for v in (start_freq, band)):
        raise ValueError("Positive days/duration/band and an aligned frequency grid required")
    day = 86400
    gps_end = gps_start + n_days*day
    usable = _resolve_usable(run, detector, gps_start, gps_end, selection,
                             usable_segments, cache_dir, offline)
    outdir = Path(outdir if outdir is not None else _default_outdir(
        run, detector, gps_start, sft_duration, start_freq, band, selection)).expanduser().resolve()
    completed = []
    for start in range(gps_start, gps_end, day):
        end = start + day
        stretches = _daily_stretches(usable, start, end, sft_duration)
        if not stretches:
            continue
        expected = [t for a, b in stretches for t in range(a, b, sft_duration)]
        target = outdir / f"{start}-{end}"
        if target.is_dir():
            _validate_daily_sfts(target, detector, expected, start_freq, band, sft_duration)
        else:
            if not download_missing:
                raise FileNotFoundError(f"Missing SFT day {target}; enable download_missing to generate it")
            # Keep resumable downloads separate for each day, not in the final output.
            strain_dir = outdir / ".raw_frames" / target.name
            from .download import download_gwf
            download_gwf(f"{run}_4KHZ_R1", detector, strain_dir, start, end)
            make_sfts_from_frames(
                run, detector, start, 1, strain_dir,
                start_freq=start_freq, band=band, sft_duration=sft_duration,
                outdir=outdir, usable_segments=usable, selection=selection)
            # Only remove this function's downloaded frames after success.
            shutil.rmtree(strain_dir)
        completed.append(target)
    if not completed:
        raise RuntimeError("No complete usable SFT intervals")
    return completed



def prepare_sfts_from_frames(run, detector, gps_start, n_days, frame_dir, *,
                             selection="science", **kwargs):
    """General local-frame entry point; defaults to all public DATA.

    Accepts the same keyword arguments as make_sfts_from_frames.
    Set selection explicitly for injection-on or injection-off data.
    """
    return make_sfts_from_frames(run, detector, gps_start, n_days, frame_dir,
                                 selection=selection, **kwargs)


def prepare_sfts_from_downloads(run, detector, gps_start, n_days, *,
                                selection="science", **kwargs):
    """General download/reuse entry point; defaults to all public DATA.

    Accepts the same keyword arguments as download_and_make_sfts.
    Set download_missing=False to validate and reuse an existing archive.
    """
    return download_and_make_sfts(run, detector, gps_start, n_days,
                                  selection=selection, **kwargs)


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
