# Create SFTs from gravitational-wave strain

A Short Fourier Transform (SFT) is the Fourier transform of a short stretch
of strain data. It stores complex coefficients, not just their power. This
makes it possible to study how a signal's frequency changes over time and
to combine information from many SFTs.

If an SFT lasts 1800 seconds, its frequency resolution is 1/1800 Hz.
We can save just the 1 Hz band we want to analyse, rather than the full
spectrum. This reduces the size of the dataset considerably.

This folder provides a Python adapter to LALSuite's `lalpulsar_MakeSFTs`
program. You can also generate a whole collection of SFTs directly from the
command line with `gwosc-cw make-sfts`.

## Tutorial

Work through the notebook to learn how to download strain, create SFTs and
check the results interactively.

| Tutorial | What you will learn | Google Colab |
|---|---|---|
| [Generate and inspect SFTs](../tutorials/make_SFTs.ipynb) | Download GWOSC strain, generate SFTs with LALSuite, estimate the noise spectrum and inspect spectrograms. | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/andrew-l-miller/gwosc/blob/main/tutorials/make_SFTs.ipynb) |

The notebook uses PyFstat to read the SFTs. The command-line workflow below
uses LALSuite and does not require PyFstat.

## 1. Set up your environment

Follow the [installation instructions](../README.md#installation). You need
both the LALPulsar executable and its Python bindings. For example, with Conda:

```bash
conda create -n gwosc-sfts -c conda-forge \
    python=3.12 numpy requests pip hatchling lalpulsar python-lalpulsar
conda activate gwosc-sfts

# Run from the root of the gwosc repository
python -m pip install -e . --no-deps --no-build-isolation

which lalpulsar_MakeSFTs
python -c "import lalpulsar, gwosc_cw"
gwosc-cw make-sfts --help
```

## 2. Choose the times to analyse

We will use the example of a continuous-wave hardware injection in O3a.
A hardware injection is an artificial signal added to the detector itself
to test a search using real data.

In this example we use H1, starting at GPS 1238770818 (one week into O3a),
and generate one day of 1800-second SFTs around 145 Hz. The command uses
two GWOSC flags to select the data:

- `DATA`: times when strain data are available.
- `NO_CW_HW_INJ`: times when continuous-wave hardware injections are off.

We want the first set of times minus the second. This is the hardware-injection
selection, not a universal veto for every CW search. The two flags do not
guarantee that the resulting strain is free of glitches or other noise.

Prepare both flags once. Here we request 30 days so the same cache can serve
a one-day test or the full month later:

```bash
for flag in DATA NO_CW_HW_INJ; do
    gwosc-cw download-segments O3a H1 \
        --dataset O3a_4KHZ_R1 --flag "$flag" --public-only \
        --gps-start 1238770818 --gps-end 1241362818
done
```

The returned flags are saved in `segments/.gwosc-cache/`. If the required
interval is already cached, nothing is downloaded. For Livingston, repeat
this preparation with L1. The commands are normally run before submitting
jobs to a computing cluster so that workers can run without the GWOSC API.

## 3. Find the strain files

### Option A: Use public GWOSC files on CVMFS

Some LIGO/Virgo computing sites, including CNAF, expose public GWOSC strain
through CVMFS. Check that the files are available:

```bash
ls /cvmfs/gwosc.osgstorage.org/gwdata/O3a/strain.4k/frame.v1/H1/
```

If the directory exists, it can be used directly; the SFT command searches
all its subdirectories. You do not need to create a personal copy of all
the GWF files. CVMFS retrieves and caches file contents as needed. This
archive contains the public data release, not the proprietary detector strain.

If you prepared the segment cache on a laptop, copy that small directory
to the computing site (for example, through SCP) and use its actual location
with the `--cache-dir` option below.

### Option B: Download frames to your own computer

If CVMFS is not available, download the public frames for the same interval:

```bash
gwosc-cw download O3a_4KHZ_R1 H1 ./frames/H1 \
    --gps-start 1238770818 --gps-end 1238857218
```

Set `--frame-dir ./frames/H1` in the next command. For 30 days, extend the
download's GPS end time as well. Frames are large; only the SFT output is
narrowband. The downloader reuses existing nonempty files but does not
verify their checksums during that reuse.

## 4. Generate the SFTs

On a cluster with CVMFS, run a small test in the active environment:

```bash
gwosc-cw make-sfts O3a H1 \
    --gps-start 1238770818 --days 1 \
    --frame-dir /cvmfs/gwosc.osgstorage.org/gwdata/O3a/strain.4k/frame.v1/H1 \
    --cache-dir segments/.gwosc-cache \
    --sft-duration 1800 --start-freq 145 --band 1
```

For local frames use the same command, changing only the frame directory
(and cache path, if needed).

| Argument | Meaning |
|---|---|
| `O3a H1` | Observing run and detector |
| `--gps-start` | GPS start time of the analysis |
| `--days` | Number of 86400-second intervals to process |
| `--frame-dir` | Directory containing the 4 kHz R1 public GWF files |
| `--cache-dir` | Location of the cached segment information |
| `--sft-duration` | Length of each SFT in seconds |
| `--start-freq` | Lowest Fourier-bin frequency in Hz |
| `--band` | Width of the saved frequency band in Hz |
| `--outdir` | Optional custom output directory |

The current command supports H1 and L1 public 4 kHz R1 frames and applies the
hardware-injection mask described above. Both the starting frequency and
band width must align with the Fourier-bin spacing. It uses non-overlapping
SFTs, a Tukey window (parameter 0.001), a 7 Hz high-pass filter and frame
checksum verification. The Python interface below gives more control.

By default, the command is offline with respect to the GWOSC segment API;
a cache must cover the entire request. Use `--online-segments` to allow
a GWOSC segment query if a matching cache is missing.

Once one day works, change `--days 1` to `--days 30` (and ensure the frames
and cached flags cover 30 days). On a cluster, submit long runs through its
batch system rather than running them on the login node.

### Run many days in parallel with HTCondor (shared filesystem)

The default backend, `--backend shared`, is intended for sites such as CNAF.
For the international IGWN pool, use the distributed backend below instead.

On a cluster with a shared filesystem and CVMFS, use `gwosc-cw submit-sfts`
to prepare one independent batch job per usable day. There is no need to
write a submit file or GPS list by hand. For example, in the environment
where LALSuite and this package are installed:

```bash
gwosc-cw submit-sfts O3a H1 \
    --gps-start 1238770818 --days 30 \
    --frame-dir '/cvmfs/gwosc.osgstorage.org/gwdata/{run}/strain.4k/frame.v1/{detector}' \
    --cache-dir segments/.gwosc-cache \
    --sft-duration 1800 --start-freq 145 --band 1 \
    --accounting-group YOUR_ACCOUNTING_GROUP \
    --accounting-user YOUR_ACCOUNTING_USER
```

Change the two positional arguments to select the observing run and detector.
The placeholders `{run}`, `{detector}` (or `{ifo}`) in the frame path are
replaced automatically. The CVMFS path shown above is the default; a local
shared directory also works. The frame naming and segment selection
requirements are the same as for `make-sfts`.

The command prepares, but does not submit, a `daily.sub` file, a list of
daily GPS times and expected SFT counts (`days.txt`), a copy of the covering
segment cache and a log directory. The location is printed on screen. Set
`--job-dir` to choose a new directory yourself. All jobs write their
distinct daily subdirectories to the same analysis output directory.

Days with no complete SFTs are omitted, and existing days are validated
before being skipped. This means that after a failed campaign you can
prepare a new submission containing only the remaining days. With `--submit`
the command also checks the live HTCondor queue before preparing jobs. It
skips queued, running and held jobs with the same output directory and
GPS day, including jobs submitted by earlier versions of the command.
If the queue check fails, submission stops rather than risking duplicates.
Use `--check-queue` for the same check without submitting.

The check is a snapshot of a single scheduler. Do not launch simultaneous
submission commands for the same output, or manually submit an old job
list without checking the queue again.

| Additional option | Meaning |
|---|---|
| `--accounting-group`, `--accounting-user` | Your site's job accounting tags (required) |
| `--request-cpus` | CPU cores per job (default 1) |
| `--request-memory` | RAM in MB (default 4000) |
| `--request-disk` | Worker disk in MB (omit to use the site's default) |
| `--primary-unix-group` | Unix group (defaults to `CONDOR_SHARE` if set) |
| `--spool`, `--no-spool` | Enable or disable `condor_submit -spool` (automatic if `CONDOR_SHARE` is set) |
| `--schedd` | Scheduler name for both queue check and submission |
| `--check-queue` | Check existing queued jobs without submitting |
| `--batch-name` | Optional name shown in the job queue |
| `--max-jobs` | Limit preparation to the first N pending days, e.g. 1 for a pilot |
| `--submit` | Submit the prepared jobs immediately (otherwise only prepare files) |

CPU, memory and disk requests affect which workers can run a job. For
these narrowband SFTs, start with one CPU. The disk request is for the
worker's disk, not for the full strain archive on CVMFS. For example,
`--request-cpus 1 --request-memory 4000 --request-disk 1000` requests one
CPU, 4 GB of RAM and approximately 1 GB of disk. Omit the disk option if
you prefer the cluster's default. To investigate an idle job, use
`condor_q -better-analyze CLUSTER.PROCESS`.

On CNAF, the `htc` module sets `CONDOR_SHARE` and provides a shell alias
for `condor_submit`. Python cannot use that alias, so the command reads
the share automatically, writes `primary_unix_group` into the submit file
and enables spooling. You can also set the options explicitly, for
example `--primary-unix-group virgo --spool --schedd sn01-htc.cr.cnaf.infn.it`
if you belong to the Virgo group. On other clusters, use their own
settings or leave the CNAF-specific options unset.

To submit an already-prepared file manually, first make sure none of its
days have since been queued or completed. Replace the path with the one
printed by the command:

```bash
condor_submit -dry-run daily.dryrun /path/to/daily.sub
condor_submit /path/to/daily.sub
condor_q
```

The submit file uses the small installed `gwosc-cw` launcher as its executable,
rather than the much larger Python binary. This avoids CNAF's 10 MB input
file limit for the executable. Activate your environment before preparing
the jobs, and load the site's HTCondor module if required.

The jobs inherit the active environment and do not transfer input files.
Make sure the Python installation, repository, LALSuite executables, CVMFS,
cache and output directory are all accessible on worker nodes. This submit
interface currently expects paths without whitespace or special shell/Condor
characters. Use `--online-segments` only during preparation if needed; workers
always read the same local cache snapshot and never query the segment API.

### Run on the distributed IGWN pool (Caltech OSG access point)

On the distributed pool, a job can run at another computing centre. Its
worker does not necessarily see your home directory or the local CIT strain
archive. Use `--backend distributed` to send the small Python code archive and
segment snapshots with each job. The worker reads the public frame files
directly from CVMFS, uses a versioned IGWN Conda environment, and returns
only its validated daily SFT directory. No virtual environment or strain
frames are transferred from your home directory.

This backend is intended for access points supporting HTCondor file
transfers, including `ldas-osg.ligo.caltech.edu`. It requires HTCondor
support for `when_to_transfer_output = ON_SUCCESS`, and worker access to
the public GWOSC and IGWN software CVMFS repositories. The default
environment is `igwn-py312-20261216`; use `--igwn-env` to choose another
versioned environment (not the moving `igwn` alias).
The selected environment needs NumPy, requests, and LALPulsar (both Python
bindings and the `lalpulsar_MakeSFTs` executable).

The submit file asks HTCondor to match only workers that advertise both
required CVMFS repositories:

```condor
requirements = (TARGET.HAS_CVMFS_gwosc_osgstorage_org =?= true) && (TARGET.HAS_CVMFS_software_igwn_org =?= true)
```

Both attributes must be explicitly true. Workers with missing or false
attributes are excluded. The normal platform, resource, file-transfer
and pool requirements still apply. There is no fixed list of computing
centres. To see which sites currently advertise both repositories, run
this on the distributed access point:

```bash
condor_status -constraint '(HAS_CVMFS_gwosc_osgstorage_org =?= true) && (HAS_CVMFS_software_igwn_org =?= true)' -af GLIDEIN_Site | sort | uniq -c | sort -nr
```

The counts are advertised slots, not a guarantee of available CPUs or
readable frames. The access point itself does not have to mount the
GWOSC data repository: workers read the frames, not the submit host.
The shared-filesystem (CNAF) backend is unchanged.

Some sites advertise CVMFS but cannot read the frame contents. You can
temporarily exclude such a site or restrict jobs to selected sites.
These options apply only to the distributed backend:

| Option | Meaning |
|---|---|
| `--exclude-sites IN2P3` | Do not run on IN2P3 |
| `--include-sites NIKHEF,PIC` | Run only on Nikhef or PIC |
| `--max-retries 1` | Retry a failed exit at most once (two attempts total) |

Use the site names reported by `condor_status -af GLIDEIN_Site`. Lists
are comma-separated and case-insensitive; you can combine an include
list and a disjoint exclude list. Workers that do not advertise a known
site are excluded whenever either filter is requested. With no site
filter, matching is unchanged. With no retry option, HTCondor's site
default is unchanged; `--max-retries 0` disables automatic retries after
failed exits. Evictions or other infrastructure events may still result
in additional starts. Retry limits do not guarantee a different site on
the next attempt. Successful SFT transfer still requires exit code zero.

For example, if a site repeatedly fails, let outstanding jobs finish
and run the submission command again with `--exclude-sites IN2P3
--max-retries 1`. Keep exactly the same output directory and GPS grid.
The planner will validate and skip existing days and skip jobs already
in the queue. Do not submit the same work simultaneously from different
schedulers. These options affect newly prepared jobs only.

Check failure counts, rather than assuming that every job in the DONE
column was successful:

```bash
condor_history CLUSTER -af JobStatus ExitCode | sort | uniq -c
```

Replace `CLUSTER` with the numeric cluster ID. A completed job with
nonzero exit code failed; inspect its error log. Remove a site exclusion
once the problem is resolved. Do not permanently blacklist any site.


1. Connect to the distributed access point and activate the submit-side
   installation of this repository.

   ```bash
   ssh andrewlawrence.miller@ldas-osg.ligo.caltech.edu
   hostname -f
   condor_config_val COLLECTOR_HOST
   condor_version
   cd ~/codes/gwosc
   source ~/venvs/gwosc-sfts/bin/activate
   gwosc-cw submit-sfts --help
   ```

   Replace the example username and repository/virtual-environment paths
   with your own. If the package is not installed yet, create a virtual
   environment using the active IGWN environment and install it as described
   in section 1. The environment on the access point is used only for
   planning and validating returned SFTs; workers use CVMFS.

2. Cache both Livingston flags once for the full 30 days. If you already
   have the two covering JSON files, reuse them; no API request is needed.

   ```bash
   for flag in DATA NO_CW_HW_INJ; do
       gwosc-cw download-segments O3a L1 \
           --dataset O3a_4KHZ_R1 --flag "$flag" --public-only \
           --gps-start 1238770818 --gps-end 1241362818 \
           --cache-dir ~/gwosc-segment-cache
   done
   ```

3. Submit a single usable day as a pilot. Use a dedicated output location
   to avoid collisions with any CIT-local jobs submitted to another
   scheduler. The example accounting tag was used for test jobs at CIT;
   confirm the appropriate approved tag for the O3 CW analysis with your
   working group before running production.

   ```bash
   gwosc-cw submit-sfts O3a L1 \
       --backend distributed \
       --gps-start 1238770818 --days 30 \
       --frame-dir '/cvmfs/gwosc.osgstorage.org/gwdata/{run}/strain.4k/frame.v1/{detector}' \
       --cache-dir ~/gwosc-segment-cache \
       --outdir ~/igwn-sfts/O3a_L1_1238770818_1800s_145Hz_1Hz \
       --sft-duration 1800 --start-freq 145 --band 1 \
       --igwn-env igwn-py312-20261216 \
       --accounting-group ligo.dev.o4.cw.explore.test \
       --accounting-user andrewlawrence.miller \
       --request-cpus 1 --request-memory 4000 --request-disk 1000 \
       --max-jobs 1 --submit
   ```

   Omit `--submit` (optionally add `--check-queue`) to inspect the generated
   submit file without submitting. The full 30-day request here determines
   the segment coverage; `--max-jobs 1` selects only the first pending
   usable day. The default disk request for distributed jobs is 1000 MB.

4. Check the job with `condor_q` and inspect the output and error logs
   under the printed job directory. After completion check the exit code
   with `condor_history CLUSTER.PROCESS -af JobStatus ExitCode` (expect 4
   and 0). Check that the daily directory has returned:

   ```bash
   find ~/igwn-sfts/O3a_L1_1238770818_1800s_145Hz_1Hz -name '*.sft' | head
   ```

   Compare the pilot's coefficients, timestamps and frequency grid with
   a locally generated SFT set if available.

5. Submit the rest using the same command as step 3, **removing only
   `--max-jobs 1`**. It checks the live queue and revalidates returned days
   automatically. Jobs in idle, running, held, or output-transfer states
   are not resubmitted. The check covers the selected scheduler only;
   do not submit the same output from multiple schedulers simultaneously.

Each job transfers a small `source.zip` containing the Python packages
actually used by the planner, along with the two segment JSON files and a
shell wrapper. It activates CVMFS Conda inside the job, uses the same
`make-sfts` implementation, checks the expected count, and transfers the
day directory by name on successful exit. Worker-local temporary files,
source code and frames are not returned. The submit file uses no
`getenv = True`, `primary_unix_group`, or CNAF spooling. Do not supply
`--spool` or `--primary-unix-group` for distributed jobs.

An interrupted output transfer can leave an incomplete destination. If no
job is still queued for that day and validation fails, inspect the logs and
move the incomplete daily directory aside before resubmitting. Never
delete a directory while its job is still transferring. A failed execution
does not count as a completed day. Use `condor_q -better-analyze
CLUSTER.PROCESS` for scheduling problems and `condor_q CLUSTER.PROCESS -af
HoldReason` for held jobs. Check the job's error log for environment or
frame-read problems. At startup the worker prints its hostname and frame
directory, then checks that the directory exists and is readable and
searchable. If not, it exits with an error before generating SFTs.
The existing frame-coverage and checksum checks still apply: advertising
CVMFS or accessing the directory is not proof that every frame can be read.
Python output is unbuffered and the wrapper reports each major step, so
progress is written promptly. HTCondor may nonetheless deliver stdout and
stderr only after execution; `condor_tail` is not guaranteed to work on a
remote site.

The requirements and wrapper are written when a job description is
prepared. After updating the package, prepare a new job description rather
than reusing an old `daily.sub`. Jobs already submitted are not modified.
Keep the same `--outdir` and full GPS range to reuse the successful pilot
and avoid duplicate jobs.

See the [IGWN computing guide](https://computing.docs.ligo.org/guide/) and
[HTCondor file-transfer documentation](https://htcondor.readthedocs.io/en/latest/users-manual/file-transfer.html)
for more background.

## 5. What the command does and where the output goes

For each day, the command:

1. Selects stretches of usable data that can hold complete SFTs.
2. Locates frames overlapping the day, including frames spanning its edges,
   and checks that they cover those stretches.
3. Creates a frame list and a LALSuite cache describing the file paths.
4. Calls `lalpulsar_MakeSFTs` for each stretch. No SFT crosses a gap in the
   selected segments or a daily boundary.
5. Reads the generated SFTs back, checking the detector, count, timestamps,
   frequency grid, finite coefficients and nonzero data.
6. Publishes the daily output directory only after successful validation.

The example writes to:

```text
hardware_sfts/
└── O3a_H1_1238770818_1800s_145Hz_1Hz/
    └── 1238770818-1238857218/
        └── *.sft
```

List completed files with:

```bash
find hardware_sfts -name '*.sft'
du -sh hardware_sfts
```

Rerunning the same request validates and reuses completed days. If a day
failed it is not marked complete. The command never deletes the original
frame files. Do not run simultaneous jobs writing the same output directory.

One 1 Hz SFT contains 1800 complex coefficients of 8 bytes each. A month
with continuous data requires roughly 21 MB of coefficients per detector
(plus file headers); usually fewer SFTs are produced because of gaps and
the mask. You can archive the results and copy them back to your laptop:

```bash
tar -czf hardware_sfts.tar.gz hardware_sfts/
```

### Investigating smaller frame caches

Currently, each MakeSFTs invocation receives all frames overlapping its
GPS day, even when the chosen science stretch is short. LALSuite can
open a frame from the cache before reading the requested stretch. A bad
unrelated frame may therefore cause a failure. A smaller cache would
contain only the frames that overlap the actual stretch, including
frames crossing its boundaries.

We do not change the production cache here: the exact coefficients need
to be checked with real frames and the installed LALSuite version before
making that change. A separate diagnostic compares the current daily
cache with a stretch-only cache for the same interval, using identical
window, high-pass filter, checksum, frequency grid and FFT duration:

```bash
python -m make_sfts.compare_frame_caches O3a L1 \
    --frame-dir /loscdata/archive/O3a/O3a_4KHZ_R1/STRAIN_GWF/L1 \
    --day-start 1248879618 --gps-start 1248938388 --gps-end 1248943788 \
    --sft-duration 1800 --start-freq 145 --band 1
```

Run this in the same versioned IGWN environment on a machine where the
frames really are readable, with this repository installed. The example
directory is the CIT-local archive; change it to the available public
frame path if necessary. The test uses temporary files, validates both
sets of SFTs, and requires exact equality of every complex Fourier
coefficient. It does not write into the campaign output. Repeat with
different days, gaps, stretches crossing frame boundaries and other
SFT settings before adopting a new cache policy. A single PASS is
evidence for that test stretch only, not a universal equivalence proof.

## 6. Use the Python functions instead

The same high-level workflow is available in Python:

```python
from gwosc_cw.sfts import make_sfts_from_frames

day_dirs = make_sfts_from_frames(
    "O3a", "H1", 1238770818, 1, "./frames/H1",
    sft_duration=1800, start_freq=145, band=1,
)
```

For other analyses, use the lower-level functions directly. These do not automatically select science times or
exclude hardware-injection intervals; you must choose the stretches yourself.

For example, select the first complete 1800-second stretch of available
strain in the test day, using the cached DATA flag and a flat directory of
downloaded H1 frames:

```python
from gwosc_cw.creation import make_ffl
from gwosc_cw.sfts import make_cache_file, make_sfts
from gwosc_cw.segments import resolve_segments

science = resolve_segments(
    "O3a", "H1", 1238770818, 1238857218,
    dataset="O3a_4KHZ_R1", flag="DATA", public_only=True, offline=True,
)
gps_start = next(a for a, b in science.segments if b - a >= 1800)
gps_end = gps_start + 1800

make_ffl("./frames/H1", "H1.ffl", detector="H1", absolute=True)
make_cache_file("H1.ffl", "H1", "H1:GWOSC-4KHZ_R1_STRAIN", "H1.cache")

make_sfts(
    "H1.cache", gps_start, gps_end,
    start_freq=145, band=1,
    channel_name="H1:GWOSC-4KHZ_R1_STRAIN",
    sft_duration=1800, sft_write_path="./sfts",
    observing_run=3, use_micromamba=False,
)
```

This example uses DATA only. Apply any additional quality or injection
flags needed by your search and verify that the frames cover the selected
interval before running it. `make_ffl()` itself scans
only the directory passed to it, not nested folders; the high-level command
handles nested CVMFS frame directories separately.

The low-level `make_sfts()` supports other window or filter settings and
`dry_run=True` to print the LALSuite command without executing it.

## 7. Read the SFTs and search

Use LALSuite's Python interface to load the Fourier coefficients. A single
completed daily directory can be loaded like this:

```python
import lalpulsar

catalog = lalpulsar.SFTdataFind(
    "hardware_sfts/O3a_H1_1238770818_1800s_145Hz_1Hz/"
    "1238770818-1238857218/*.sft", None
)
multi_sfts = lalpulsar.LoadMultiSFTs(catalog, -1, -1)
```

At this point, data preparation is finished. The next step is to estimate the
noise, select peaks or use the power directly, correct for the detector's
motion as required, and perform the search. See
[PyHough](https://github.com/andrew-l-miller/pyhough) for examples.
