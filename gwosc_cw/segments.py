"""Resolve science segments locally, or obtain a complete request from GWOSC.

The legacy SFDB readers remain unchanged. Resolution is an explicit preparation
step, not a network request inside a search job.
"""
from dataclasses import dataclass
import json
import hashlib
import logging
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Optional, Tuple

from create_sfdbs.convert_sciseg_file import (load_sciseg_file, convert_sciseg_file,
                                               time_in_science)

__all__ = ["load_sciseg_file", "convert_sciseg_file", "time_in_science",
           "merge_segments", "intersect_segments", "subtract_segments", "resolve_segments",
           "resolve_analysis_segments",
           "export_segments", "ResolvedSegments"]

LOG = logging.getLogger(__name__)

# Archive release bounds (O4a/b include earlier public engineering segments).
# Supply explicit GPS limits when only the observing period is wanted.
_RELEASES = {
    "O4a": (1368195220, 1389456018),
    "O4b": (1396417050, 1422118818),
    "O4c": (1422118818, 1447516818),
}


def _integer(value):
    if isinstance(value, bool) or int(value) != value:
        raise ValueError("GPS segment bounds must be integer seconds")
    return int(value)


def _bounds(start, end):
    start, end = _integer(start), _integer(end)
    if start >= end:
        raise ValueError("GPS start must precede GPS end")
    return start, end


def merge_segments(rows, start=None, end=None):
    """Union half-open intervals, optionally clipping to [start, end)."""
    if (start is None) != (end is None):
        raise ValueError("Specify both clipping bounds")
    if start is not None:
        start, end = _bounds(start, end)
    intervals = []
    for a, b in rows:
        a, b = _bounds(a, b)
        if start is not None:
            a, b = max(a, start), min(b, end)
        if a < b:
            intervals.append((a, b))
    result = []
    for a, b in sorted(intervals):
        if result and a <= result[-1][1]:
            result[-1] = (result[-1][0], max(b, result[-1][1]))
        else:
            result.append((a, b))
    return tuple(result)


def intersect_segments(left, right):
    """Intersection of two sets of half-open science intervals."""
    left, right = merge_segments(left), merge_segments(right)
    i = j = 0
    result = []
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        if max(a, c) < min(b, d):
            result.append((max(a, c), min(b, d)))
        if b <= d:
            i += 1
        else:
            j += 1
    return tuple(result)



def subtract_segments(left, right):
    """Return the union of left minus right, as sorted half-open intervals.

    Inputs may be unsorted, overlapping or adjacent. GPS bounds are
    integer seconds, following merge_segments and intersect_segments.
    """
    left, right = merge_segments(left), merge_segments(right)
    result = []
    j = 0
    for a, b in left:
        cursor = a
        while j < len(right) and right[j][1] <= cursor:
            j += 1
        while j < len(right) and right[j][0] < b:
            x, y = right[j]
            if cursor < x:
                result.append((cursor, x))
            cursor = max(cursor, y)
            if cursor >= b:
                break
            j += 1
        if cursor < b:
            result.append((cursor, b))
    return tuple(result)


def _read_local(path):
    # Legacy LVK segment tables sometimes start with INI FIN.
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        fields = line.split()
        if not fields or line.lstrip().startswith("#") or fields == ["INI", "FIN"]:
            continue
        try:
            if len(fields) != 2:
                raise ValueError("expected two columns")
            rows.append(tuple(map(int, fields)))
        except ValueError as exc:
            raise ValueError(f"{path}:{number}: invalid science segment") from exc
    return merge_segments(rows)


@dataclass(frozen=True)
class ResolvedSegments:
    segments: Tuple[Tuple[int, int], ...]
    run: str
    detector: str
    requested_flag: str
    flag: str
    dataset: str
    start: int
    end: int
    source: str
    path: Path
    coverage: Tuple[int, int]

    @property
    def livetime(self):
        return sum(b-a for a, b in self.segments)


def _atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
            stream.close()
            temp.replace(path)
        finally:
            if temp.exists():
                temp.unlink()


def _flag_compatible(actual, requested, detector):
    science = {detector+"_DATA", detector+"_CW_CAT1"}
    # LVK AnalysisReadyMinusVetoes is a distinct local policy, not asserted
    # identical to the public flags. It is only a local science-data option.
    return actual == requested or (requested in science and
                                    actual in ("AnalysisReadyMinusVetoes", "local-science"))


