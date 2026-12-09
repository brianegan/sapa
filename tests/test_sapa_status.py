#!/usr/bin/env python3
"""Tests for sapa-status, the per-stream status writer for the window switcher.

Run: python3 tests/test_sapa_status.py

Assert on external, observable behavior: the JSON file that lands in the registry,
that --state and --stage merge rather than clobber each other, that the writer
self-guards outside a sapa stream (the load-bearing case — the run-state hooks
fire in every Claude session, not just sapa ones), and that --clear removes it.

The registry is redirected with SAPA_STATUS_DIR so nothing touches the real
~/.sapa. A fixture "stream" is just a temp `<root>/proj/.bare` plus a
`<root>/proj/<branch>/` worktree dir — enough for the `.bare` walk-up; the dirs
need not be real git repos (git resolution falls back to the basename).
"""

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS = os.path.join(HERE, "..", "bin", "sapa-status")

pass_ = 0
fail = 0


def ok(msg):
    global pass_
    print("ok   " + msg)
    pass_ += 1


def bad(msg):
    global fail
    print("FAIL " + msg)
    fail += 1


# Sandbox HOME for the whole file: `sapa status --stage` reads `on_stage:` from
# ~/.sapa/settings.yaml, and a test must never run the developer's real hook.
SANDBOX_HOME = tempfile.mkdtemp(prefix="sapa-status-home-")
atexit.register(shutil.rmtree, SANDBOX_HOME, ignore_errors=True)
SETTINGS = os.path.join(HERE, "..", "bin", "sapa-settings")


def run(args, start, status_dir, stdin=None, env_extra=None, cwd=None):
    env = dict(os.environ)
    env["HOME"] = SANDBOX_HOME
    env.pop("SAPA_STATUS_ON_STAGE", None)
    env.pop("SAPA_STATUS_HOOK_TIMEOUT", None)
    env.update(env_extra or {})
    env["SAPA_STATUS_DIR"] = status_dir
    # PWD is what sapa-status defaults --start to; set it too so the default path
    # is exercised, but pass --start explicitly for determinism.
    env["PWD"] = start
    return subprocess.run(
        [STATUS, *args, "--start", start],
        input=stdin, cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )


def make_stream(root, branch="42-a-feature"):
    proj = os.path.join(root, "proj")
    os.makedirs(os.path.join(proj, ".bare"))
    wt = os.path.join(proj, branch)
    os.makedirs(wt)
    return proj, wt, branch


def read_entry(status_dir, branch):
    with open(os.path.join(status_dir, branch + ".json"), encoding="utf-8") as f:
        return json.load(f)


