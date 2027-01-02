# Preparing SFTs and choosing data

Use these Python functions when preparing public 4 kHz R1 strain for
a Frequency Hough search or another analysis. They use the same daily
SFT generation, validation and resume logic as the original
hardware-injection tools.

## Choose the time intervals

```python
from gwosc_cw.segments import resolve_analysis_segments

science, selected = resolve_analysis_segments(
    "O3a", "L1", 1238166018, 1238252418,
    selection="science", cache_dir="segments/.gwosc-cache", offline=True,
)
```

Both returned values are tuples of half-open GPS intervals [start, end).
The first is always public DATA; the second depends on the selection:

| Selection | Meaning |
| --- | --- |
| `science` (default) | All DATA intervals, including hardware injections if present. |
| `hardware_injection` | DATA minus NO_CW_HW_INJ: times flagged as having a CW hardware injection. |
| `no_hardware_injection` | DATA intersect NO_CW_HW_INJ: times flagged as free of CW hardware injections. |

The injection flag does not identify an individual pulsar or guarantee
that every SFT contains that pulsar. Science mode does not guarantee
Gaussian noise; apply additional quality cuts as needed.

If `offline=True`, the required public flag cache must cover the whole
interval, including gaps. Only DATA is necessary for the default.
Use `offline=False` to allow a GWOSC query if the cache is missing.
Missing off-flag coverage is an error, not an empty off flag.
An optional `dataset` argument selects a different release for segment
resolution; the frame/SFT preparation routines below still target R1 4 kHz.

For custom veto intervals, the set operations work independently of GWOSC:

```python
from gwosc_cw.segments import merge_segments, intersect_segments, subtract_segments

usable = subtract_segments([(0, 100), (120, 200)], [(20, 40), (150, 180)])
# ((0, 20), (40, 100), (120, 150), (180, 200))
```

All three helpers accept unsorted, overlapping integer GPS intervals and
return sorted merged tuples. Subtraction keeps only the portions of the
first set not covered by the second.

## Prepare SFTs

From existing frames (local files or a mounted archive):

```python
from gwosc_cw.sfts import prepare_sfts_from_frames

days = prepare_sfts_from_frames(
    "O3a", "L1", 1238166018, 1,
    "/cvmfs/gwosc.osgstorage.org/gwdata/O3a/strain.4k/frame.v1/L1",
    selection="science", sft_duration=1800, start_freq=145, band=1,
    cache_dir="segments/.gwosc-cache",
)
```

For automatic downloading and resume, use
`prepare_sfts_from_downloads(run, detector, gps_start, n_days, ...)`
with the same frequency and selection arguments, but no frame directory.
It downloads missing days only, and removes downloaded day frames only
after successful validation. Set `download_missing=False` to validate
and reuse an existing archive without downloading strain.

Both general entry points default to `selection="science"`. The old
functions `make_sfts_from_frames` and `download_and_make_sfts` still default
to `selection="hardware_injection"`, for backward compatibility. The
old `resolve_hardware_injection_segments` remains a shortcut with the
same return types. Existing `gwosc-cw make-sfts` and `submit-sfts` CLI
commands, CNAF and distributed IGWN job behavior retain their legacy
injection-on selection. Use the Python API for general selections.

The default archive roots for the three modes are respectively
`sfts/science/`, `hardware_sfts/`, and `sfts/no_hardware_injection/`.
Use `outdir` to reuse an archive with matching settings. Do not mix
different masks, frequency grids or detectors in one directory.
An explicit `usable_segments` argument overrides flag resolution and is
clipped to the requested range; provide a dedicated `outdir` for such
custom masks. The functions return the validated day directories, not
strain arrays. No FFT settings or validation criteria were changed.
