"""Load a script from a skill folder (folder names have hyphens) and helpers shared by the tests."""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")
SYN = os.path.join(FIX, "synthetic")


def load(folder, name):
    d = os.path.join(ROOT, folder)
    if d not in sys.path:
        sys.path.insert(0, d)
    spec = importlib.util.spec_from_file_location("trader_" + name, os.path.join(d, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def core():
    d = os.path.join(ROOT, "trader-scanner")
    if d not in sys.path:
        sys.path.insert(0, d)
    import nsecore
    return nsecore


@contextlib.contextmanager
def workdir():
    """Run in an empty temp folder so trader/ state never touches the repo."""
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        os.chdir(d)
        try:
            yield d
        finally:
            os.chdir(old)


def run(main, argv):
    """Call a script's main(argv); returns (exit_code, stdout)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(argv)
    return code, buf.getvalue()
