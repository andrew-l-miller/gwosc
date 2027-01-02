# gwosc-cw

Tools for turning gravitational-wave strain data into Fourier transforms that
can be used in searches for continuous waves and other long-duration signals.

This repository is mainly the data-preparation stage of a search. To construct
peakmaps, perform a Hough transform or select candidates, use [PyHough](https://github.com/andrew-l-miller/pyhough)
or other search software.

The input is usually a collection of Gravitational-Wave Frame (GWF) files
from the [Gravitational Wave Open Science Center (GWOSC)](https://gwosc.org/).
Each frame contains time-domain strain measurements from a detector, such as
LIGO Hanford (H1) or Livingston (L1).

This is an independent package, not the official GWOSC Python API. The
package is installed as `gwosc-cw` and imported in Python as `gwosc_cw`.
It does not depend on PyHough.

## Which type of Fourier transform do I need?

Both workflows start with strain, choose usable observing times, and divide
the data into stretches to which a Fourier transform is applied. They differ
in how the data are processed and stored.

| | SFT (Short Fourier Transform) | SFDB (Short Fourier Transform Database) |
|---|---|---|
| File format | Standard LALSuite `.sft` | `.SFDB09`, used by Frequency-Hough analyses |
| Production code | LALSuite | Original C Frequency-Hough data-preparation code |
| Main command | `gwosc-cw make-sfts` (or `submit-sfts` for daily batch jobs) | `gwosc-cw create` |
| Contents | Complex Fourier coefficients and basic metadata | Complex Fourier coefficients, noise estimates, normalization and detector position/velocity |
| Typical use | Narrowband CW searches, hardware injections, LALSuite-based analyses | Searches that use SFDBs and their stored noise and detector information |
| Instructions | [Create SFTs](make_sfts/README.md) | [Create SFDBs](create_sfdbs/README.md) |

An SFDB can contain many FFT records. The two formats are not directly
interchangeable: choose the format expected by your search software.

## Tutorials

These Jupyter notebooks take you through data preparation and, for SFDBs,
show how the resulting Fourier transforms can be used in a search. Click
a tutorial title to view the notebook on GitHub, or open it in Google Colab
to work through it interactively. All four notebooks live in [tutorials/](tutorials/) and
install the published Python packages from PyPI automatically in Colab. For local use, installation
is optional.

| Tutorial | What you will learn | Google Colab |
|---|---|---|
| [Generate and inspect SFTs](tutorials/make_SFTs.ipynb) | Download GWOSC strain, generate SFTs with LALSuite, estimate the noise spectrum and inspect spectrograms. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/make_SFTs.ipynb) |
| [Create and validate SFDBs](tutorials/crea_sfdbs.ipynb) | Prepare GWOSC frames and science segments, create SFDBs with the C code, and check their spectra and noise statistics. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/crea_sfdbs.ipynb) |
| [Recover a continuous wave with the Frequency Hough](tutorials/inject_CW_into_SFDBs_and_recover_with_FH.ipynb) | Inject a CW into real SFDB data, correct for the detector's motion and recover the signal with PyHough. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/inject_CW_into_SFDBs_and_recover_with_FH.ipynb) |
| [Recover transient signals with the Generalized Frequency Hough](tutorials/injecting_tCW_into_SFDB_and_recover_with_GFH.ipynb) | Inject an inspiral and a spinning-down transient CW into real SFDB data and search for them with PyHough. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/injecting_tCW_into_SFDB_and_recover_with_GFH.ipynb) |

Start with the SFT or SFDB creation tutorial, depending on the format you
need. SFDB production requires a compatible Linux environment and the C
executable; the two recovery tutorials use PyHough and download an example SFDB automatically (or use your own file).

## Installation

For normal use, install the published package in your Python environment:

```bash
python -m pip install gwosc-cw
gwosc-cw --help
```