def _local_candidates(directory, run, detector):
    site = detector[0]
    specific = [directory/f"Science{site}_{run}.txt"]
    specific.extend(sorted(directory.glob(f"segs{detector}AnalysisReadyMinusVetoes_{run}_*.txt")))
    whole = sorted(directory.glob(f"segs{detector}AnalysisReadyMinusVetoes_O4_C*_*.txt"))
    if run.startswith("O4"):
        specific.extend(whole)
    return list(dict.fromkeys(p for p in specific if p.is_file()))


def _local_result(path, run, detector, flag, dataset, start, end, coverage, local_flag):
    rows = _read_local(path)
    sidecar = path.with_name(path.name+".json")
    if sidecar.exists():
        meta = json.loads(sidecar.read_text())
        if meta["detector"] != detector or meta["run"] != run:
            return None
        if meta.get("sha256") != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError(f"File content does not match coverage metadata: {path}")
        actual = meta["flag"]
        if actual not in ("AnalysisReadyMinusVetoes", "local-science") and meta["dataset"] != dataset:
            return None
        known = _bounds(*meta["coverage"])
        if coverage is not None and tuple(coverage) != known:
            raise ValueError(f"Explicit coverage conflicts with {sidecar}")
        if local_flag is not None and actual != local_flag:
            raise ValueError(f"Explicit flag conflicts with {sidecar}")
    else:
        actual = local_flag or ("AnalysisReadyMinusVetoes"
                                if "AnalysisReadyMinusVetoes" in path.name else "local-science")
        # First/last good data do NOT establish coverage of observing-run
        # boundary gaps. A legacy list is assumed complete only between its
        # first and last recorded science segments.
        known = _bounds(*coverage) if coverage is not None else (
            (rows[0][0], rows[-1][1]) if rows else None)
    if not _flag_compatible(actual, flag, detector):
        return None
    if known is None or known[0] > start or known[1] < end:
        return None
    # Declared coverage may be narrower than a full-O4 file; clip to request.
    return ResolvedSegments(merge_segments(rows, start, end), run, detector,
                            flag, actual, dataset, start, end, "local", path, known)


