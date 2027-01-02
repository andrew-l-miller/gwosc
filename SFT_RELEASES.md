# Share precomputed SFTs

A narrowband SFT archive is much smaller than the original strain. You can
publish an archive as a GitHub release asset so students can run a tutorial
without downloading frames.

## Make a release archive (maintainer)

Install the updated GWOSC-CW package in the environment containing LALSuite.
From the directory containing your SFTs and cached segment flags, run:

```bash
python -m gwosc_cw.sft_release O3a_L1_1238166018_1800s_145Hz_1Hz.zip O3a L1 \
    --gps-start 1238166018 --days 183 \
    --outdir hardware_sfts/O3a_L1_1238770818_1800s_145Hz_1Hz \
    --cache-dir segments/.gwosc-cache \
    --selection hardware_injection \
    --sft-duration 1800 --start-freq 145 --band 1 \
    --expected-count 6343
```

The output is a ZIP and a matching `.zip.sha256` file. The older input
directory name is intentional: it contains the full O3a run even though its
label starts one week later. The actual GPS bounds are set by the command.

The packager validates every expected day offline against the public science
and CW injection flags, checks the detector, epochs, number of frequency bins,
frequency grid and usable coefficients, then includes only the selected
`.sft` files. It never generates or downloads strain. A missing day, missing
covering cache, or failed validation stops the release. The optional
`--expected-count` checks the total number of SFT epochs, not just the number
of files. The original SFTs remain untouched.

The archive has three parts:

- `sfts/<start>-<end>/`: daily validated SFT files.
- `segments/`: public flags clipped to the full released GPS interval; this
  makes it possible to use the data without querying GWOSC.
- `manifest.json`: settings, file and SFT counts, and data attribution.

The public strain comes from GWOSC under CC BY 4.0. Cite the original release
([O3a DOI](https://doi.org/10.7935/nfnt-hm34)), and describe the SFT processing
in the release notes. This is a derived educational product, not an official
GWOSC SFT release.

Upload the ZIP and checksum as assets of a dedicated data release (not as
ordinary Git-tracked files). Use a stable data tag such as
`sfts-o3a-l1-v1` in the PyHough repository. Do not replace a published
version with different data; create a new tag instead.

## Use a release in Python

```python
from gwosc_cw.sft_release import prepare_sfts_from_release

science, usable, day_dirs = prepare_sfts_from_release(
    "O3a", "L1", 1238166018, 183,
    release_url="https://github.com/andrew-l-miller/pyhough/releases/download/sfts-o3a-l1-v1/O3a_L1_1238166018_1800s_145Hz_1Hz.zip",
    outdir="hardware_sfts/O3a_L1_1238770818_1800s_145Hz_1Hz",
    cache_dir="segments/.gwosc-cache",
    selection="hardware_injection", sft_duration=1800, start_freq=145, band=1,
)
```

The URL works after that release is published. A local ZIP path with its
matching checksum works too. A complete local archive and covering segment
cache are validated and reused without network access. If data or masks are
missing, the ZIP is downloaded, checked against its SHA-256 and validated
in a temporary directory before any SFT day is installed. Existing SFTs
are never overwritten. If a partially populated directory has conflicting
files, choose a separate output directory. If masks conflict, use a separate
cache directory. A bad checksum, invalid file or incompatible release stops
with an error; there is no automatic fallback to frame downloads.

For simplicity the whole ZIP is retrieved and installed even if a subset
of days is requested. Subsets must share the release day grid and SFT settings.
An existing fully validated local data set is reusable even without a release.

To generate SFTs independently from public frames, use
`prepare_sfts_from_downloads` or `prepare_sfts_from_frames` instead.
Use a separate output directory to keep the independently generated data
apart from the released copy.
