# Create SFDBs from gravitational-wave strain

An SFDB (Short Fourier Transform Database) is a binary file containing one
or more Fourier transforms of the detector strain. In addition to the complex
FFT coefficients, it stores information needed by Frequency-Hough-based
analysis pipelines: the time and frequency grid, normalization factors, noise
estimates and the detector's position and velocity.

SFDBs are not the same file format as standard LALSuite SFTs. If your search
requires LALSuite SFTs, use the [SFT workflow](../make_sfts/README.md) instead.

The original C production code in this folder handles strain conditioning,
resampling, windowing, estimation of noise spectra and detector ephemerides.
The Python package prepares the input files, launches the C executable and
provides tools for reading and checking the resulting SFDB09 files.

## Tutorials

The SFDB creation notebook shows how to prepare your own data. The next two tutorials show how to
use the SFDBs to search for injected signals in real detector data.

| Tutorial | What you will learn | Google Colab |
|---|---|---|
| [Create and validate SFDBs](../tutorials/crea_sfdbs.ipynb) | Prepare GWOSC frames and science segments, create SFDBs with the C code, and check their spectra and noise statistics. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/crea_sfdbs.ipynb) |
| [Recover a continuous wave with the Frequency Hough](../tutorials/inject_CW_into_SFDBs_and_recover_with_FH.ipynb) | Inject a CW into real SFDB data, correct for the detector's motion and recover the signal with PyHough. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/inject_CW_into_SFDBs_and_recover_with_FH.ipynb) |
| [Recover transient signals with the Generalized Frequency Hough](../tutorials/injecting_tCW_into_SFDB_and_recover_with_GFH.ipynb) | Inject an inspiral and a spinning-down transient CW into real SFDB data and search for them with PyHough. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/injecting_tCW_into_SFDB_and_recover_with_GFH.ipynb) |

SFDB creation requires a compatible Linux environment, such as Google Colab,
and a working C executable. The two recovery notebooks use PyHough and
download an example SFDB automatically; you can also supply your own.

## 1. Install the Python tools and obtain the C executable

