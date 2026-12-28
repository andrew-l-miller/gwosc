# gwosc-cw

Standalone tools for preparing gravitational-wave data for CW searches.
This is Andrew Miller's package, **not** the official GWOSC Python API
(`gwosc`). The distribution is `gwosc-cw`; its public Python namespace is
`gwosc_cw`. It does not depend on PyHough.

## Installation

From this repository:

```bash
python -m pip install -e .
# optional plotting/notebooks or tests:
python -m pip install -e '.[analysis,test]'
```

Once released on PyPI: `python -m pip install gwosc-cw`.
Legacy imports such as `from create_sfdbs.read_sfdb import sfdb_read_an_FFT`
and `from make_sfts.utils import make_sfts` remain supported.

## Production SFDB creation from GWOSC strain

The original C engine is still the production backend: it handles science
segments, resampling, conditioning, windowing, spectral estimates and
detector ephemerides. Clone this repository to obtain its C source and
read `create_sfdbs/Pss_Fr_vPUBLIC/README/INSTRUCTIONS` for the platform-specific
build. The existing `compila RELATIVE` command needs compatible FrameL and
other dependencies; use a known-working executable for your platform.
Precompiled objects, the C tree and notebooks are not installed by pip.

Example (choose the archive channel, GPS range, detector and paths appropriate
to the data you are using):

```bash
gwosc-cw download O3b_4KHZ_R1 H1 ./data --gps-start 1264525312 --gps-end 1264550417
gwosc-cw make-ffl ./data H1.ffl --detector H1 --absolute
gwosc-cw segments science_H1.txt science_H1_c.txt
gwosc-cw make-input H1 "$PWD/H1.ffl" "$PWD/science_H1_c.txt" H1:GWOSC-4KHZ_R1_STRAIN H1.input
gwosc-cw create H1.input --executable /path/to/crea_sfdb.out --workdir /path/to/working-directory
gwosc-cw validate /path/to/output.SFDB09
gwosc-cw roundtrip /path/to/output.SFDB09
gwosc-cw index /path/to/output.SFDB09 > index.json
```

Science segments are a two-column GPS start/end file supplied by the user.
The generated C input is identical to the existing 16-line template, with
the same default window (5), FFT length (4194304 samples) and 50% overlap.
The working directory must contain any resources needed by the executable;
it controls where C relative paths and outputs resolve. Download resumes
based on nonempty files in the requested directory; this is not a checksum
verification of existing downloads.

The LALSuite SFT generation adapter remains available as
`from gwosc_cw.sfts import make_sfts, make_cache_file` and requires
`lalpulsar_MakeSFTs` separately.

## Obtain science segments (local first)

Use the preparation command before starting a search or creating SFDBs:

```bash
gwosc-cw download-segments O4c H1 --segment-dir ./segments --output ./segments/ScienceH_O4c.txt
gwosc-cw download-segments O4c L1 --segment-dir ./segments --output ./segments/ScienceL_O4c.txt
```

The resolver looks for conventional `ScienceH_O4c.txt` and
`segsH1AnalysisReadyMinusVetoes_...` files for the requested detector/run,
then a cache covering the requested range, then queries GWOSC for the
**entire** range. No partial masks are joined. It uses the dataset-specific
official public Timeline API directly with the existing requests dependency.

- Default flag: `CW_CAT1`; `--flag DATA` or an explicit detector-specific flag
  is also supported. To obtain the actual public flag rather than a local
  science mask, use `--public-only`. Other flags do not automatically use
  legacy science files: their definition must match.
- O4a/b/c default to their public 4 kHz archive spans (O4a/b include early
  released engineering data); set both `--gps-start` and `--gps-end` to
  restrict the analysis. Other runs require explicit bounds and `--dataset`.
- A legacy file without metadata is assumed complete only between its first
  and last good segment; this cannot establish run-boundary coverage or
  detect omissions within the file. A generic local file is labeled
  `local-science`, not falsely identified as GWOSC CAT1.
- If you know the local file covers the full request including non-science
  gaps, specify `--local-file` and `--local-coverage START END`. A known
  local LVK science mask may differ from public CAT1; its source remains
  visible in the output.
- The cache in `segments/.gwosc-cache/` records dataset, flag and query
  coverage, including empty valid masks. A wider cached query can serve a
  smaller request. `--offline` prohibits network access and fails when no
  covering mask is available.
- `--output` exports a new two-column file plus a JSON sidecar containing
  provenance, query coverage and file hash. Existing files are never
  overwritten. If the desired output already exists, omit `--output` to
  inspect the resolved source or choose a different filename.

For O4c the public H1 mask includes nine seconds of out-of-observing data
around GW250207_115645, unlike the LVK AnalysisReadyMinusVetoes mask.
This difference is **not** silently removed. The L1 masks were identical.
For the exact LVK analysis, explicitly select the LVK file and its known
coverage:

```bash
gwosc-cw download-segments O4c H1 --offline --segment-dir ./segments \
  --local-file ./segments/segsH1AnalysisReadyMinusVetoes_O4_C00_ged0130e8.txt \
  --local-coverage 1422118818 1447516818 --output ./segments/ScienceH_O4c.txt
```

Python users can use `gwosc_cw.segments.resolve_segments` and
`export_segments`; `merge_segments` and `intersect_segments` implement
interval union and H1/L1 intersections. Existing segment readers and
SFDB creation/search entry points are unchanged; the resolver is opt-in
and must not be called separately by every CNAF worker.

## Read, write, index SFDB09

```python
from gwosc_cw.sfdb import iter_sfdb, write_sfdb_record, index_sfdb

# Copy records (with their original physical metadata and spectra).
with open("copy.SFDB09", "xb") as output:
    for header, tps, sps, fft in iter_sfdb("original.SFDB09"):
        write_sfdb_record(output, header, tps, sps, fft)

entries = index_sfdb("copy.SFDB09")
print(entries[0])
```

The roundtrip command compares each record against its original binary bytes
without writing another file. Run it on your actual C-generated H1/L1 SFDBs.

The native writer is for prepared modern interferometer FFTs. It preserves the
binary SFDB09 layout, including GPS seconds/nanoseconds, stored TPS/SPS,
normalization, detector position and velocity. Supply real metadata; no
ephemerides or AR spectra are synthesized. It supports both endian orders.
Legacy resonant-bar layouts are not supported by the writer. Direct conversion
of LAL SFT files requires additional spectral/metadata preparation.

For prepared, gap-free real strain, `gwosc_cw.sfts.fft_from_strain` gives the
raw positive-frequency FFT, excluding the Nyquist bin, and the normalization
factors. For interior bins the one-sided amplitude spectral density is
`sqrt(2)*normd*normw*abs(fft)`. This helper is not a replacement for C
conditioning, AR estimation, calibration, Doppler metadata or gap handling.
Use the C backend to generate real O4c production SFDBs until independently
validated against it.

## Testing and releases

```bash
python -m pip install -e '.[test]'
python -m pytest -q
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

Tests cover independent C-format byte fixtures, endianness, record offsets,
truncation detection, physical FFT normalization, mocked downloading and C
invocation. They do not assert equality of a new strain-to-SFDB algorithm
against real MATLAB/C recordings. GitHub Actions tests the installed wheel;
the manual release workflow builds by default and publishes only when
explicitly enabled. Configure PyPI Trusted Publishing for this repository
and `release.yml` with environment `pypi` before publishing. Ensure the
version in pyproject.toml has not already been released.

When developing PyHough, install both checkouts in one environment. Publish
GWOSC-CW before releasing PyHough versions that require its new namespace.
