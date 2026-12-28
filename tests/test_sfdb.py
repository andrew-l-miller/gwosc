"""Independent binary layout, normalization, and C wrapper regressions."""
from io import BytesIO
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from gwosc_cw.sfdb import (sfdb_read_an_FFT, write_sfdb_record, index_sfdb,
                           validate_sfdb, iter_sfdb, verify_roundtrip)
from gwosc_cw.sfts import fft_from_strain
from gwosc_cw.creation import create_sfdb
from create_sfdbs.read_sfdb import sfdb_read_an_FFT as old_reader


def fixture(endian="<", lavesp=2, gps=1368983715):
    """Independent C fwrite layout (see pss_sfdb.c); nonzero position/velocity."""
    pack = lambda fmt, *a: struct.pack(endian+fmt, *a)
    raw = b"".join([
        pack("diiidii", 1, 2, gps, 250000000, 2., 0, 8),
        pack("iiffdii", 2, 0, 0., 0., 60000., 1, 0),
        pack("ffddd", .0625, 1., 0., .125, .5),
        pack("dddddd", .0001, .0002, .0003, 100., 200., 300.),
        pack("iddddfffiii", 0, 0., 0., 0., 0., 0., 0., 0., lavesp, 7, 0),
    ])
    tps = np.arange(1, (lavesp or 2)+1,dtype=float)
    sps = np.arange(2, (lavesp or 4)+2,dtype=float)
    sft = np.arange(8) + 1j*np.arange(8)[::-1]
    return (raw + tps.astype(endian+"f4").tobytes()
            + sps.astype(endian+"f4").tobytes()
            + sft.astype(endian+"c8").tobytes())


class TestSFDB(unittest.TestCase):
    def test_binary_roundtrip(self):
        self.assertIs(old_reader, sfdb_read_an_FFT)
        for endian in ("<", ">"):
            for lavesp in (0, 2):
                raw = fixture(endian, lavesp)
                f = BytesIO(raw)
                h, tps, sps, sft = sfdb_read_an_FFT(f,endian=endian)
                self.assertEqual(h.gps_nsec,250000000)
                self.assertEqual(h.spare8,7)
                self.assertAlmostEqual(h.vx_eq,.0001)
                np.testing.assert_array_equal(sft,np.arange(8)+1j*np.arange(8)[::-1])
                self.assertEqual(sfdb_read_an_FFT(f,endian=endian),(0,0,0,0))
                out = BytesIO()
                write_sfdb_record(out,h,tps,sps,sft,endian=endian)
                self.assertEqual(out.getvalue(),raw)

    def test_signed_zero_roundtrip(self):
        raw=fixture()
        raw=raw[:-8]+struct.pack("<ff", -0., -0.)
        h,tps,sps,sft=sfdb_read_an_FFT(BytesIO(raw))
        out=BytesIO()
        write_sfdb_record(out,h,tps,sps,sft)
        self.assertEqual(out.getvalue(),raw)

    def test_index_validation_and_truncation(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root).resolve()/"example.SFDB09"
            a,b=fixture(),fixture(gps=1368983716)
            p.write_bytes(a+b)
            e=index_sfdb(p)
            self.assertEqual([i.offset for i in e],[0,len(a)])
            self.assertEqual(validate_sfdb(p),2)
            self.assertEqual(verify_roundtrip(p),2)
            with p.open("rb") as f:
                f.seek(e[1].offset)
                self.assertEqual(sfdb_read_an_FFT(f)[0].gps_sec,1368983716)
            self.assertEqual(len(list(iter_sfdb(p))),2)
            p.write_bytes(a+b[:-1])
            with self.assertRaises(EOFError):
                index_sfdb(p)
            with self.assertRaises(EOFError):
                validate_sfdb(p)
            with self.assertRaises(EOFError):
                sfdb_read_an_FFT(BytesIO(a[:8]))
            with self.assertRaises(ValueError):
                sfdb_read_an_FFT(BytesIO(a),endian=">")

    def test_reject_bad_writer_input(self):
        h,tps,sps,sft=sfdb_read_an_FFT(BytesIO(fixture()))
        out=BytesIO()
        with self.assertRaises(ValueError):
            write_sfdb_record(out,h,tps,sps,sft[:-1])
        self.assertEqual(out.getvalue(),b"")
        with self.assertRaises(ValueError):
            write_sfdb_record(out,h,tps,-sps,sft)
        with self.assertRaises(ValueError):
            write_sfdb_record(out,{"gps_sec":1},tps,sps,sft)

    def test_fft_normalization(self):
        fs=64
        n=128
        t=np.arange(n)/fs
        amplitude=3.
        x=amplitude*np.cos(2*np.pi*8*t)
        fft,nd,nw=fft_from_strain(x,fs)
        self.assertEqual(len(fft),n//2)
        self.assertAlmostEqual(abs(fft[16]),amplitude*n/2)
        self.assertAlmostEqual(np.sqrt(2)*nd*nw*abs(fft[16]),
                               amplitude*np.sqrt((n/fs)/2))
        rng=np.random.default_rng(72)
        noise=rng.normal(size=32768)
        fft,nd,nw=fft_from_strain(noise,fs,np.hanning(len(noise)))
        self.assertAlmostEqual(np.mean(2*nd**2*nw**2*abs(fft[1:])**2),2/fs,delta=.002)
        with self.assertRaises(ValueError):
            fft_from_strain([1,2,3],fs)

    def test_c_generator_invocation(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root).resolve()
            exe=p/"crea_sfdb.out"
            exe.touch()
            config=p/"input"
            config.write_text("H1\n")
            with patch("gwosc_cw.creation.subprocess.run") as run:
                create_sfdb(config,exe)
                args,kwargs=run.call_args
                self.assertEqual(args[0],[str(exe)])
                self.assertEqual(kwargs["cwd"],p)
                self.assertTrue(kwargs["check"])
                self.assertEqual(kwargs["stdin"].name,str(config))


if __name__ == "__main__":
    unittest.main()
