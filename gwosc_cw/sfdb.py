"""SFDB09 I/O. The native writer serializes prepared FFTs and stored spectra.

The C generator remains the production backend for strain conditioning,
AR spectral estimation and detector ephemerides.
"""
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
import struct
from io import BytesIO

import numpy as np
from create_sfdbs.read_sfdb import SFDBheader, sfdb_read_an_FFT

# Exact sequence of fwrite fields in pss_sfdb.c, not a padded C structure.
_FIELDS = (
    ("endian", "d"), ("detector", "i"), ("gps_sec", "i"), ("gps_nsec", "i"),
    ("tbase", "d"), ("firstfrind", "i"), ("nsamples", "i"), ("red", "i"),
    ("typ", "i"), ("n_flag", "f"), ("einstein", "f"), ("mjdtime", "d"),
    ("nfft", "i"), ("wink", "i"), ("normd", "f"), ("normw", "f"),
    ("frinit", "d"), ("tsamplu", "d"), ("deltanu", "d"),
    *((k, "d") for k in ("vx_eq", "vy_eq", "vz_eq", "px_eq", "py_eq", "pz_eq")),
    ("n_zeroes", "i"), ("sat_howmany", "d"),
    *((k, "d") for k in ("spare1", "spare2", "spare3")),
    *((k, "f") for k in ("spare4", "spare5", "spare6")),
    ("lavesp", "i"), ("spare8", "i"), ("spare9", "i"),
)


def _endian(endian):
    if endian not in ("<", ">"):
        raise ValueError("endian must be '<' or '>'")
    return endian


def write_sfdb_record(fid, header, tps, sps, sft, endian="<"):
    """Write one modern interferometer SFDB09 record to a binary file handle.

    Header may be a dict or an SFDBheader read from an existing file. All
    fields are required, including actual ephemerides, GPS/MJD and normalization.
    TPS and SPS are stored amplitude spectra, not squared PSD.
    The complex FFT is stored unnormalized as interleaved float32 real/imag.
    Does not calculate or reinterpret any supplied physical metadata.
    """
    endian = _endian(endian)
    h = dict(header) if isinstance(header, Mapping) else vars(header)
    missing = [name for name, _ in _FIELDS if name not in h]
    if missing:
        raise ValueError("Missing SFDB header fields: " + ", ".join(missing))
    if h["detector"] not in (1, 2, 3) or h["endian"] != 1:
        raise ValueError("Only modern interferometer SFDB09 records are supported")
    n, red, la = int(h["nsamples"]), int(h["red"]), int(h["lavesp"])
    if (n <= 0 or red <= 0 or la < 0 or not 0 <= h["gps_nsec"] < 10**9
            or not all(np.isfinite(h[k]) for k, _ in _FIELDS)
            or min(h[k] for k in ("tbase", "tsamplu", "deltanu", "normd", "normw")) <= 0):
        raise ValueError("Invalid SFDB header")
    if not np.isclose(h["deltanu"] * h["tbase"], 1, rtol=1e-6):
        raise ValueError("Inconsistent frequency spacing and FFT duration")
    lengths = (la or red, la or n//red, n)
    if lengths[1] <= 0:
        raise ValueError("Invalid stored spectrum length")
    arrays = []
    for a, length, dtype in zip((tps, sps, sft), lengths, ("f4", "f4", "c8")):
        if dtype == "f4" and np.iscomplexobj(a):
            raise ValueError("Stored amplitude spectra must be real")
        a = np.asarray(a, dtype=endian+dtype)
        if a.shape != (length,) or not np.all(np.isfinite(a)):
            raise ValueError("Invalid SFDB array shape or nonfinite values")
        if dtype == "f4" and np.any(a < 0):
            raise ValueError("Stored amplitude spectra must be nonnegative")
        arrays.append(a)
    packed = struct.pack(endian + "".join(fmt for _, fmt in _FIELDS),
                         *(h[k] for k, _ in _FIELDS))
    fid.write(packed)
    for a in arrays:
        fid.write(a.tobytes())


def iter_sfdb(path, *, want_sft=True, endian="<"):
    """Yield (header, tps, sps, sft) records; never silently ignore truncation."""
    _endian(endian)
    with Path(path).open("rb") as fid:
        while True:
            record = sfdb_read_an_FFT(fid, want_sft=want_sft, endian=endian)
            if record[0] == 0:
                break
            yield record


@dataclass(frozen=True)
class SFDBIndexEntry:
    offset: int
    gps_sec: int
    gps_nsec: int
    tbase: float
    nsamples: int
    firstfrind: int
    deltanu: float


def index_sfdb(path, *, endian="<"):
    """Index byte offsets without allocating complex master FFT arrays."""
    entries = []
    _endian(endian)
    with Path(path).open("rb") as fid:
        while True:
            offset = fid.tell()
            h, _, _, _ = sfdb_read_an_FFT(fid, want_sft=False, endian=endian)
            if h == 0:
                return entries
            entries.append(SFDBIndexEntry(offset, h.gps_sec, h.gps_nsec,
                                          h.tbase, h.nsamples, h.firstfrind, h.deltanu))


def validate_sfdb(path, *, endian="<"):
    """Read every FFT; check finite data, amplitude spectra and increasing epochs."""
    count, previous = 0, None
    for h, tps, sps, sft in iter_sfdb(path, endian=endian):
        epoch = (h.gps_sec, h.gps_nsec)
        if previous is not None and epoch <= previous:
            raise ValueError("Non-increasing FFT timestamps")
        if not all(np.all(np.isfinite(a)) for a in (tps,sps,sft)):
            raise ValueError("Nonfinite SFDB payload")
        if np.any(tps < 0) or np.any(sps < 0):
            raise ValueError("Negative stored amplitude spectrum")
        if (not all(np.isfinite(getattr(h,k)) and getattr(h,k) > 0
                    for k in ("normd","normw","tbase","deltanu","tsamplu"))
                or not 0 <= h.gps_nsec < 10**9
                or not np.isclose(h.tbase*h.deltanu,1,rtol=1e-6)):
            raise ValueError("Invalid SFDB normalization or time/frequency metadata")
        previous = epoch
        count += 1
    if not count:
        raise ValueError("Empty SFDB")
    return count


def verify_roundtrip(path, *, endian="<"):
    """Compare each real file record byte-for-byte after native read/write.

    Holds at most one record in memory; never creates another SFDB file.
    Intended for finite modern interferometer SFDBs.
    """
    count = 0
    _endian(endian)
    with Path(path).open("rb") as fid:
        while True:
            start = fid.tell()
            h, tps, sps, sft = sfdb_read_an_FFT(fid, endian=endian)
            if h == 0:
                break
            stop = fid.tell()
            buffer = BytesIO()
            write_sfdb_record(buffer, h, tps, sps, sft, endian=endian)
            fid.seek(start)
            if fid.read(stop-start) != buffer.getvalue():
                raise ValueError(f"SFDB round trip changed bytes at offset {start}")
            count += 1
    if not count:
        raise ValueError("Empty SFDB")
    return count