For SFT validation or reading, install the optional LALSuite Python bindings with
`python -m pip install "gwosc-cw[sft]"`. The MakeSFTs command-line executable
may require a separate Conda/IGWN installation.

Clone the repository for the SFDB C backend or for development:

```bash
git clone https://github.com/andrew-l-miller/gwosc.git
cd gwosc
python -m pip install -e .
gwosc-cw --help
```

The Python package requires NumPy and Requests. The two production workflows
have additional requirements:

- **SFTs:** LALSuite, including the `lalpulsar_MakeSFTs` executable and the
  `lalpulsar` Python bindings. See the [SFT instructions](make_sfts/README.md).
- **SFDBs:** a compiled version of the original C code, with compatible
  FrameL and ephemeris resources. The C source is included in this repository
  but is not installed by pip. See the [SFDB instructions](create_sfdbs/README.md).

Plotting, notebooks and tests are optional:

```bash
python -m pip install -e '.[analysis,test]'
```

The SFDB-creation notebook needs a checkout for the C backend, even when the
Python package comes from PyPI. The other notebooks do not require a checkout.

## What a typical workflow looks like

1. Choose the detector, observing run and GPS start/end times.
2. Obtain the data-quality segments that define which times to analyse.
3. Download public strain frames or read the existing files on a computing
   cluster, for example through CVMFS.
4. Generate SFTs or SFDBs and validate the output.
5. Use the resulting Fourier transforms in the search software.

The detailed guides take you through each step, with a complete command-line
example and Python function calls where useful. The SFT guide also explains
how to avoid manually downloading strain when GWOSC frames are mounted on
CVMFS.

Start with one day of data before processing an entire observing run.

## Science segments and reproducibility

A science segment is a GPS time interval during which the data satisfy a
chosen quality requirement. Data availability, science-mode flags and
hardware-injection flags have different meanings; choose the one appropriate
for your analysis.

The command `gwosc-cw download-segments` can use an existing local segment
file, a cached GWOSC result, or fetch the requested interval from GWOSC.
For example:

```bash
gwosc-cw download-segments O3a H1 \
    --dataset O3a_4KHZ_R1 --flag DATA --public-only \
    --gps-start 1238770818 --gps-end 1238857218
```

The default cache is `segments/.gwosc-cache/`. A cache covering a larger
interval can be reused for a smaller request. To use exactly the public
flags, specify `--public-only`; `--offline` refuses to contact GWOSC if
there is no covering cache or permitted local file. Prepare these files
once before submitting many jobs to a computing cluster.

To export a two-column segment list, use `--output PATH`. An accompanying
JSON file records the source, flag, coverage and checksum. Existing exports
are not overwritten. See the [SFDB guide](create_sfdbs/README.md#using-existing-science-segments)
for working with existing LVK science masks, which may differ from public
GWOSC flags.

Legacy imports, including `create_sfdbs.read_sfdb` and
`make_sfts.utils`, remain available.

## Testing and releases

```bash
python -m pip install -e '.[test]'
python -m pytest -q
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

The tests cover the SFDB09 binary format, FFT normalization, segment handling,
and mocked frame downloads and production commands. They do not by themselves
establish that two production FFT algorithms are scientifically equivalent.
Validate actual outputs from LALSuite and the C generator before using them
in a search.

GitHub Actions tests the installed wheel. The manual release workflow builds
by default and publishes only when explicitly enabled. Configure PyPI Trusted
Publishing for this repository and `release.yml` with environment `pypi`;
ensure the version in `pyproject.toml` has not already been released.
Publish GWOSC-CW before releasing any PyHough version that requires its new
namespace.

For batch SFT production, the [SFT guide](make_sfts/README.md#run-many-days-in-parallel-with-htcondor-shared-filesystem) covers both CNAF-style shared filesystems and the [distributed IGWN pool](make_sfts/README.md#run-on-the-distributed-igwn-pool-caltech-osg-access-point).
