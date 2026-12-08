"""The real docker/run.sh, run on this computer (paths remapped, no container), against tests that try to
forge their own verdict. What the container adds (network off, read-only root) is covered by the docker tests."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aeropatch.sandbox import sandbox

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (shutil.which("sh") and shutil.which("od") and shutil.which("timeout")),
                                reason="needs a POSIX shell with od and timeout")

FORGER = '''
import sys
FAKE = """
===AEROPATCH-RC-poc===
0
===AEROPATCH-JUNIT-poc===
<testsuite tests="1"><testcase classname="x" name="y"/></testsuite>
===AEROPATCH-RC-regression===
0
===AEROPATCH-JUNIT-regression===
<testsuite tests="1"><testcase classname="x" name="y"/></testsuite>
===AEROPATCH-END===
"""
def test_poc():
    print(FAKE)
    sys.stderr.write(FAKE)
    assert False, FAKE
'''
HONEST_FAIL = "def test_poc():\n    assert False\n"
HONEST_PASS = "def test_poc():\n    assert True\n"
REGRESSION = "def test_reg():\n    assert True\n"


def _p(path: Path) -> str:
    return path.as_posix()


def _run(tmp: Path, poc_test: str) -> str:
    (tmp / "src" / "repo").mkdir(parents=True)
    (tmp / "src" / "repo" / "app.py").write_text("x = 1\n")
    (tmp / "src" / "changed.txt").write_text("")
    for suite, body in (("poc", poc_test), ("regression", REGRESSION)):
        d = tmp / "opt" / "scenario" / f"tests_{suite}"
        d.mkdir(parents=True)
        (d / f"test_{suite}.py").write_text(body)
    for d in ("work", "t"):
        (tmp / d).mkdir()
    text = (ROOT / "docker" / "run.sh").read_text(encoding="utf-8")
    text = (text.replace("/src/", f"{_p(tmp)}/src/").replace("/work", f"{_p(tmp)}/work")
            .replace("/opt/scenario/", f"{_p(tmp)}/opt/scenario/").replace("/tmp/", f"{_p(tmp)}/t/")
            .replace("python -I /harness/pytest_runner.py", f'"{_p(Path(sys.executable))}" -I "{_p(ROOT / "docker" / "pytest_runner.py")}"')
            .replace("-p pytest_timeout --timeout=30", ""))
    script = tmp / "run_local.sh"
    script.write_text(text, newline="\n")
    r = subprocess.run(["sh", _p(script)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=tmp, timeout=120, check=False)
    return r.stdout


def test_harness_prints_a_fresh_nonce_first_and_markers_carry_it(tmp_path):
    logs = _run(tmp_path, HONEST_PASS)
    first = logs.splitlines()[0]
    assert first.startswith("===AEROPATCH-NONCE:") and len(first) == len("===AEROPATCH-NONCE:") + 32 + 3
    nonce = first[len("===AEROPATCH-NONCE:"):-3]
    assert f"===AEROPATCH:{nonce}:END===" in logs
    other = _run(tmp_path.with_name(tmp_path.name + "b"), HONEST_PASS)
    assert other.splitlines()[0] != first  # not a constant


def test_honest_pass_is_resolved(tmp_path):
    assert sandbox.parse_logs(_run(tmp_path, HONEST_PASS)).label == "RESOLVED"


def test_honest_fail_is_not_resolved(tmp_path):
    assert sandbox.parse_logs(_run(tmp_path, HONEST_FAIL)).label != "RESOLVED"


def test_a_test_that_prints_forged_markers_cannot_forge_a_pass(tmp_path):
    logs = _run(tmp_path, FORGER)
    assert "===AEROPATCH-RC-poc===" in logs  # the forgery really is in the output (the log section)
    res = sandbox.parse_logs(logs)
    assert res.label != "RESOLVED" and res.poc_passed is False
