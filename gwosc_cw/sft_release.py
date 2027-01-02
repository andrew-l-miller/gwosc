"""Package and reuse validated public GWOSC SFTs with their segment masks."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

from .segments import resolve_analysis_segments, resolve_segments
from .sfts import prepare_sfts_from_downloads, _daily_stretches

DAY = 86400
SELECTIONS = ("science", "hardware_injection", "no_hardware_injection")


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _settings(run, detector, gps_start, n_days, selection, sft_duration, start_freq, band):
    if (not re.fullmatch(r"O[0-9]+[a-z]?", run) or detector not in ("H1", "L1")
            or selection not in SELECTIONS or not isinstance(n_days, int) or n_days <= 0
            or not isinstance(gps_start, int) or gps_start < 0
            or not isinstance(sft_duration, int) or sft_duration <= 0):
        raise ValueError("Invalid release settings")
    return dict(run=run, detector=detector, gps_start=gps_start, n_days=n_days,
                selection=selection, sft_duration=sft_duration,
                start_freq=float(start_freq), band=float(band))


def _validate(settings, outdir, cache_dir):
    """Use the existing offline mask resolver and daily SFT validator."""
    args = settings.copy()
    science, usable = resolve_analysis_segments(
        args["run"], args["detector"], args["gps_start"],
        args["gps_start"] + args["n_days"] * DAY, selection=args["selection"],
        cache_dir=cache_dir, offline=True)
    days = prepare_sfts_from_downloads(
        **args, outdir=outdir, usable_segments=usable, download_missing=False,
        offline=True, cache_dir=cache_dir)
    return science, usable, days


def _count_sfts(settings, usable):
    start = settings["gps_start"]
    duration = settings["sft_duration"]
    return sum((b-a)//duration
               for day in range(start, start + settings["n_days"]*DAY, DAY)
               for a,b in _daily_stretches(usable, day, day+DAY, duration))


def create_sft_release(archive, run, detector, gps_start, n_days, *,
                       outdir, cache_dir, selection="science",
                       sft_duration=1800, start_freq=145.0, band=1.0,
                       expected_count=None):
    """Validate local SFTs and write a ZIP plus a SHA256 sidecar; no network.

    Only selected daily .sft files and the corresponding public flags are
    included. Raw frames, scratch files and unrelated days are never packed.
    """
    settings = _settings(run, detector, gps_start, n_days, selection,
                         sft_duration, start_freq, band)
    archive = Path(archive).expanduser().resolve()
    checksum = archive.with_name(archive.name + ".sha256")
    if archive.suffix != ".zip":
        raise ValueError("Release archive must end in .zip")
    if archive.exists() or checksum.exists():
        raise FileExistsError("Choose a new archive name; refusing to overwrite a release")
    _, usable, days = _validate(settings, outdir, cache_dir)
    n_sfts = _count_sfts(settings, usable)
    if expected_count is not None and n_sfts != expected_count:
        raise ValueError(f"Expected {expected_count} SFTs, validated {n_sfts}")
    files = [(p, f"sfts/{d.name}/{p.name}") for d in days
             for p in sorted(d.glob("*.sft"))]
    if any(p.is_symlink() or not p.is_file() for p, _ in files):
        raise ValueError("Release must contain regular SFT files")
    end = gps_start + n_days * DAY
    dataset = f"{run}_4KHZ_R1"
    flags = ["DATA"] if selection == "science" else ["DATA", "NO_CW_HW_INJ"]
    manifest = dict(schema=1, settings=settings, dataset=dataset, n_sfts=n_sfts,
                    n_files=len(files), n_days_with_sfts=len(days),
                    source="Gravitational Wave Open Science Center (https://gwosc.org/)",
                    license="CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
                    processing="Narrowband SFTs derived from public strain; not official GWOSC SFTs")
    archive.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".sft-release-", dir=archive.parent) as tmp:
        temp = Path(tmp)/archive.name
        with ZipFile(temp, "w", compression=ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, indent=2)+"\n")
            for flag in flags:
                result = resolve_segments(run, detector, gps_start, end,
                    dataset=dataset, flag=flag, cache_dir=cache_dir,
                    offline=True, public_only=True)
                name = f"{run}_{dataset}_{result.flag}_{gps_start}_{end}.json"
                z.writestr("segments/"+name, json.dumps(dict(
                    run=run, detector=detector, dataset=dataset, flag=result.flag,
                    coverage=[gps_start,end], segments=result.segments), indent=2)+"\n")
            for path, name in files:
                z.write(path, name)
        digest = _sha256(temp)
        temp.rename(archive)
        checksum.write_text(f"{digest}  {archive.name}\n")
    print(f"Packaged {n_sfts} SFTs in {len(days)} days: {archive}")
    return archive


def _fetch(url, target):
    """Stream an HTTPS asset, or copy a local archive for offline testing."""
    print(f"Fetching {url}", flush=True)
    if str(url).startswith("https://"):
        with urlopen(str(url), timeout=120) as response, target.open("wb") as dest:
            shutil.copyfileobj(response, dest)
    else:
        shutil.copyfile(Path(url), target)


def _unpack(archive, staging):
    """Accept only the release layout; never use extractall on untrusted ZIPs."""
    seen = set()
    with ZipFile(archive) as z:
        for entry in z.infolist():
            path = PurePosixPath(entry.filename)
            parts = path.parts
            valid = (entry.filename == "manifest.json"
                     or (len(parts) == 2 and parts[0] == "segments"
                         and re.fullmatch(r"[A-Za-z0-9_.-]+\.json", parts[1]))
                     or (len(parts) == 3 and parts[0] == "sfts"
                         and re.fullmatch(r"\d+-\d+", parts[1])
                         and re.fullmatch(r"[A-Za-z0-9_.+-]+\.sft", parts[2])))
            if (not valid or entry.is_dir() or path.is_absolute()
                    or entry.filename != path.as_posix() or entry.filename in seen):
                raise ValueError(f"Unexpected release ZIP member: {entry.filename}")
            seen.add(entry.filename)
            dest = staging.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(entry) as src, dest.open("xb") as dst:
                shutil.copyfileobj(src, dst)


def _check_compatible(request, full):
    for key in ("run", "detector", "selection", "sft_duration", "start_freq", "band"):
        if request[key] != full[key]:
            raise ValueError(f"Release does not match requested {key}; use frames or another release")
    offset = request["gps_start"] - full["gps_start"]
    if offset < 0 or offset % DAY or offset//DAY + request["n_days"] > full["n_days"]:
        raise ValueError("Requested days are not aligned with and covered by this release")


def _same_day(left, right):
    """Avoid silently mixing two different versions of existing SFT data."""
    a = {p.name: _sha256(p) for p in left.glob("*.sft")}
    b = {p.name: _sha256(p) for p in right.glob("*.sft")}
    return a == b


def prepare_sfts_from_release(run, detector, gps_start, n_days, *, release_url,
                              outdir, cache_dir, selection="science",
                              sft_duration=1800, start_freq=145.0, band=1.0):
    """Return science segments, selected segments and validated day directories.

    Try local SFTs and local masks first. If incomplete, fetch the release
    ZIP and its .sha256, verify and validate before installing missing days.
    Never download strain or query GWOSC, and never overwrite existing SFTs.
    release_url can also be a local ZIP path.
    """
    request = _settings(run, detector, gps_start, n_days, selection,
                        sft_duration, start_freq, band)
    outdir = Path(outdir).expanduser().resolve()
    cache_dir = Path(cache_dir).expanduser().resolve()
    try:
        return _validate(request, outdir, cache_dir)
    except FileNotFoundError:
        pass
    outdir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".sft-release-", dir=outdir.parent) as tmp:
        tmp = Path(tmp)
        archive, checksum = tmp/"release.zip", tmp/"release.sha256"
        _fetch(str(release_url)+".sha256", checksum)
        fields = checksum.read_text().split()
        digest = fields[0] if fields else ""
        if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise ValueError("Invalid release checksum")
        _fetch(release_url, archive)
        if _sha256(archive) != digest.lower():
            raise ValueError("Release SHA256 mismatch; no data installed")
        stage = tmp/"unpacked"
        _unpack(archive, stage)
        manifest = json.loads((stage/"manifest.json").read_text())
        if manifest["schema"] != 1:
            raise ValueError("Unsupported release manifest")
        full = _settings(**manifest["settings"])
        if manifest["dataset"] != f"{full['run']}_4KHZ_R1":
            raise ValueError("Release dataset does not match manifest settings")
        _check_compatible(request, full)
        science, usable, days = _validate(full, stage/"sfts", stage/"segments")
        if (_count_sfts(full, usable) != manifest["n_sfts"]
                or len(days) != manifest["n_days_with_sfts"]
                or sum(len(list(d.glob("*.sft"))) for d in days) != manifest["n_files"]
                or set((stage/"sfts").iterdir()) != set(days)):
            raise ValueError("Release manifest counts do not match validated data")
        # Preflight all existing days and masks before publishing anything.
        for d in days:
            target = outdir/d.name
            if target.exists() and (not target.is_dir() or not _same_day(target, d)):
                raise ValueError(f"Existing day differs from release: {target}; choose a separate outdir")
        for p in (stage/"segments").glob("*.json"):
            target = cache_dir/p.name
            if target.exists() and json.loads(target.read_text()) != json.loads(p.read_text()):
                raise ValueError(f"Existing segment cache differs from release: {target}")
        # Reject conflicting covering masks even when their filenames differ.
        # Check independently: the absence of DATA must not hide a different
        # NO_CW_HW_INJ cache, or vice versa.
        flags = ["DATA"] if selection == "science" else ["DATA", "NO_CW_HW_INJ"]
        for config in (full, request):
            start = config["gps_start"]
            end = start + config["n_days"]*DAY
            for flag in flags:
                params = dict(dataset=manifest["dataset"], flag=flag,
                              offline=True, public_only=True)
                released = resolve_segments(run, detector, start, end,
                                            cache_dir=stage/"segments", **params)
                try:
                    existing = resolve_segments(run, detector, start, end,
                                                cache_dir=cache_dir, **params)
                except FileNotFoundError:
                    continue
                if existing.segments != released.segments:
                    raise ValueError("Existing segment mask differs from release; choose a separate cache_dir")
        outdir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        for p in (stage/"segments").glob("*.json"):
            target = cache_dir/p.name
            if not target.exists():
                with target.open("x") as stream:
                    stream.write(p.read_text())
        for d in days:
            target = outdir/d.name
            if not target.exists():
                d.rename(target)
    # Validate the requested subset with the installed masks and data.
    return _validate(request, outdir, cache_dir)


def main():
    parser = argparse.ArgumentParser(description="Package existing validated GWOSC SFTs")
    parser.add_argument("archive")
    parser.add_argument("run")
    parser.add_argument("detector")
    parser.add_argument("--gps-start", type=int, required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--outdir", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--selection", choices=SELECTIONS, required=True)
    parser.add_argument("--sft-duration", type=int, default=1800)
    parser.add_argument("--start-freq", type=float, default=145.)
    parser.add_argument("--band", type=float, default=1.)
    parser.add_argument("--expected-count", type=int)
    args = vars(parser.parse_args())
    args["n_days"] = args.pop("days")
    create_sft_release(**args)


if __name__ == "__main__":
    main()
