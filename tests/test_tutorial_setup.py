"""Offline checks of notebook setup, links and production path handling."""
import ast
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from gwosc_cw.creation import create_sfdb, make_ffl, make_input_file
from create_sfdbs.convert_sciseg_file import convert_sciseg_file
from make_sfts.utils import make_cache_file, make_sfts

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("make_SFTs.ipynb", "crea_sfdbs.ipynb",
         "inject_CW_into_SFDBs_and_recover_with_FH.ipynb",
         "injecting_tCW_into_SFDB_and_recover_with_GFH.ipynb")


def code(name, marker):
    cells = json.loads((ROOT/"tutorials"/name).read_text())["cells"]
    return next("".join(c["source"]) for c in cells
                if c["cell_type"] == "code" and marker in "".join(c["source"]))


@unittest.skipUnless((ROOT/"tutorials").is_dir(), "Notebook sources not included in wheel")
class TestTutorialSetup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve()/"gwosc"
        self.backend = self.repo/"create_sfdbs"/"Pss_Fr_vPUBLIC"/"pss"/"pss_sfdb"
        for folder in (self.backend, self.repo/"tutorials", self.repo/"gwosc_cw",
                       self.repo/"make_sfts"):
            folder.mkdir(parents=True)
        old_cwd = Path.cwd()
        self.addCleanup(os.chdir, old_cwd)

    def test_notebook_syntax_and_readme_links(self):
        for name in NAMES:
            p = ROOT/"tutorials"/name
            nb = json.loads(p.read_text())
            for i, c in enumerate(nb["cells"]):
                if c["cell_type"] == "code":
                    ast.parse("".join(c["source"]), filename=f"{name}:{i}")
            self.assertIn(f"/blob/main/tutorials/{name}", p.read_text())
        for readme in ("README.md", "make_sfts/README.md", "create_sfdbs/README.md"):
            p = ROOT/readme
            for link in re.findall(r"\]\(([^():]+\.ipynb)\)", p.read_text()):
                self.assertTrue((p.parent/link).is_file(), link)
            for link in re.findall(r"/blob/main/(tutorials/[^)]+\.ipynb)", p.read_text()):
                self.assertTrue((ROOT/link).is_file(), link)

    def test_optional_install_and_root_detection(self):
        for location in (self.repo, self.repo/"tutorials"):
            os.chdir(location)
            for name in NAMES:
                with patch.dict(sys.modules, {"google.colab": None}), \
                        patch("subprocess.run") as run:
                    ns = {}
                    exec(code(name, "INSTALL_PACKAGES = IN_COLAB"), ns)
                    run.assert_not_called()
                    self.assertFalse(ns["INSTALL_PACKAGES"])
                    if name in NAMES[:2]:
                        self.assertEqual(ns["REPO_DIR"], self.repo)
                    else:
                        self.assertEqual(ns["DATA_DIR"], self.repo/"create_sfdbs"/"data")
                google = types.ModuleType("google")
                google.__path__ = []
                google.colab = types.ModuleType("google.colab")
                with patch.dict(sys.modules, {"google": google, "google.colab": google.colab}), \
                        patch("subprocess.run") as run:
                    ns = {}
                    exec(code(name, "INSTALL_PACKAGES = IN_COLAB"), ns)
                    args = run.call_args.args[0]
                    self.assertEqual(args[:4], [sys.executable, "-m", "pip", "install"])
                    self.assertNotIn(str(self.repo), args)
                    self.assertIn("gwosc-cw[sft]>=0.0.5" if name == NAMES[0] else "gwosc-cw>=0.0.5", args)
                    if name == NAMES[0]:
                        self.assertIn("pyfstat", args)
                    if name in NAMES[2:]:
                        self.assertIn("pyhough>=0.3.0", args)

    def test_sfdb_backend_and_input_paths(self):
        os.chdir(self.repo/"tutorials")
        ns = dict(REPO_DIR=self.repo, sfdb_dir=self.repo/"create_sfdbs",
                  backend=self.backend, make_ffl=make_ffl, make_input_file=make_input_file,
                  convert_sciseg_file=convert_sciseg_file, create_sfdb=create_sfdb,
                  Path=Path)
        name = NAMES[1]
        exec(code(name, "obs_run = 'O4a'"), ns)
        ns["save_dir"].mkdir(parents=True)
        frame = ns["save_dir"]/"H-H1_GWOSC_O4a_4KHZ_R1-1369183232-4096.gwf"
        frame.touch()
        ns["science_file"] = self.repo/"science.txt"
        ns["science_file"].write_text("1369185055 1369193247\n")
        ns["fname_scisegs_for_sfdbs"] = self.backend/"science_c.txt"
        exec(code(name, "convert_sciseg_file(science_file,"), ns)
        exec(code(name, "ffl_name = backend"), ns)
        exec(code(name, "input_file_name = backend"), ns)
        self.assertEqual(ns["ffl_name"].read_text().strip(), str(frame))
        lines = ns["input_file_name"].read_text().splitlines()
        self.assertEqual(self.backend/lines[3], ns["ffl_name"])
        self.assertEqual(self.backend/lines[4], ns["fname_scisegs_for_sfdbs"])
        ns["executable"] = self.backend/"crea_sfdb.out"
        ns["executable"].touch()
        with patch("subprocess.run") as run:
            exec(code(name, "create_sfdb(input_file_name,"), ns)
        self.assertEqual(run.call_args.args[0], [str(ns["executable"])])
        self.assertEqual(run.call_args.kwargs["cwd"], self.backend)
        self.assertEqual(Path.cwd(), self.repo/"tutorials")

    def test_sft_commands_use_absolute_paths(self):
        os.chdir(self.repo/"tutorials")
        ns = dict(REPO_DIR=self.repo, make_ffl=make_ffl, make_cache_file=make_cache_file,
                  make_sfts=make_sfts, use_micromamba=False, micromamba_exe="unused",
                  micromamba_env="igwn", make_sfts_exe="/usr/bin/lalpulsar_MakeSFTs")
        name = NAMES[0]
        exec(code(name, "obs_run = 'O4a'"), ns)
        ns["gwf_dir"].mkdir(parents=True)
        frame = ns["gwf_dir"]/"H-H1_GWOSC_O4a_4KHZ_R1-1369183232-4096.gwf"
        frame.touch()
        exec(code(name, "ffl_name = sft_dir"), ns)
        exec(code(name, "cache_fname = sft_dir"), ns)
        self.assertIn(str(frame), ns["cache_fname"].read_text())
        with patch("subprocess.run") as run:
            exec(code(name, "make_sfts(\n"), ns)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], ns["make_sfts_exe"])
        self.assertEqual(cmd[cmd.index("--frame-cache")+1], str(ns["cache_fname"]))
        self.assertEqual(cmd[cmd.index("--sft-write-path")+1], str(ns["outdir"]))
        self.assertEqual(Path.cwd(), self.repo/"tutorials")


if __name__ == "__main__":
    unittest.main()
