"""Production SFDB generation through the existing compiled C backend."""
from pathlib import Path
import subprocess

from create_sfdbs.make_ffl import make_ffl
from create_sfdbs.make_input_file import make_input_file


def create_sfdb(input_file, executable, *, workdir=None):
    """Execute crea_sfdb.out using the original 16-line input file.

    Relative paths inside the input file are interpreted in workdir
    (default: executable's directory), exactly as in the original workflow.
    No implicit downloads, compilation, output deletion, or path rewriting.
    """
    executable = Path(executable).expanduser().resolve()
    input_file = Path(input_file).expanduser().resolve()
    cwd = executable.parent if workdir is None else Path(workdir).expanduser().resolve()
    if not executable.is_file():
        raise FileNotFoundError(executable)
    with input_file.open("rb") as stdin:
        return subprocess.run([str(executable)], stdin=stdin, cwd=cwd, check=True)
