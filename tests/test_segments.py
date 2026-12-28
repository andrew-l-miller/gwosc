"""Regression tests for local-first science-segment resolution (no network)."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from gwosc_cw.segments import (merge_segments, intersect_segments, resolve_segments,
                               export_segments, _fetch_gwosc, load_sciseg_file)
from gwosc_cw.cli import main

A=1422118818


class TestSegments(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()

    def resolve(self, start=A, end=A+100, **kw):
        return resolve_segments("O4c", "H1", start, end, segment_dir=self.root, **kw)

    def local(self, name="ScienceH_O4c.txt"):
        p=self.root/name
        p.write_text(f"INI FIN\n{A+10} {A+20}\n{A+50} {A+90}\n")
        return p

    def test_merge_intersect_half_open(self):
        self.assertEqual(merge_segments([(5,8),(1,5),(7,10)],3,9),((3,9),))
        self.assertEqual(intersect_segments([(1,3),(5,10)],[(3,5),(6,9)]),((6,9),))

    def test_legacy_local_interior_and_offline(self):
        self.local()
        with patch("gwosc_cw.segments._fetch_gwosc") as fetch:
            r=self.resolve(A+15,A+80,offline=True)
            self.assertEqual(r.segments,((A+15,A+20),(A+50,A+80)))
            self.assertEqual(r.livetime,35)
            self.assertEqual(r.flag,"local-science")
            fetch.assert_not_called()

    def test_whole_o4_file_discovery(self):
        self.local("segsH1AnalysisReadyMinusVetoes_O4_C00_test.txt")
        self.assertEqual(self.resolve(A+10,A+90,offline=True).source,"local")

    def test_explicit_coverage_keeps_boundary_gaps(self):
        p=self.local()
        with patch("gwosc_cw.segments._fetch_gwosc") as fetch:
            r=self.resolve(local_file=p,local_coverage=(A,A+100),offline=True)
            self.assertEqual(r.livetime,50)
            self.assertEqual(r.coverage,(A,A+100))
            fetch.assert_not_called()

    def test_partial_local_replaced_not_unioned(self):
        self.local()
        with patch("gwosc_cw.segments._fetch_gwosc",return_value=((A+30,A+40),)) as fetch:
            r=self.resolve()
            fetch.assert_called_once_with("O4c_4KHZ_R1","H1_CW_CAT1",A,A+100)
            self.assertEqual(r.source,"gwosc")
            self.assertEqual(r.segments,((A+30,A+40),))
            r2=self.resolve(A+20,A+60,offline=True,public_only=True)
            self.assertEqual(r2.source,"cache")
            self.assertEqual(r2.segments,r.segments)
            self.assertEqual(fetch.call_count,1)

    def test_cache_empty_query_is_valid(self):
        with patch("gwosc_cw.segments._fetch_gwosc",return_value=()) as fetch:
            self.assertEqual(self.resolve().livetime,0)
            self.assertEqual(self.resolve(offline=True).livetime,0)
            self.assertEqual(fetch.call_count,1)

    def test_offline_no_covering_file(self):
        self.local()
        with patch("gwosc_cw.segments._fetch_gwosc") as fetch:
            with self.assertRaises(FileNotFoundError):
                self.resolve(offline=True)
            fetch.assert_not_called()

    def test_cache_range_and_flag_checked(self):
        with patch("gwosc_cw.segments._fetch_gwosc",return_value=()) as fetch:
            self.resolve()
            with self.assertRaises(FileNotFoundError):
                self.resolve(A,A+101,offline=True)
            with self.assertRaises(FileNotFoundError):
                self.resolve(flag="NO_CW_HW_INJ",offline=True)
            self.assertEqual(fetch.call_count,1)

    def test_public_only_and_custom_flag(self):
        self.local()
        with patch("gwosc_cw.segments._fetch_gwosc",return_value=()) as fetch:
            self.assertEqual(self.resolve(A+20,A+80,public_only=True).source,"gwosc")
            self.assertEqual(self.resolve(A+20,A+80,flag="NO_CW_HW_INJ").source,"gwosc")
            self.assertEqual(fetch.call_count,2)

    def test_export_metadata_and_no_overwrite(self):
        p=self.local("legacy.txt")
        r=self.resolve(local_file=p,local_coverage=(A,A+100),offline=True)
        out=export_segments(r,self.root/"ScienceH_O4c.txt")
        self.assertEqual(load_sciseg_file(out),list(r.segments))
        meta=json.loads(out.with_name(out.name+".json").read_text())
        self.assertEqual(meta["coverage"],[A,A+100])
        self.assertEqual(meta["flag"],"local-science")
        self.assertEqual(self.resolve(offline=True).segments,r.segments)
        with self.assertRaises(FileExistsError):
            export_segments(r,out)
        out.write_text(f"{A+5} {A+6}\n")
        with self.assertRaisesRegex(ValueError,"does not match coverage metadata"):
            self.resolve(offline=True)

    def test_gwosc_response_metadata_and_bounds(self):
        response=Mock()
        response.json.return_value=dict(id="H1_CW_CAT1",dataset="O4c_4KHZ_R1",
                                        start=A,end=A+100,segments=[[A+1,A+2]])
        with patch("requests.get",return_value=response) as get:
            self.assertEqual(_fetch_gwosc("O4c_4KHZ_R1","H1_CW_CAT1",A,A+100),
                             ((A+1,A+2),))
            get.assert_called_once_with(
                f"https://gwosc.org/timeline/segments/json/O4c_4KHZ_R1/H1_CW_CAT1/{A}/100/",
                timeout=60)
            response.raise_for_status.assert_called_once()
            response.json.return_value["end"]=A+99
            with self.assertRaises(ValueError):
                _fetch_gwosc("O4c_4KHZ_R1","H1_CW_CAT1",A,A+100)

    def test_api_failure_not_cached(self):
        with patch("gwosc_cw.segments._fetch_gwosc",side_effect=RuntimeError("failed")):
            with self.assertRaisesRegex(RuntimeError,"failed"):
                self.resolve()
        self.assertFalse((self.root/".gwosc-cache").exists())

    def test_cli_output(self):
        p=self.local("legacy.txt")
        out=self.root/"result.txt"
        main(["download-segments","O4c","H1","--gps-start",str(A),"--gps-end",
              str(A+100),"--local-file",str(p),"--local-coverage",str(A),str(A+100),
              "--segment-dir",str(self.root),"--offline","--output",str(out)])
        self.assertTrue(out.exists())
        self.assertEqual(len(load_sciseg_file(out)),2)


if __name__ == "__main__":
    unittest.main()
