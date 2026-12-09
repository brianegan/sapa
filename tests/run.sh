#!/bin/bash
# Run the whole sapa test suite. The single source of truth for "run the tests",
# used by CI and locally. Runs every test file even if an earlier one fails, so
# you see the full picture, then exits non-zero if any failed.
# Run: bash tests/run.sh

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

# Many tests sandbox HOME so they never touch the real ~/.sapa or ~/.claude.
# Python finds user-installed packages (PyYAML, which the config reader needs)
# under a base derived from HOME, so a sandboxed HOME would hide them. Pin the
# real user base before any test moves HOME: the sandbox is about sapa's files,
# not about which Python packages are installed.
if [ -z "${PYTHONUSERBASE:-}" ]; then
  PYTHONUSERBASE="$(python3 -m site --user-base 2>/dev/null || true)"
  [ -n "$PYTHONUSERBASE" ] && export PYTHONUSERBASE
fi

fail=0
run() {
  echo "===== $1 ====="
  "${@:2}" || fail=1
  echo
}

run test_sapa_dispatch.sh  bash    "$HERE/test_sapa_dispatch.sh"
run test_sapa_section.py   python3 "$HERE/test_sapa_section.py"
run test_sapa_issue.py     python3 "$HERE/test_sapa_issue.py"
run test_sapa_gate.py      python3 "$HERE/test_sapa_gate.py"
run test_sapa_skills.py    python3 "$HERE/test_sapa_skills.py"
run test_sapa_watch.py     python3 "$HERE/test_sapa_watch.py"
run test_sapa_status.py    python3 "$HERE/test_sapa_status.py"
run test_skill_lint.py     python3 "$HERE/test_skill_lint.py"
run test_sapa_config.sh    bash    "$HERE/test_sapa_config.sh"
run test_sapa_settings.sh  bash    "$HERE/test_sapa_settings.sh"
run test_sapa_tmp.sh       bash    "$HERE/test_sapa_tmp.sh"
run test_sapa_bootstrap.sh bash    "$HERE/test_sapa_bootstrap.sh"
run test_sapa_start.sh     bash    "$HERE/test_sapa_start.sh"
run test_sapa_worktree.sh  bash    "$HERE/test_sapa_worktree.sh"
run test_sapa_teardown.sh  bash    "$HERE/test_sapa_teardown.sh"
run test_sapa_close.sh     bash    "$HERE/test_sapa_close.sh"
run test_sapa_install.sh   bash    "$HERE/test_sapa_install.sh"
run test_sapa_update.sh    bash    "$HERE/test_sapa_update.sh"
run test_sapa_uninstall.sh bash    "$HERE/test_sapa_uninstall.sh"
run test_sapa_completion.sh bash   "$HERE/test_sapa_completion.sh"

if [ "$fail" -ne 0 ]; then
  echo "FAIL: one or more test files failed"
else
  echo "OK: all test files passed"
fi
exit "$fail"
