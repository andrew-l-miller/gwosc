"""Package a small, offline SFT worker for the distributed IGWN pool."""
from importlib.util import find_spec
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED


def _snapshot_source(destination):
    """Transfer the Python source actually installed on the submit host.

    Include only Python modules, not frames, compiled SFDB tools, notebooks,
    virtual environments or the user's checkout metadata.
    """
    with ZipFile(destination, "w", compression=ZIP_DEFLATED) as archive:
        for package in ("gwosc_cw", "make_sfts", "create_sfdbs"):
            spec = find_spec(package)
            if spec is None or not spec.origin:
                raise RuntimeError(f"Cannot locate installed package {package}")
            root = Path(spec.origin).parent
            for path in sorted(root.rglob("*.py")):
                relative = path.relative_to(root)
                if any(p.startswith(".") or p == "__pycache__" for p in relative.parts):
                    continue
                archive.write(path, str(Path(package) / relative))


# No shared home, downloaded packages, or GWOSC API queries on the worker.
# Activate the pinned CVMFS environment inside the job rather than inheriting
# the access point's shell environment.
_WORKER = r"""#!/bin/bash
set -eo pipefail

run=$1
detector=$2
gps=$3
expected=$4
day=$5
frames=$6
duration=$7
frequency=$8
band=$9
env_name=${10}

cd "${_CONDOR_SCRATCH_DIR:-$PWD}"
echo "Worker: $(hostname) | GPS day: $day | Expected SFTs: $expected"
echo "Frame directory: $frames"
if [[ ! -d "$frames" || ! -r "$frames" || ! -x "$frames" ]]; then
    echo "ERROR: Frame directory is missing or inaccessible on this worker: $frames" >&2
    exit 1
fi
echo "Activating IGWN environment: $env_name"
source /cvmfs/software.igwn.org/conda/etc/profile.d/conda.sh
conda activate "/cvmfs/software.igwn.org/conda/envs/$env_name"
export PYTHONNOUSERSITE=1
export PYTHONUNBUFFERED=1
unset PYTHONPATH
echo "Unpacking transferred Python source"
python -m zipfile -e source.zip source
export PYTHONPATH="$PWD/source"
command -v lalpulsar_MakeSFTs
python -c 'import lalpulsar, gwosc_cw; print("LALPulsar and GWOSC imports OK")'

# The existing implementation validates every SFT before creating $day.
echo "Starting SFT generation for $day"
python -m gwosc_cw.cli make-sfts "$run" "$detector" \
    --gps-start "$gps" --days 1 --frame-dir "$frames" \
    --cache-dir segments --outdir . --sft-duration "$duration" \
    --start-freq "$frequency" --band "$band"

# Also check the independently planned count before HTCondor transfers output.
python - "$day" "$expected" <<'CHECK'
import sys
import lalpulsar
catalog = lalpulsar.SFTdataFind(sys.argv[1] + "/*.sft", None)
if catalog.length != int(sys.argv[2]):
    raise RuntimeError(f"Expected {sys.argv[2]} SFTs, got {catalog.length}")
print(f"Validated output for transfer: {sys.argv[1]} ({catalog.length} SFTs)")
CHECK
"""


def distributed_requirements(include_sites=None, exclude_sites=None):
    """Build one ClassAd expression, using only validated site names."""
    def parse_sites(value):
        if value is None:
            return []
        if not isinstance(value, str):
            raise ValueError("Site filters must be comma-separated names")
        names = [name.strip() for name in value.split(",")]
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
               for name in names):
            raise ValueError("Invalid site name; use comma-separated GLIDEIN_Site names")
        return list(dict.fromkeys(name.upper() for name in names))

    include, exclude = parse_sites(include_sites), parse_sites(exclude_sites)
    if set(include) & set(exclude):
        raise ValueError("A site cannot be both included and excluded")
    clauses = [
        "(TARGET.HAS_CVMFS_gwosc_osgstorage_org =?= true)",
        "(TARGET.HAS_CVMFS_software_igwn_org =?= true)",
    ]
    if include or exclude:
        # Fail closed for a worker with no known site when filtering by site.
        clauses.extend(['isString(TARGET.GLIDEIN_Site)', '(TARGET.GLIDEIN_Site =!= "")'])
    if include:
        clauses.append(f'(stringListIMember(TARGET.GLIDEIN_Site, "{",".join(include)}", ",") =?= true)')
    if exclude:
        clauses.append(f'(stringListIMember(TARGET.GLIDEIN_Site, "{",".join(exclude)}", ",") =?= false)')
    return " && ".join(clauses)


def write_distributed_submit(job_dir, outdir, frame_dir, snapshot, manifest,
                             logs, run, detector, start_freq, band, sft_duration,
                             accounting_group, accounting_user, batch_name,
                             request_cpus, request_memory, request_disk, igwn_env,
                             *, include_sites=None, exclude_sites=None, max_retries=None):
    """Return one submit description; inputs and outputs use HTCondor transfer."""
    requirements = distributed_requirements(include_sites, exclude_sites)
    retries = "" if max_retries is None else f"max_retries = {max_retries}\n"
    source = job_dir / "source.zip"
    _snapshot_source(source)
    worker = job_dir / "run_sfts.sh"
    worker.write_text(_WORKER)
    worker.chmod(0o755)
    sub = job_dir / "daily.sub"
    # HTCondor and the access point still append their usual constraints.
    sub.write_text(f"""universe = vanilla
accounting_group = {accounting_group}
accounting_group_user = {accounting_user}
batch_name = {batch_name}

executable = {worker}
arguments = {run} {detector} $(gps) $(expected) $(day) {frame_dir} {sft_duration} {start_freq} {band} {igwn_env}
initialdir = {outdir}

should_transfer_files = YES
when_to_transfer_output = ON_SUCCESS
success_exit_code = 0
{retries}transfer_input_files = {source},{snapshot}
transfer_output_files = $(day)

requirements = {requirements}

request_cpus = {request_cpus}
request_memory = {request_memory}MB
request_disk = {request_disk}MB
+ExpectedSFTs = $(expected)
+GWOSCSFTOutputDir = "{outdir}"
+GWOSCSFTGPS = $(gps)

output = {logs}/{detector}_$(gps)_$(Cluster).$(Process).out
error = {logs}/{detector}_$(gps)_$(Cluster).$(Process).err
log = {logs}/{detector}_$(gps)_$(Cluster).$(Process).log

queue gps, expected, day from {manifest}
""")
    return sub
