import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from gwosc_cw.download import download_strain_file, fetch_strain_list


class TestDownload(unittest.TestCase):
    def test_path_resume_and_failure(self):
        with tempfile.TemporaryDirectory() as d, patch("gwosc_cw.download.requests.get") as get:
            url="https://example.org/H-frame.gwf?test=1"
            response=MagicMock()
            get.return_value.__enter__.return_value=response
            response.iter_content.return_value=[b"abc", b"def"]
            name=download_strain_file(url,d)
            self.assertEqual(name,"H-frame.gwf")
            self.assertEqual((Path(d)/name).read_bytes(),b"abcdef")
            download_strain_file(url,d)
            self.assertEqual(get.call_count,1)
            (Path(d)/name).unlink()
            def failed(*args,**kwargs):
                yield b"abc"
                raise IOError("network error")
            response.iter_content.side_effect=failed
            with self.assertRaises(IOError):
                download_strain_file(url,d)
            self.assertEqual(list(Path(d).iterdir()),[])

    def test_strain_listing(self):
        with patch("gwosc_cw.download.requests.get") as get:
            get.return_value.json.return_value={"strain":[]}
            self.assertEqual(fetch_strain_list("O4c_4KHZ_R1","H1",100,200),[])
            get.return_value.raise_for_status.assert_called_once()
