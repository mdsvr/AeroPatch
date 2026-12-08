#!/bin/sh
# Runs inside the sandbox (doc 07 §6). Network is off and the root filesystem is read-only.
# Input (read-only mount /src):
#   /src/repo/         scratch copy of the scenario repo with the candidate patch already applied
#   /src/changed.txt   repo-relative paths the patch touched (may be empty)
# Output: sections on stdout between ===AEROPATCH-<NAME>=== markers, parsed by sandbox.py.
# A random nonce, printed first and kept in an unexported shell variable: the tests and the candidate
# code never see it, so nothing they print can pass for a harness marker (parsed in sandbox.split_sections).
N=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
echo "===AEROPATCH-NONCE:$N==="
set -u
export HOME=/tmp PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
MAX=400000

cp -r /src/repo /work/repo
chmod -R u+w /work/repo
# Tests stay at their root-owned, read-only image paths. Isolated Python startup prevents
# sitecustomize.py in the candidate repository from running before the trusted runner starts.

for suite in poc regression; do
    timeout 240 python -I /harness/pytest_runner.py -q -p no:cacheprovider -p pytest_timeout --timeout=30 \
        -c /dev/null --rootdir=/work --junitxml=/tmp/$suite.xml /opt/scenario/tests_$suite >/tmp/$suite.log 2>&1
    rc=$?
    echo "===AEROPATCH:$N:RC-$suite==="
    echo "$rc"
    echo "===AEROPATCH:$N:JUNIT-$suite==="
    head -c $MAX /tmp/$suite.xml 2>/dev/null
    echo
    echo "===AEROPATCH:$N:LOG-$suite==="
    tail -c 20000 /tmp/$suite.log
done

cd /work/repo
changed=$(grep '\.py$' /src/changed.txt 2>/dev/null | tr '\n' ' ')
if [ -n "$changed" ]; then
    echo "===AEROPATCH:$N:RUFF==="
    # shellcheck disable=SC2086
    ruff check --no-cache --output-format json $changed 2>/dev/null | head -c $MAX
    echo
    echo "===AEROPATCH:$N:BANDIT==="
    # shellcheck disable=SC2086
    bandit -q -f json $changed 2>/dev/null | head -c $MAX
    echo
fi
echo "===AEROPATCH:$N:END==="
