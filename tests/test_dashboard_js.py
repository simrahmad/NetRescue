"""Runs the dashboard's pure JavaScript tests (tests/js) with Node's built-in test runner."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_js_unit_tests_pass():
    done = subprocess.run(["node", "--test", str(ROOT / "tests" / "js" / "lib.test.js")], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-1000:]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("name", ["app.js", "comparison.js", "lib.js"])
def test_js_files_parse(name):
    done = subprocess.run(["node", "--check", str(ROOT / "dashboard" / "static" / name)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
