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