with tempfile.TemporaryDirectory() as d:
    status_dir = os.path.join(d, "registry")

    # --- --stage writes a keyed file with the expected fields ---
    proj, wt, branch = make_stream(os.path.join(d, "s1"))
    r = run(["--stage", "gate"], wt, status_dir)
    entry_path = os.path.join(status_dir, branch + ".json")
    if r.returncode == 0 and os.path.isfile(entry_path):
        ok("--stage writes a file keyed by the worktree basename")
    else:
        bad("--stage writes a file (rc=%d, %s)" % (r.returncode, r.stderr))
    e = read_entry(status_dir, branch)
    if e.get("stage") == "gate" and e.get("branch") == branch and "updated" in e:
        ok("--stage sets stage, branch, and updated")
    else:
        bad("--stage fields wrong: %r" % e)

    # --- --state merges without clobbering the existing stage ---
    r = run(["--state", "busy"], wt, status_dir)
    e = read_entry(status_dir, branch)
    if r.returncode == 0 and e.get("state") == "busy" and e.get("stage") == "gate":
        ok("--state merges in without clobbering stage")
    else:
        bad("--state merge wrong (rc=%d): %r" % (r.returncode, e))

    # --- and the reverse: a later --stage keeps the state ---
    r = run(["--stage", "watch"], wt, status_dir)
    e = read_entry(status_dir, branch)
    if e.get("stage") == "watch" and e.get("state") == "busy":
        ok("--stage keeps the existing state")
    else:
        bad("--stage clobbered state: %r" % e)

    # --- --report prints the recorded stage, bare, and writes nothing ---
    before = read_entry(status_dir, branch)
    r = run(["--report"], wt, status_dir)
    if r.returncode == 0 and r.stdout == "watch\n":
        ok("--report prints the recorded stage alone")
    else:
        bad("--report output wrong (rc=%d): %r" % (r.returncode, r.stdout))
    if read_entry(status_dir, branch) == before:
        ok("--report leaves the file untouched")
    else:
        bad("--report wrote to the file: %r" % read_entry(status_dir, branch))

    # --- a stream with a file but no stage yet reports nothing, not an error ---
    _, swt, sbranch = make_stream(os.path.join(d, "s2"), branch="7-state-only")
    run(["--state", "busy"], swt, status_dir)
    r = run(["--report"], swt, status_dir)
    if r.returncode == 0 and r.stdout == "":
        ok("--report prints nothing when no stage is recorded")
    else:
        bad("--report on a stageless file (rc=%d): %r" % (r.returncode, r.stdout))

    # --- and with no file at all: same answer, so a fresh stream starts at the top ---
    _, fwt, _ = make_stream(os.path.join(d, "s3"), branch="8-never-written")
    r = run(["--report"], fwt, status_dir)
    if r.returncode == 0 and r.stdout == "":
        ok("--report prints nothing when the stream has no file")
    else:
        bad("--report on a missing file (rc=%d): %r" % (r.returncode, r.stdout))

    # --- --report refuses to be paired with a write it would silently drop ---
    r = run(["--report", "--stage", "build"], wt, status_dir)
    if r.returncode != 0 and read_entry(status_dir, branch).get("stage") == "watch":
        ok("--report with a write flag is a usage error and writes nothing")
    else:
        bad("--report + --stage was not refused (rc=%d)" % r.returncode)

    # --- --clear removes the file ---
    r = run(["--clear"], wt, status_dir)
    if r.returncode == 0 and not os.path.exists(entry_path):
        ok("--clear removes the file")
    else:
        bad("--clear did not remove the file (rc=%d)" % r.returncode)

    # --- --clear on a missing file is a no-op success ---
    r = run(["--clear"], wt, status_dir)
    if r.returncode == 0:
        ok("--clear on a missing file exits 0")
    else:
        bad("--clear on missing file failed (rc=%d, %s)" % (r.returncode, r.stderr))

    # --- self-guard: outside any sapa stream, do nothing and exit 0 ---
    outside = os.path.join(d, "not-a-stream")
    os.makedirs(outside)
    before = set(os.listdir(status_dir)) if os.path.isdir(status_dir) else set()
    r = run(["--state", "busy"], outside, status_dir)
    after = set(os.listdir(status_dir)) if os.path.isdir(status_dir) else set()
    if r.returncode == 0 and before == after:
        ok("self-guards outside a sapa stream (exit 0, writes nothing)")
    else:
        bad("self-guard failed (rc=%d, new files: %r)" % (r.returncode, after - before))

    # --- the project root itself is not a stream ---
    r = run(["--state", "busy"], proj, status_dir)
    if r.returncode == 0 and not os.path.exists(os.path.join(status_dir, "proj.json")):
        ok("the project root is not treated as a stream")
    else:
        bad("project root wrongly treated as a stream (rc=%d)" % r.returncode)

    # --- nothing to do is a usage error ---
    r = run([], wt, status_dir)
    if r.returncode != 0:
        ok("no action flag is a usage error")
    else:
        bad("no action flag should error")

    # --- --notification: discriminate a real prompt from the idle nudge ---
    # A fresh stream keeps these run-state assertions isolated from the above.
    _, nwt, nbranch = make_stream(os.path.join(d, "notif"), branch="60-notify")

    idle_nudge = '{"message": "Claude is waiting for your input"}'
    permission = '{"message": "Claude needs your permission to use Bash"}'

    def seed(state):
        run(["--state", state], nwt, status_dir)

    # busy + no message → the agent paused mid-work: needs-you.
    seed("busy")
    r = run(["--notification"], nwt, status_dir, stdin="")
    e = read_entry(status_dir, nbranch)
    if r.returncode == 0 and e.get("state") == "needs-you":
        ok("--notification while busy writes needs-you")
    else:
        bad("--notification while busy wrong (rc=%d): %r" % (r.returncode, e))

    # idle + idle-nudge message → just the nudge: leave it idle.
    seed("idle")
    r = run(["--notification"], nwt, status_dir, stdin=idle_nudge)
    e = read_entry(status_dir, nbranch)
    if r.returncode == 0 and e.get("state") == "idle":
        ok("--notification while idle with the nudge message stays idle")
    else:
        bad("--notification idle nudge wrong (rc=%d): %r" % (r.returncode, e))

    # idle + permission message → the message rescues it: needs-you.
    seed("idle")
    r = run(["--notification"], nwt, status_dir, stdin=permission)
    e = read_entry(status_dir, nbranch)
    if r.returncode == 0 and e.get("state") == "needs-you":
        ok("--notification with a permission message writes needs-you even when idle")
    else:
        bad("--notification permission-while-idle wrong (rc=%d): %r" % (r.returncode, e))

    # busy + idle-nudge message → the message overrides a stale busy: stay put.
    seed("busy")
    r = run(["--notification"], nwt, status_dir, stdin=idle_nudge)
    e = read_entry(status_dir, nbranch)
    if r.returncode == 0 and e.get("state") == "busy":
        ok("--notification nudge message does not upgrade a stale busy")
    else:
        bad("--notification nudge-over-busy wrong (rc=%d): %r" % (r.returncode, e))

    # self-guard: --notification outside a sapa stream writes nothing, exits 0.
    before = set(os.listdir(status_dir)) if os.path.isdir(status_dir) else set()
    r = run(["--notification"], outside, status_dir, stdin=permission)
    after = set(os.listdir(status_dir)) if os.path.isdir(status_dir) else set()
    if r.returncode == 0 and before == after:
        ok("--notification self-guards outside a sapa stream")
    else:
        bad("--notification self-guard failed (rc=%d, new: %r)" % (r.returncode, after - before))

    # --- --active: clear a stale needs-you on resumed work, and only then ---
    # The PreToolUse hook fires on every tool call, so --active must downgrade a
    # stale needs-you and otherwise not write the file at all. The no-op cases
    # seed a distinct past `updated` directly and assert the entry is untouched,
    # which pins down "no write" rather than merely "no state change".
    _, awt, abranch = make_stream(os.path.join(d, "active"), branch="66-resume")
    apath = os.path.join(status_dir, abranch + ".json")

    def write_entry(data):
        os.makedirs(status_dir, exist_ok=True)
        with open(apath, "w", encoding="utf-8") as f:
            json.dump(data, f)

    # needs-you → busy: resuming work clears the stale attention.
    run(["--state", "needs-you"], awt, status_dir)
    r = run(["--active"], awt, status_dir)
    e = read_entry(status_dir, abranch)
    if r.returncode == 0 and e.get("state") == "busy":
        ok("--active downgrades a stale needs-you to busy")
    else:
        bad("--active needs-you->busy wrong (rc=%d): %r" % (r.returncode, e))

    # already busy → no write at all (the common per-tool-call case).
    stale_busy = {"branch": abranch, "state": "busy", "stage": "build",
                  "updated": "2020-01-01T00:00:00Z"}
    write_entry(dict(stale_busy))
    r = run(["--active"], awt, status_dir)
    e = read_entry(status_dir, abranch)
    if r.returncode == 0 and e == stale_busy:
        ok("--active while busy leaves the file untouched (no churn)")
    else:
        bad("--active while busy wrote the file (rc=%d): %r" % (r.returncode, e))

    # idle → no write either.
    stale_idle = {"branch": abranch, "state": "idle", "stage": "build",
                  "updated": "2020-01-01T00:00:00Z"}
    write_entry(dict(stale_idle))
    r = run(["--active"], awt, status_dir)
    e = read_entry(status_dir, abranch)
    if r.returncode == 0 and e == stale_idle:
        ok("--active while idle leaves the file untouched")
    else:
        bad("--active while idle wrote the file (rc=%d): %r" % (r.returncode, e))

    # no status file yet → nothing to clear, and none is created.
    os.remove(apath)
    r = run(["--active"], awt, status_dir)
    if r.returncode == 0 and not os.path.exists(apath):
        ok("--active with no status file creates nothing")
    else:
        bad("--active created a file with no prior state (rc=%d)" % r.returncode)

    # self-guard: --active outside a sapa stream writes nothing, exits 0.
    before = set(os.listdir(status_dir)) if os.path.isdir(status_dir) else set()
    r = run(["--active"], outside, status_dir)
    after = set(os.listdir(status_dir)) if os.path.isdir(status_dir) else set()
    if r.returncode == 0 and before == after:
        ok("--active self-guards outside a sapa stream")
    else:
        bad("--active self-guard failed (rc=%d, new: %r)" % (r.returncode, after - before))

    # --- on_stage: the personal hook `--stage` runs when the stage changes ---
    # The hook appends one line per run to a log: every SAPA_* variable, a variable
    # only the caller exported, and its cwd. Counting lines says how often it ran.
    hook_log = os.path.join(d, "hook.log")
    HOOK = ('printf "%s|%s|%s|%s|%s|%s|%s|%s\\n" "$SAPA_STREAM" "$SAPA_BRANCH" '
            '"$SAPA_WORKTREE" "$SAPA_STAGE" "$SAPA_PREVIOUS_STAGE" "$SAPA_STATE" '
            '"$CALLER_ONLY" "$(pwd)" >> ' + hook_log + '; echo hook-said-this')

    def hook_lines():
        if not os.path.exists(hook_log):
            return []
        with open(hook_log, encoding="utf-8") as f:
            return f.read().splitlines()

    # A real git repo on a branch named differently from the worktree directory,
    # so SAPA_STREAM (the basename) and SAPA_BRANCH (the branch) can't be swapped
    # without a test noticing.
    _, hwt, hstream = make_stream(os.path.join(d, "hook"), branch="149-hooked")
    hbranch = "149-hooked-branch"
    subprocess.run(["git", "init", "-q", hwt], check=True)
    subprocess.run(["git", "-C", hwt, "checkout", "-q", "-b", hbranch], check=True)
    hwt_real = os.path.realpath(hwt)
    hook_env = {"SAPA_STATUS_ON_STAGE": HOOK, "CALLER_ONLY": "from-the-terminal"}

    run(["--state", "busy"], hwt, status_dir, env_extra=hook_env)
    if hook_lines() == []:
        ok("on_stage: --state alone never runs the hook")
    else:
        bad("on_stage: --state ran the hook: %r" % hook_lines())

    r = run(["--stage", "plan"], hwt, status_dir, env_extra=hook_env, cwd=hwt)
    lines = hook_lines()
    want = "|".join([hstream, hbranch, os.path.abspath(hwt), "plan", "", "busy",
                     "from-the-terminal"])
    if r.returncode == 0 and len(lines) == 1 and lines[0].startswith(want + "|"):
        ok("on_stage: the first stage runs the hook with every SAPA_* variable")
    else:
        bad("on_stage: first stage (rc=%d) lines=%r want %r" % (r.returncode, lines, want))
    if lines and os.path.realpath(lines[0].rsplit("|", 1)[1]) == hwt_real:
        ok("on_stage: the hook inherits the caller's cwd")
    else:
        bad("on_stage: hook cwd wrong: %r" % lines)
    if r.stdout == "" and "hook-said-this" in r.stderr:
        ok("on_stage: what the hook prints goes to stderr, not sapa status stdout")
    else:
        bad("on_stage: stdout carried %r" % r.stdout)

    r = run(["--stage", "plan"], hwt, status_dir, env_extra=hook_env)
    if r.returncode == 0 and len(hook_lines()) == 1:
        ok("on_stage: re-asserting the same stage does not re-run the hook")
    else:
        bad("on_stage: same stage re-ran the hook: %r" % hook_lines())

    r = run(["--stage", "build"], hwt, status_dir, env_extra=hook_env)
    lines = hook_lines()
    if r.returncode == 0 and len(lines) == 2 and lines[1].split("|")[3:5] == ["build", "plan"]:
        ok("on_stage: a changed stage runs it with SAPA_PREVIOUS_STAGE set")
    else:
        bad("on_stage: changed stage lines=%r" % lines)

    for flags in (["--active"], ["--notification"], ["--report"], ["--clear"]):
        run(flags, hwt, status_dir, env_extra=hook_env, stdin="")
    if len(hook_lines()) == 2:
        ok("on_stage: --active/--notification/--report/--clear never run the hook")
    else:
        bad("on_stage: a non-stage flag ran the hook: %r" % hook_lines())

    # No override and no settings file: behaviour is exactly as before.
    os.remove(hook_log)
    r = run(["--stage", "gate"], hwt, status_dir)
    if r.returncode == 0 and hook_lines() == [] and r.stderr == "":
        ok("on_stage: with no setting, no hook runs and nothing is printed")
    else:
        bad("on_stage: unset ran something (rc=%d, %r, %r)" % (r.returncode, hook_lines(), r.stderr))

    # The setting is read from ~/.sapa/settings.yaml, quotes stripped, and the
    # settings file `sapa settings init` writes leaves it off as it stands.
    settings_dir = os.path.join(SANDBOX_HOME, ".sapa")
    settings = os.path.join(settings_dir, "settings.yaml")
    subprocess.run([SETTINGS, "init", "--force"], check=True, stdout=subprocess.DEVNULL,
                   env=dict(os.environ, HOME=SANDBOX_HOME))
    with open(settings, encoding="utf-8") as f:
        template = f.read()
    r = run(["--stage", "submit"], hwt, status_dir)
    if "# on_stage:" in template and hook_lines() == [] and r.stderr == "":
        ok("on_stage: a fresh `sapa settings init` file leaves the hook off")
    else:
        bad("on_stage: init template ran the hook: %r %r" % (hook_lines(), r.stderr))
    with open(settings, "w", encoding="utf-8") as f:
        f.write("opener: code -n\non_stage: '" + HOOK + "'\n")
    r = run(["--stage", "watch"], hwt, status_dir)
    lines = hook_lines()
    if r.returncode == 0 and len(lines) == 1 and lines[0].split("|")[3:5] == ["watch", "submit"]:
        ok("on_stage: the hook is read from ~/.sapa/settings.yaml (quotes stripped)")
    else:
        bad("on_stage: settings hook (rc=%d) lines=%r err=%r" % (r.returncode, lines, r.stderr))
    r = run(["--stage", "plan"], hwt, status_dir, env_extra={"SAPA_STATUS_ON_STAGE": ""})
    if r.returncode == 0 and len(hook_lines()) == 1:
        ok("on_stage: an empty SAPA_STATUS_ON_STAGE turns the configured hook off")
    else:
        bad("on_stage: empty override still ran the hook: %r" % hook_lines())

    # A value that is shell with its own quoting at both ends keeps it: only a
    # single wrapping pair of quotes is stripped.
    quoted_log = os.path.join(d, "quoted.log")
    with open(settings, "w", encoding="utf-8") as f:
        f.write('on_stage: "printf" "%s\\n" "$SAPA_STAGE" > "' + quoted_log + '"\n')
    r = run(["--stage", "build"], hwt, status_dir)
    got = open(quoted_log, encoding="utf-8").read() if os.path.exists(quoted_log) else None
    if r.returncode == 0 and got == "build\n":
        ok("on_stage: a value quoted at both ends keeps its own shell quoting")
    else:
        bad("on_stage: shell-quoted value mangled (got %r, err %r)" % (got, r.stderr))
    os.remove(settings)

    # --- on_stage failures warn and never fail sapa status ---
    _, fwt, fbranch = make_stream(os.path.join(d, "hookfail"), branch="149-failing")
    stages = iter(["plan", "build", "gate", "submit", "watch"])

    def failing(command, timeout=None):
        extra = {"SAPA_STATUS_ON_STAGE": command}
        if timeout:
            extra["SAPA_STATUS_HOOK_TIMEOUT"] = timeout
        stage = next(stages)
        started = time.monotonic()
        r = run(["--stage", stage], fwt, status_dir, env_extra=extra)
        return r, stage, time.monotonic() - started

    r, stage, _ = failing("exit 3")
    if (r.returncode == 0 and "on_stage hook exited 3" in r.stderr
            and read_entry(status_dir, fbranch).get("stage") == stage):
        ok("on_stage: a non-zero hook warns, records the stage, exits 0")
    else:
        bad("on_stage: failing hook (rc=%d, %r)" % (r.returncode, r.stderr))

    r, stage, _ = failing("sapa-no-such-hook-command")
    if (r.returncode == 0 and "on_stage hook exited 127" in r.stderr
            and read_entry(status_dir, fbranch).get("stage") == stage):
        ok("on_stage: a missing command warns, records the stage, exits 0")
    else:
        bad("on_stage: missing hook (rc=%d, %r)" % (r.returncode, r.stderr))

    # A slow hook is killed at the timeout, child processes and all: the sleep
    # outlives its shell unless the whole process group goes.
    r, stage, took = failing("sleep 30; echo late", timeout="0.5")
    if (r.returncode == 0 and "ran past 0.5s" in r.stderr and took < 10
            and read_entry(status_dir, fbranch).get("stage") == stage):
        ok("on_stage: a slow hook is killed at the timeout and warns, exits 0")
    else:
        bad("on_stage: slow hook (rc=%d, took %.1fs, %r)" % (r.returncode, took, r.stderr))

print()
print("%d/%d passed" % (pass_, pass_ + fail))
sys.exit(1 if fail else 0)
