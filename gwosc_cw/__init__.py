"""Standalone GW data preparation and SFDB/SFT I/O (not the official gwosc API)."""
from .sfdb import SFDBheader, sfdb_read_an_FFT, write_sfdb_record, iter_sfdb, index_sfdb

__all__ = ["SFDBheader", "sfdb_read_an_FFT", "write_sfdb_record", "iter_sfdb", "index_sfdb"]
