import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from gwosc_cw.download import download_strain_file, fetch_strain_list


class TestDownload(unittest.TestCase):
    def setUp(self):
        # Never allow a test to fall through to a real HTTP request or delay.
        network = patch("requests.sessions.Session.request",
                        side_effect=AssertionError("Unexpected real HTTP request"))
        network.start()
        self.addCleanup(network.stop)
        sleep = patch("gwosc_cw.download.time.sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def test_path_resume_and_failure(self):
        with tempfile.TemporaryDirectory() as d, patch("gwosc_cw.download.requests.Session.get") as get:
            url = "https://example.org/H-frame.gwf?test=1"
            response = get.return_value.__enter__.return_value
            response.headers = {"Content-Length": "6"}
            response.iter_content.return_value = [b"abc", b"def"]
            name = download_strain_file(url, d)
            self.assertEqual(name, "H-frame.gwf")
            self.assertEqual((Path(d)/name).read_bytes(), b"abcdef")
            download_strain_file(url, d)
            self.assertEqual(get.call_count, 1)
            (Path(d)/name).unlink()

            def failed(*args, **kwargs):
                yield b"abc"
                raise IOError("network error")

            response.iter_content.side_effect = failed
            with self.assertRaises(IOError):
                download_strain_file(url, d)
            self.assertEqual(list(Path(d).iterdir()), [])
            self.sleep.assert_not_called()

    def test_strain_listing(self):
        with patch("gwosc_cw.download.requests.Session.get") as get:
            response = get.return_value.__enter__.return_value
            response.json.return_value = {"strain": []}
            self.assertEqual(fetch_strain_list("O4c_4KHZ_R1", "H1", 100, 200), [])
            response.raise_for_status.assert_called_once()
            get.assert_called_once_with(
                "https://gwosc.org/archive/links/O4c_4KHZ_R1/H1/100/200/json/",
                timeout=(60, 120))
            self.sleep.assert_not_called()

    def test_retry_on_transient_server_error(self):
        with patch("gwosc_cw.download.requests.Session.get") as get:
            response = get.return_value.__enter__.return_value
            error_response = requests.Response()
            error_response.status_code = 500
            response.raise_for_status.side_effect = [
                requests.HTTPError("Server error", response=error_response), None]
            response.json.return_value = {"strain": []}
            self.assertEqual(fetch_strain_list("O4c_4KHZ_R1", "H1", 100, 200), [])
            self.assertEqual(get.call_count, 2)
            self.sleep.assert_called_once_with(15)

    def test_incomplete_download_never_publishes_file(self):
        with tempfile.TemporaryDirectory() as d, patch("gwosc_cw.download.requests.Session.get") as get:
            response = get.return_value.__enter__.return_value
            response.headers = {"Content-Length": "6"}
            response.iter_content.return_value = [b"abc"]
            with self.assertRaises(requests.exceptions.ChunkedEncodingError):
                download_strain_file("https://example.org/H-frame.gwf", d)
            self.assertEqual(list(Path(d).iterdir()), [])
            self.assertEqual(get.call_count, 12)
            self.assertEqual(self.sleep.call_count, 11)


if __name__ == "__main__":
    unittest.main()