Install the Python package as described in the [main README](../README.md#installation).

The C source is in [Pss_Fr_vPUBLIC](Pss_Fr_vPUBLIC/), with its main program
in `pss/pss_sfdb/crea_sfdb.c`. If your computing site already provides a
working `crea_sfdb.out` executable, you can use that. Otherwise, the original
build instructions are in [README/INSTRUCTIONS](Pss_Fr_vPUBLIC/README/INSTRUCTIONS).

For a compatible Linux installation, the original relative-path build is:

```bash
# Run from the root of the gwosc repository
cd create_sfdbs/Pss_Fr_vPUBLIC/pss/pss_sfdb
bash compila RELATIVE
cd ../../../..
```

This is a legacy C build, not a pip installation. It needs a compatible
compiler, FrameL library and the appropriate astronomical data files.
The bundled FrameL library or existing compiled objects might not match
your computer's architecture. Check the build and its ephemeris resources
for the observing dates you intend to process. In relative-path mode the
astronomical files are located relative to the executable's usual working
directory.

## 2. Define the dataset

We will use one day of public Hanford strain from O3a, sampled at 4096 Hz.
All following commands assume the repository root as the current directory.

```bash
mkdir -p sfdb_work/frames

gwosc-cw download O3a_4KHZ_R1 H1 sfdb_work/frames \
    --gps-start 1238770818 --gps-end 1238857218
```

A frame file contains time-domain strain. If you already have the appropriate
frames, you can reuse them instead of downloading again. In either case the
frame list in Step 4 must point to the actual files and cover the selected
times. The download command reuses existing nonempty files without
independently checking their checksums.

## 3. Choose science segments

A science segment specifies a GPS time interval that is usable for an
analysis. Different searches require different data-quality flags. Here we
select the public `DATA` flag for H1 as a small demonstration. It
indicates availability, not that all data are free of glitches or satisfy
a particular search-quality criterion. For a real search choose the required
science or data-quality flag (for example CW_CAT1 when available):

```bash
gwosc-cw download-segments O3a H1 \
    --dataset O3a_4KHZ_R1 --flag DATA --public-only \
    --gps-start 1238770818 --gps-end 1238857218 \
    --output sfdb_work/science_H1.txt
```

This creates a text file of GPS start/end pairs and a JSON file recording
their source and coverage. Convert the segment list into the four-column
format expected by the C code:

```bash
gwosc-cw segments sfdb_work/science_H1.txt sfdb_work/science_H1_c.txt
```

The columns are segment number, GPS start, GPS end and duration in seconds.
The C generator uses this list during strain processing. In the original
workflow, samples outside the science intervals can be set to zero rather
than every FFT touching a gap being discarded. The stored zeroed-sample
information matters for later analyses.

### Using existing science segments

You can supply your own two-column segment file (GPS start, GPS end) and run
the conversion command directly. If you want the resolver to check and
record its coverage, use `--local-file` and `--local-coverage START END`,
rather than claiming the file is an official public flag.

By default the resolver first checks conventional local science filenames,
then a covering cache and finally the GWOSC API. Use `--public-only` to
exclude local masks, and `--offline` to disable API requests. For O4a/b/c
the default time range is the public 4 kHz archive span, which may include
engineering data. For other runs, set explicit GPS bounds and dataset.

A local list without coverage metadata is assumed complete only between
its first and last good segments. It cannot establish leading or trailing
gaps or detect omissions within the file. A generic local mask is not
automatically equivalent to a public quality flag; other flags require
matching definitions.

For example, to use an existing LVK AnalysisReadyMinusVetoes list for O4c
with known full coverage:

```bash
gwosc-cw download-segments O4c H1 --offline \
    --local-file ./segments/segsH1AnalysisReadyMinusVetoes_O4_C00_ged0130e8.txt \
    --local-coverage 1422118818 1447516818 \
    --output ./segments/ScienceH_O4c.txt
```

The existing O4c comparison found that the public H1 mask includes nine
seconds of out-of-observing data near GW250207_115645, unlike the LVK
AnalysisReadyMinusVetoes mask; the L1 masks were identical in that comparison.
The resolver does not silently remove such differences. Prepare and check
your chosen mask once before starting production jobs.

## 4. Make a frame file list (FFL)

An FFL is simply a text file listing the paths to the GWF files in time order.
The C program reads the strain from these locations.

```bash
gwosc-cw make-ffl sfdb_work/frames sfdb_work/H1.ffl \
    --detector H1 --absolute

head sfdb_work/H1.ffl
```

The `--absolute` option is important because the C code is usually run from a
different directory. This helper scans a single directory. For frames in
nested directories, construct a sorted FFL of absolute paths yourself or
stage the relevant files in a flat directory. Check that it is not empty
and that it includes any frames overlapping the requested time boundaries.

## 5. Create the C input file

The C code needs a 16-line text file giving the detector, FFL, science
segments, strain channel, FFT length and other processing options.
The Python helper creates this file with the standard production template:

```bash
gwosc-cw make-input H1 \
    "$PWD/sfdb_work/H1.ffl" \
    "$PWD/sfdb_work/science_H1_c.txt" \
    H1:GWOSC-4KHZ_R1_STRAIN sfdb_work/H1.input \
    --nsamples 4194304 --subsample 1 --overlap 2 --window 5

cat sfdb_work/H1.input
```

For this example, 4,194,304 raw samples divided by 4096 samples per second
gives an FFT duration of 1024 seconds and a frequency spacing of 1/1024 Hz.
The default 50% overlap starts a new FFT every 512 seconds within a
continuous stretch.

| Option | Meaning |
|---|---|
| `--nsamples` | Number of input samples per FFT; use a power of two for this C workflow |
| `--subsample` | Downsampling factor; 1 keeps the original sample rate |
| `--overlap` | 1 means no overlap, 2 means 50% overlap |
| `--window` | C window code; default 5 uses a flat central portion with cosine edges |

Changing the downsampling factor changes the output sample rate and frequency
coverage. Choose it for the band of interest and do not assume a change in
sample rate alone changes the duration: the C input length refers to raw
samples. Check the duration and frequency grid in the output header.

The other template settings include a limit on the number of FFTs produced,
the reduction of stored noise estimates and a default of 100 FFTs per SFDB
file. The original [C instructions](Pss_Fr_vPUBLIC/README/INSTRUCTIONS)
describe all 16 input lines.

## 6. Run the C executable

For the relative-path build in Step 1, use its own directory as the working
directory:

```bash
backend="$PWD/create_sfdbs/Pss_Fr_vPUBLIC/pss/pss_sfdb"

gwosc-cw create sfdb_work/H1.input \
    --executable "$backend/crea_sfdb.out" \
    --workdir "$backend"
```

For a site-provided build, use its actual executable and working directory
instead. The wrapper passes the input file to the C program on standard input
and checks its exit status. It does not compile or download anything.

The C program performs the production processing and generates `.SFDB09`
files in its working directory. Locate them with:

```bash
find "$backend" -maxdepth 1 -name '*.SFDB09'
```

Use a separate compatible working directory for independent production jobs
so their output files and logs do not conflict. Start with a small stretch
of data and use your local batch system for larger datasets.

## 7. Check and read the files

Choose one of the generated SFDBs and replace the example path below:

```bash
gwosc-cw validate /path/to/output.SFDB09
gwosc-cw roundtrip /path/to/output.SFDB09
gwosc-cw index /path/to/output.SFDB09 > sfdb_work/index.json
```

- `validate` checks that the file can be read, epochs increase, the stored
  arrays are finite and the basic time/frequency metadata are consistent.
- `roundtrip` checks that reading and writing the supported SFDB09 records
  reproduces their original binary bytes. No second file is written.
- `index` records the time, FFT duration, frequency spacing and byte offset
  of each FFT without loading its full complex coefficient array.

These checks validate file structure, not scientific sensitivity.

In Python, you can iterate through the FFTs in the database:

```python
import numpy as np
from gwosc_cw.sfdb import iter_sfdb

for header, tps, sps, fft in iter_sfdb("/path/to/output.SFDB09"):
    gps = header.gps_sec + header.gps_nsec * 1e-9
    print(gps, header.tbase, header.deltanu, fft.size)

    # One-sided amplitude spectral density for interior bins
    asd = np.sqrt(2) * header.normd * header.normw * np.abs(fft)

    # Detector velocity is also stored in the header
    velocity = (header.vx_eq, header.vy_eq, header.vz_eq)
    break
```

The stored TPS/SPS arrays are amplitude spectra, not squared PSDs. The
complex FFT is stored unnormalized; use the header normalization and
frequency metadata rather than treating it as an already-equalized
spectrum. The modern SFDB09 tools support little-endian (default) and
big-endian files; older resonant-bar layouts are not supported by the writer.

You can also use `write_sfdb_record()` to serialize an already-prepared
modern record with its spectra and physical metadata. It does not generate
ephemerides or noise estimates. Likewise, the Python
`gwosc_cw.sfts.fft_from_strain()` helper is useful for gap-free, prepared
strain, but is not a replacement for the C conditioning and AR spectral
estimation. Direct conversion from standard LALSuite SFTs would require
additional preparation of the spectral and detector metadata.

## Python equivalents

The command-line preparation functions are also available in Python:

| Command | Function |
|---|---|
| `download` | `gwosc_cw.download.download_gwf` |
| `download-segments` | `gwosc_cw.segments.resolve_segments`, `export_segments` |
| `segments` | `gwosc_cw.segments.convert_sciseg_file` |
| `make-ffl` | `gwosc_cw.creation.make_ffl` |
| `make-input` | `gwosc_cw.creation.make_input_file` |
| `create` | `gwosc_cw.creation.create_sfdb` |

Once the SFDBs are available, you can use the
[PyHough](https://github.com/andrew-l-miller/pyhough) package for the analysis;
it is not required for the SFDB production steps.
