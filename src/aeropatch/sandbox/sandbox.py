"""Ephemeral hardened Docker sandbox (doc 07).

Build phase (network on, once per scenario): `docker build` via the CLI (BuildKit secrets).
Run phase (network off, every attempt): docker SDK with the hardening flags from doc 07 §4.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

import docker
from aeropatch import providers
from aeropatch.config import BASE_IMAGE, DEFAULTS, DOCKER_DIR, ROOT
from aeropatch.contracts import SandboxResult
from aeropatch.sandbox import junit

LABELS = {"aeropatch": "1"}


def _harness_version() -> str:
    """A fingerprint of the scripts baked into every image. An image built with an older harness (before the
    nonce markers, say) cannot be parsed by this code and must be rebuilt, not trusted or reused."""
    h = hashlib.sha256()
    for name in ("run.sh", "folder_run.sh", "pytest_runner.py", "folder_runner.py"):
        h.update((DOCKER_DIR / name).read_bytes())
    return h.hexdigest()[:12]
LOG_CAP = 2_000_000
MARKER = "===AEROPATCH-"


# --------------------------------------------------------------------------- build phase


def _build_cmd(dockerfile: Path, context: Path, tag: str, build_args: dict | None = None) -> list[str]:
    cmd = ["docker", "build", "-f", str(dockerfile), "-t", tag, "--label", "aeropatch=1",
           "--label", f"aeropatch.harness={_harness_version()}"]
    for k, v in (build_args or {}).items():
        cmd += ["--build-arg", f"{k}={v}"]
    # Optional corporate/agent proxy support. Proxy build args are not persisted in the image.
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        # Never `--network host`: a build runs a stranger's setup.py, and host networking would let it
        # reach every service on this computer. A proxy on this computer is reached by its gateway name.
        host = urlparse(proxy).hostname
        if host in ("127.0.0.1", "localhost", "::1"):
            proxy = proxy.replace(host, "host.docker.internal", 1)
            cmd += ["--add-host", "host.docker.internal:host-gateway"]
        cmd += ["--build-arg", f"HTTPS_PROXY={proxy}"]
    ca = os.environ.get("AEROPATCH_BUILD_CA")
    if ca:
        cmd += ["--secret", f"id=ca,src={ca}"]
    return cmd + [str(context)]


def _run_build(cmd: list[str], log_path: Path | None) -> None:
    env = providers.scrubbed_env({"DOCKER_BUILDKIT": "1"})
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, check=False)
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(proc.stdout + proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"docker build failed ({cmd[-1]}):\n{proc.stderr[-3000:]}")


def build_base(log_path: Path | None = None) -> str:
    _run_build(_build_cmd(DOCKER_DIR / "sandbox-base.Dockerfile", ROOT, BASE_IMAGE), log_path)
    return image_id(BASE_IMAGE)


def build_scenario(scenario_dir: Path, tag: str, log_path: Path | None = None) -> str:
    cmd = _build_cmd(DOCKER_DIR / "scenario.Dockerfile", scenario_dir, tag, {"BASE": BASE_IMAGE})
    _run_build(cmd, log_path)
    return image_id(tag)


def image_id(tag: str) -> str:
    return docker.from_env().images.get(tag).id


def image_exists(tag: str) -> bool:
    """True when the image is there AND was built with the current harness scripts."""
    try:
        img = docker.from_env().images.get(tag)
    except docker.errors.ImageNotFound:
        return False
    return (img.labels or {}).get("aeropatch.harness") == _harness_version()


# --------------------------------------------------------------------------- run phase


def hardened_kwargs(cfg: dict | None = None) -> dict:
    cfg = {**DEFAULTS, **(cfg or {})}
    return {
        "network_mode": "none",
        "read_only": True,
        "tmpfs": {"/work": "rw,exec,size=512m,mode=1777", "/tmp": "rw,noexec,size=256m,mode=1777"},
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges"],
        "pids_limit": cfg["sandbox_pids"],
        "mem_limit": cfg["sandbox_memory"],
        "memswap_limit": cfg["sandbox_memory"],
        "nano_cpus": int(cfg["sandbox_cpus"] * 1e9),
        "user": "10001:10001",
        "ulimits": [docker.types.Ulimit(name="nofile", soft=1024, hard=1024)],
        "stop_signal": "SIGKILL",
        # Explicit, minimal environment: nothing from the host process leaks in.
        "environment": {"PYTHONDONTWRITEBYTECODE": "1", "HOME": "/tmp"},
        "labels": LABELS,
        "detach": True,
    }


def _wait_watching(container, timeout_s: float, on_test) -> int | None:
    """Wait for the container, and once a second hand each new line of the folder runner's
    /tmp/outcomes.txt ("<outcome>\\t<nodeid>") to on_test. Only the first suite is reported: a
    hidden PoC suite (a benchmark scenario's image) rewrites the file, and then watching stops.
    Raises ReadTimeout like wait() does."""
    deadline = time.monotonic() + timeout_s
    seen: list[str] = []
    watching = True
    while True:
        try:
            return container.wait(timeout=1).get("StatusCode")
        except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError):
            if time.monotonic() >= deadline:
                raise
        if not watching:
            continue
        try:
            res = container.exec_run(["cat", "/tmp/outcomes.txt"], user="10001:10001")
        except docker.errors.APIError:  # the container just exited
            continue
        if res.exit_code != 0:  # no test has finished yet
            continue
        lines = (res.output or b"").decode("utf-8", "replace").splitlines()
        if lines[:len(seen)] != seen:  # rewritten: the next suite started
            watching = False
            continue
        for line in lines[len(seen):]:
            outcome, _, name = line.partition("\t")
            if name:
                on_test(outcome, name)
        seen = lines


def run_container(image: str, command: list[str] | str | None = None, src_dir: Path | None = None,
                  timeout_s: float | None = None, cfg: dict | None = None,
                  on_test=None) -> tuple[int | None, str, bool, float]:
    """Run one hardened container. Returns (exit_code, logs, timed_out, duration_s).
    `on_test(outcome, test_id)` is told of each test as it finishes (folder images only; the
    `ui` page shows them live). The container is always removed, even if the harness crashes mid-run.
    """
    cfg = {**DEFAULTS, **(cfg or {})}
    timeout_s = timeout_s or cfg["sandbox_timeout_s"]
    client = docker.from_env()
    volumes = {str(src_dir.resolve()): {"bind": "/src", "mode": "ro"}} if src_dir else {}
    container = None
    start = time.monotonic()
    timed_out = False
    code: int | None = None
    try:
        container = client.containers.run(image, command, volumes=volumes, **hardened_kwargs(cfg))
        try:
            code = (_wait_watching(container, timeout_s, on_test) if on_test else
                    container.wait(timeout=timeout_s).get("StatusCode"))
        except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError):
            timed_out = True
            container.kill()
        logs = container.logs(stdout=True, stderr=True)[:LOG_CAP].decode("utf-8", "replace")
    finally:
        if container is not None:
            try:
                container.remove(force=True)
            except docker.errors.NotFound:
                pass
    return code, logs, timed_out, time.monotonic() - start


def prune_leftovers() -> int:
    """Remove containers left behind by a crashed harness (label aeropatch=1)."""
    client = docker.from_env()
    leftovers = client.containers.list(all=True, filters={"label": "aeropatch=1"})
    for c in leftovers:
        c.remove(force=True)
    return len(leftovers)


NONCE_RE = re.compile(r"^===AEROPATCH-NONCE:([0-9a-f]{32})===$")


def split_sections(logs: str) -> dict[str, str]:
    """Split the harness output into its sections. The harness prints a random nonce as its very
    first line, before any of the candidate's or the tests' code runs, and every marker after it
    carries that nonce (`===AEROPATCH:<nonce>:NAME===`). A test cannot print a valid marker because
    it never sees the nonce (a shell variable, not exported), and the first section of a name wins.
    Logs without the nonce as their first line yield nothing, so the caller reports SANDBOX_ERROR."""
    lines = logs.splitlines()
    m = NONCE_RE.match(lines[0].strip()) if lines else None
    if not m:
        return {}
    prefix = f"===AEROPATCH:{m[1]}:"
    sections: dict[str, str] = {}
    current = None
    buf: list[str] = []

    def close() -> None:
        if current is not None and current not in sections:
            sections[current] = "\n".join(buf)

    for line in lines[1:]:
        if line.startswith(prefix) and line.endswith("==="):
            close()
            current, buf = line[len(prefix):-3], []
        elif current is not None:
            buf.append(line)
    close()
    return sections


def _outcome_map(logs: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in split_sections(logs).get("OUTCOMES", "").splitlines():
        outcome, _, name = line.partition("\t")
        if name:
            out[name] = "failed" if out.get(name) == "failed" else outcome
    return out


def _distrust(res: SandboxResult, why: str) -> SandboxResult:
    res.label, res.regressions_passed, res.poc_passed = "SANDBOX_ERROR", False, False
    res.failures.append(junit.Failure(test_id="<harness>", kind="error", message=why, suite="regression"))
    return res


def run_tests(image: str, src_dir: Path, cfg: dict | None = None,
              raw_log: Path | None = None, on_test=None, expected: list[str] | None = None) -> SandboxResult:
    """Run the tests; a pass is only believed if it survives two checks that code running inside the test
    process cannot satisfy by exiting early or by being nondeterministic: (1) every test in `expected` (the ones
    that passed twice on the untouched code) must report "passed", and (2) a RESOLVED verdict is re-run once
    in a fresh container and must come out the same."""
    res, logs = _run_tests_once(image, src_dir, cfg, raw_log, on_test)
    if not res.regressions_passed:  # folder mode has no PoC suite, so its label is never RESOLVED
        return res
    done = _outcome_map(logs)
    missing = [n for n in (expected or []) if done.get(n) != "passed"]
    if missing:
        return _distrust(res, f"{len(missing)} test(s) that passed before did not report passing: {missing[:3]}")
    again, logs2 = _run_tests_once(image, src_dir, cfg, None, None)
    if again.label != res.label or not again.regressions_passed or _outcome_map(logs2) != done:
        return _distrust(res, "the same tests gave a different result on a second run, so the pass is not trusted")
    return res


def _run_tests_once(image, src_dir, cfg, raw_log, on_test):
    """Run PoC + regression tests (+ lint and re-scan of changed files) on a prepared workspace."""
    reported: set[str] = set()

    def watch(outcome: str, name: str) -> None:
        reported.add(name)
        on_test(outcome, name)

    _, logs, timed_out, duration = run_container(image, None, src_dir, cfg=cfg, on_test=watch if on_test else None)
    if on_test:  # tests that ended after the last look: a run of a second or two is too quick to watch
        for line in split_sections(logs).get("OUTCOMES", "").splitlines():
            outcome, _, name = line.partition("\t")
            if name and name not in reported:
                on_test(outcome, name)
    if raw_log:
        raw_log.parent.mkdir(parents=True, exist_ok=True)
        raw_log.write_text(logs, encoding="utf-8")  # real code and model output are not cp1252
    return parse_logs(logs, timed_out, duration), logs


def parse_logs(logs: str, timed_out: bool = False, duration: float = 0.0) -> SandboxResult:
    s = split_sections(logs)
    res = SandboxResult(applied=True, duration_s=round(duration, 2), timed_out=timed_out)
    labels = []
    for suite in ("poc", "regression"):
        total, failures = junit.parse(s.get(f"JUNIT-{suite}", ""))
        rc = s.get(f"RC-{suite}", "").strip()
        passed = rc == "0" and total > 0 and not failures
        if suite == "poc":
            res.poc_total, res.poc_passed = total, passed
        else:
            res.regression_total, res.regressions_passed = total, passed
        if not passed:
            if total == 0 and not failures:
                tail = junit.clean(s.get(f"LOG-{suite}", ""))[-1500:]
                failures = [junit.Failure(test_id=f"<{suite}>", kind="error",
                                          message=f"no tests ran (pytest exit {rc or '?'})", trace=tail)]
            for f in failures:
                f.suite = suite
            res.failures.extend(failures)
            labels.append(junit.classify(failures) or ("POC_FAIL" if suite == "poc" else "REGRESSION"))

    ruff = s.get("RUFF")
    if ruff:
        try:
            issues = json.loads(ruff or "[]")
            res.lint_ok = not any((i.get("code") or "").startswith("E9") or i.get("code") is None
                                  for i in issues)
        except json.JSONDecodeError:
            res.lint_ok = False
    bandit = s.get("BANDIT")
    if bandit:
        try:
            findings = json.loads(bandit).get("results", [])
            res.rescan_clean = not any(f.get("issue_severity") in ("MEDIUM", "HIGH") for f in findings)
        except json.JSONDecodeError:
            res.rescan_clean = None

    if timed_out:
        res.label = "TIMEOUT"
    elif "END" not in s:
        res.label = "SANDBOX_ERROR"
    elif res.poc_passed and res.regressions_passed:
        res.label = "RESOLVED"
    else:
        specific = [lab for lab in labels if lab not in ("POC_FAIL", "REGRESSION")]
        res.label = specific[0] if specific else ("REGRESSION" if "REGRESSION" in labels else "POC_FAIL")
    return res