def _fetch_gwosc(dataset, flag, start, end):
    # Dataset-specific public API, tested against the O4c release. Reuse the
    # existing requests dependency; no GWOSC client install is required offline.
    import requests
    url = (f"https://gwosc.org/timeline/segments/json/{dataset}/{flag}/"
           f"{start}/{end-start}/")
    response = requests.get(url, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if (payload["id"], payload["dataset"], payload["start"], payload["end"]) != (
            flag, dataset, start, end):
        raise ValueError("GWOSC returned a different dataset, flag or GPS range")
    # Do not treat a missing/skipped response as a valid empty segment list.
    rows = payload["segments"]
    if not isinstance(rows, list):
        raise ValueError("GWOSC segments must be a list")
    return merge_segments(rows, start, end)


def _cache_result(path, run, detector, flag, dataset, start, end):
    meta = json.loads(path.read_text())
    if (meta["run"], meta["detector"], meta["flag"], meta["dataset"]) != (
            run, detector, flag, dataset):
        return None
    a, b = _bounds(*meta["coverage"])
    rows = merge_segments(meta["segments"])
    if any(x < a or y > b for x, y in rows):
        raise ValueError(f"Cached segments outside declared range: {path}")
    if a <= start and b >= end:
        return ResolvedSegments(merge_segments(rows, start, end), run, detector,
                                flag, flag, dataset, start, end, "cache", path, (a,b))
    return None


def resolve_segments(run, detector, start=None, end=None, *, flag="CW_CAT1",
                     dataset=None, segment_dir="segments", cache_dir=None,
                     local_file=None, local_coverage=None, local_flag=None,
                     offline=False, public_only=False):
    """Return one complete science mask and its provenance, with no source mixing.

    Local files win, then a covering cache, then a single public API query for
    the entire requested interval. For a legacy file, explicitly declare its
    coverage to include leading/trailing non-science gaps. An arbitrary local
    mask is never substituted for a custom GWOSC flag without an explicit flag
    declaration. Unknown runs require explicit bounds and a dataset.
    """
    if detector not in ("H1", "L1", "V1", "K1"):
        raise ValueError("Use detector H1, L1, V1 or K1")
    if not re.fullmatch(r"[A-Za-z0-9_]+", run):
        raise ValueError("Invalid run")
    if start is None and end is None and run in _RELEASES:
        start, end = _RELEASES[run]
    if start is None or end is None:
        raise ValueError("Supply both GPS start and end")
    start, end = _bounds(start, end)
    if dataset is None:
        if run not in _RELEASES:
            raise ValueError("Supply an explicit GWOSC dataset for this run")
        dataset = run+"_4KHZ_R1"
    if dataset == run+"_4KHZ_R1" and run in _RELEASES:
        a,b = _RELEASES[run]
        if not a <= start < end <= b:
            raise ValueError("Requested GPS range is outside the dataset release")
    if not re.fullmatch(r"[A-Za-z0-9_]+", dataset):
        raise ValueError("Invalid GWOSC dataset")
    if not flag.startswith(detector+"_"):
        if re.match(r"^[A-Z][0-9]_", flag):
            raise ValueError("Flag does not match detector")
        flag = detector+"_"+flag
    if not re.fullmatch(r"[A-Za-z0-9_]+", flag):
        raise ValueError("Invalid GWOSC flag")
    if local_coverage is not None or local_flag is not None:
        if local_file is None:
            raise ValueError("Explicit local coverage/flag requires --local-file")
    if public_only and local_file is not None:
        raise ValueError("Cannot combine public-only with an explicit local file")
    directory = Path(segment_dir)
    if not public_only:
        candidates = [Path(local_file)] if local_file is not None else _local_candidates(directory,run,detector)
        for path in candidates:
            result = _local_result(path, run, detector, flag, dataset, start, end,
                                   local_coverage, local_flag)
            if result is not None:
                LOG.info("Using local segments (%s): %s", result.flag, path)
                return result
            LOG.warning("Local file lacks verified coverage or matching flag: %s", path)

    cache = Path(cache_dir) if cache_dir is not None else directory/".gwosc-cache"
    prefix = f"{run}_{dataset}_{flag}_"
    for path in sorted(cache.glob(prefix+"*.json")):
        result = _cache_result(path, run, detector, flag, dataset, start, end)
        if result is not None:
            LOG.info("Using cached GWOSC segments: %s", path)
            return result
    if offline:
        raise FileNotFoundError(f"No covering local or cached mask for {flag} [{start}, {end})")
    LOG.info("Fetching complete GWOSC range for %s [%s, %s)", flag, start, end)
    rows = _fetch_gwosc(dataset, flag, start, end)
    path = cache/f"{prefix}{start}_{end}.json"
    _atomic_json(path, dict(run=run, detector=detector, flag=flag, dataset=dataset,
                            coverage=[start,end], segments=rows))
    return ResolvedSegments(rows, run, detector, flag, flag, dataset, start, end,
                            "gwosc", path, (start,end))



def resolve_analysis_segments(run, detector, gps_start, gps_end, *,
                              selection="science", dataset=None,
                              cache_dir="segments/.gwosc-cache", offline=False):
    """Return (science, selected) public GWOSC half-open GPS intervals.

    science: DATA (no hardware-injection selection).
    hardware_injection: DATA minus NO_CW_HW_INJ.
    no_hardware_injection: DATA intersect NO_CW_HW_INJ.
    Only DATA is needed for the first mode. Missing flag coverage raises
    an error rather than being treated as an empty flag.
    """
    if selection not in ("science", "hardware_injection", "no_hardware_injection"):
        raise ValueError("Unknown analysis segment selection: " + str(selection))
    dataset = dataset if dataset is not None else f"{run}_4KHZ_R1"

    def get_mask(flag):
        return resolve_segments(run, detector, gps_start, gps_end,
                                dataset=dataset, flag=flag,
                                cache_dir=cache_dir, offline=offline,
                                public_only=True).segments

    science = get_mask("DATA")
    if selection == "science":
        return science, science
    off = get_mask("NO_CW_HW_INJ")
    selected = (subtract_segments(science, off) if selection == "hardware_injection"
                else intersect_segments(science, off))
    return science, selected


def export_segments(result, output):
    """Write a new two-column file plus coverage/provenance sidecar; no overwrite."""
    output = Path(output)
    sidecar = output.with_name(output.name+".json")
    if output.exists() or sidecar.exists():
        raise FileExistsError(f"Refusing to overwrite {output} or {sidecar}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        for a,b in result.segments:
            stream.write(f"{a} {b}\n")
    # Output contains only the clipped requested interval, even if its source
    # had wider coverage. Store the actual flag, not the requested alias.
    _atomic_json(sidecar, dict(run=result.run, detector=result.detector,
                              dataset=result.dataset, flag=result.flag,
                              requested_flag=result.requested_flag,
                              coverage=[result.start,result.end],
                              source=result.source, source_path=str(result.path),
                              sha256=hashlib.sha256(output.read_bytes()).hexdigest()))
    return output
