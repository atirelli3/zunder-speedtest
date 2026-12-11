# Speedtest selftest, process side: the detached runner, live refresh, cancel, process identity.
import json, os, shutil, signal, subprocess, sys, time
from pathlib import Path
import core as C
import selftest_fx as X
from selftest_fx import alive, cli_pid, eq, fold, ok, read, refuses, reset_logs, run_session, session, start_session, use_session


def portable_proc():
    X.LINUX_PROC = C.start_of(os.getpid()) is not None
    if X.LINUX_PROC:
        return
    X.SKIPPED.append("Linux /proc")
    ps = ["/bin/ps", "-o", "lstart=", "-p"]
    C.start_of = lambda pid: subprocess.run(ps + [str(pid)], capture_output=True, text=True).stdout.strip() or None


def t_proc(root):
    proc = root / "proc"
    (proc / "42").mkdir(parents=True)
    (proc / "42" / "stat").write_text("42 (a) b (c) S 1 " + " ".join(["0"] * 17) + " 987654 0 0")
    (proc / "43").mkdir()
    (proc / "43" / "stat").write_text("garbage")
    with X.patched(C, PROC=str(proc)):
        eq(C.start_of(42), 987654, "field 22 of a name with spaces and brackets")
        eq(C.start_of(43), None)
        eq(C.start_of(44), None)


# ═══ the runner against fake CLI sessions
def write_sessions():
    events = X.normal_events()
    session("normal", out=X.jl(*events))
    session("nolat", out=X.jl(X.TESTSTART, X.ping(1.0), X.speed("download", 0.5, 5e6), X.speed("upload", 0.5, 2e6), X.final()))
    session("split", raw="printf '{\"type\":\"ping\",\"ping\":{\"late'; sleep 0.3; printf 'ncy\":5.0,\"jitter\":1.0,\"progress\":0.5}}\\n'",
            out=X.jl(X.final()))
    noise = X.jl({"type": "log", "message": "hi", "level": "info"}, {"type": "future"})
    session("unknown", out=noise + "\n\n" + X.jl(*events[:2], X.final()))
    session("limit", err="[2026-11-05 10:00:00.000] [error] Configuration - Limit reached", rc=1)
    session("nonet", err="[x] [error] Configuration - NoNetworkConnection", rc=1)
    session("silent", rc=3)
    session("killed", raw="kill -9 $$")
    session("garbage", out="this is not json\n")
    session("badnum", out=X.jl(X.TESTSTART, X.speed("download", 0.5, -5)))
    session("nan", out=X.jl(X.TESTSTART) + '{"type":"ping","ping":{"latency":NaN}}\n')
    session("empty0", rc=0)
    session("longline", raw="head -c 70000 /dev/zero | tr '\\0' 'a'; echo")
    session("endless", raw="head -c 200000 /dev/zero | tr '\\0' 'a'", hang=True)
    session("bigout", raw="head -c 5000000 /dev/zero | tr '\\0' ' ' | fold -w 1000")
    session("flood", raw="printf '[t] [error] Configuration - client error (UnknownException)\\n' >&2; "
                         "head -c 300000 /dev/zero | tr '\\0' 'e' >&2; echo >&2", rc=1)
    resolve = "Configuration - Could not resolve (HostNotFoundException)"
    session("logerr", out=X.jl({"type": "log", "level": "error", "message": resolve},
                               {"type": "log", "level": "info", "message": "fine"}), rc=1)
    session("lognet", out=X.jl({"type": "log", "level": "error", "message": "NoNetworkConnection"}), rc=1)
    session("afterresult", out=X.jl(*events) + "not json after the result\n" + X.jl(X.speed("download", 0.5, 1e6)))
    session("env", raw='env > "$SPEEDTEST_FAKE.env"', out=X.jl(*events))
    session("hang", out=X.jl(X.TESTSTART), hang=True)
    session("garbagehang", out="this is not json\n", hang=True)
    session("resulthang", out=X.jl(*events), hang=True)
    session("slow", out=X.jl(*events), slow=0.2)


def expect_error(name, want):
    reset_logs()
    state = run_session(name, tick=30.0)
    ok(state["loading"] is False and C.phase_of(state) == "error", f"{name}: phase {C.phase_of(state)}")
    ok(want in state["error"], f"{name}: {state['error']!r} lacks {want!r}")
    ok(not (C.state_dir() / "last.json").exists(), f"{name}: an error stores no result")
    ok("Speedtest failed" in read("NOTE_LOG"), f"{name}: no failure notification")
    return state


def t_runner(E, root):
    C.write_consent()
    X.put_cli()
    write_sessions()
    C.save_json(C.state_dir() / "last.json", {"marker": 1})
    marker = (C.state_dir() / "last.json").read_text()
    reset_logs()
    state = run_session("normal", tick=30.0)
    eq(state["error"], None)
    ok(state["loading"] is False and C.phase_of(state) == "done", "normal run is done")
    eq(state["result"]["download"]["bandwidth"], 12500000)
    eq(state["result"]["result"]["url"], X.URL)
    eq(state["token"], "default")
    eq(state["samples"]["download"], [5e6, 9e6, 12.5e6])
    eq(len(state["samples"]["upload"]), 2)
    eq((C.state_dir() / "last.json").read_text(), marker, "a corrupt last.json is not overwritten")
    ok("last.json" in read("NOTE_LOG"), "the user is told the result was not saved")
    (C.state_dir() / "last.json").unlink()
    state = run_session("normal", token="meter", tick=30.0)
    last, err = C.load_last()
    eq(err, None)
    eq(last["result"], state["result"])
    eq(last["samples"], state["samples"])
    eq(X.mode(C.state_dir() / "last.json"), 0o600)
    eq(state["token"], "meter")
    argv = Path(str(X.BIN / "session-normal") + ".argv").read_text().split()
    eq(argv, ["--format", "json", "--progress", "--accept-license", "--accept-gdpr"])
    for name in ("run.json", "runner.json", "run.lock"):
        eq(X.mode(C.run_dir() / name), 0o600, name)
    eq(X.mode(C.run_dir()), 0o700)
    ok(not list(C.run_dir().glob(".run.json.*")), "no temp files")
    eq(list(run_session("nolat", tick=30.0)["result"]["download"]), ["bandwidth", "bytes", "elapsed", "latency"])
    state = run_session("split", tick=30.0)
    eq(state["error"], None)
    eq(state["result"]["ping"]["latency"], 11.0)
    state = run_session("unknown", tick=30.0)
    eq(state["error"], None)
    eq(state["result"]["ping"]["latency"], 11.0)
    state = run_session("afterresult", tick=30.0)
    eq(state["error"], None, "garbage after the result is ignored")
    eq(state["result"]["download"]["bandwidth"], 12500000, "events after the result are ignored")
    (C.state_dir() / "last.json").unlink()
    expect_error("limit", "rate limit")
    expect_error("nonet", "The Internet connection appears to be offline.")
    expect_error("silent", "Something went wrong (speedtest exited with code 3). Please try again.")
    expect_error("killed", "exited with code unknown")
    expect_error("empty0", "Speedtest ended without a result")
    expect_error("flood", "Speedtest failed: Configuration - client error (UnknownException)")
    expect_error("logerr", "Speedtest failed: Configuration - Could not resolve (HostNotFoundException)")
    expect_error("lognet", "The Internet connection appears to be offline.")
    expect_error("longline", C.BAD)
    for name, why in (("garbage", "not JSON"), ("badnum", "download.bandwidth"), ("nan", "ping.latency"),
                      ("endless", "line too long"), ("bigout", "output too large")):
        state = expect_error(name, C.BAD)
        ok(why in state["error"], f"{name}: {state['error']!r} lacks {why!r}")
    reset_logs()
    started = time.monotonic()
    state = run_session("hang", watchdog=1.0, tick=30.0)
    ok(time.monotonic() - started < 4.0, "the watchdog kills the CLI at once")
    ok("timed out after 1 s" in state["error"] and C.phase_of(state) == "error", state["error"])
    ok(not alive(cli_pid("hang")), "hung CLI is dead")
    ok("timed out" in read("NOTE_LOG"), "timeout is notified")
    started = time.monotonic()
    state = run_session("garbagehang", tick=30.0)
    ok(time.monotonic() - started < 4.0, "a bad line kills the CLI at once")
    ok(C.BAD in state["error"], state["error"])
    ok(not alive(cli_pid("garbagehang")), "CLI of a bad run is dead")
    run_session("env", tick=30.0)
    dump = Path(str(X.BIN / "session-env") + ".env").read_text()
    env = dict(line.split("=", 1) for line in dump.splitlines() if "=" in line)
    for key in ("HOME", "PATH", "LANG", "HTTPS_PROXY", "XDG_CONFIG_HOME"):
        ok(key in env, f"{key} reaches the CLI")
    eq(env["HTTPS_PROXY"], "http://proxy.invalid:3128")
    for key in ("XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_DOWNLOAD_DIR", "FAKE_NOTE_LOG",
                "SPEEDTEST_FAKE", "NIRI_SOCKET"):
        ok(key not in env, f"{key} must not reach the CLI")
    X.clear_run()


def t_runner_units(E, root):
    state = fold(X.TESTSTART)
    logged = []
    runner = C.Runner(state)
    with X.patched(C.syslog, syslog=logged.append):
        why = refuses(runner.line, b'{"type":"ping","ping":{"latency":-1}}', what="ping.latency")
    ok(C.BAD in why, why)
    ok(any("ping.latency" in l and '{"type":"ping"' in l for l in logged), f"the reason and the line go to syslog: {logged}")
    refuses(runner.line, b"a" * (C.MAX_LINE + 1), what="line too long")
    long_line = b'{"type":"ping","ping":{"latency":-1,"x":"' + b"a" * 400 + b'"}}'
    logged.clear()
    with X.patched(C.syslog, syslog=logged.append):
        refuses(runner.line, long_line, what=C.BAD)
    ok(len(logged[0]) < 300, "syslog gets only the first 200 characters")
    r, w = os.pipe()
    key = type("Key", (), {"fd": r, "fileobj": None, "data": "err"})()
    sel = type("Sel", (), {"unregister": lambda self, f: None})()
    for _ in range(10):
        os.write(w, b"e" * 8000)
        runner.read(sel, key)
    os.close(r)
    os.close(w)
    eq(len(runner.err), C.MAX_ERR, "stderr is capped")
    refuses(C.run_runner, "x1", what="descriptor")
    refuses(C.run_runner, "12345", what="descriptor")
    refuses(C.run_runner, "99", what="started by")
    X.put_cli("exit 0\n")
    C.cli_path().write_bytes(b"#!/bin/sh\nexit 1\n")
    tampered = C.Runner(fold(X.TESTSTART))
    tampered.execute()
    ok("hash does not match" in tampered.state["error"], tampered.state["error"])
    ok(tampered.state["loading"] is False, "a tampered CLI is never executed")
    X.clear_run()
    X.put_cli()


def t_start_guards(E, root):
    shutil.rmtree(C.data_dir())
    refuses(C.start_run, "default", what="not installed")
    X.put_cli()
    C.cli_path().write_bytes(C.cli_path().read_bytes().replace(b"cat", b"dog"))
    refuses(C.start_run, "default", what="hash does not match")
    X.put_cli()
    with X.patched(C, start_of=lambda pid: None):
        refuses(C.start_run, "default", what="start time")
    ok(not (C.run_dir() / "run.json").exists() and not C.lock_held(), "nothing was started")


# ═══ the refresher
class Calls:
    def __init__(self, results=True):
        self.results, self.count = results, 0

    def refresh(self):
        self.count += 1
        return self.results if isinstance(self.results, bool) else self.results.pop(0)


def drive(calls, times, live=True):
    logs = []
    refresher = C.Refresher(1.0, live, 0.0)
    with X.patched(C, refresh=calls.refresh), X.patched(C.syslog, syslog=logs.append):
        ticks = [refresher.step(t) for t in times]
    return refresher, ticks, logs


def t_refresher():
    tenths = [i / 10 for i in range(31)]
    calls = Calls()
    _, ticks, _ = drive(calls, tenths)
    eq([t for t, hit in zip(tenths, ticks) if hit], [1.0, 2.0, 3.0], "one tick per second, not per poll")
    eq(calls.count, 3)
    calls = Calls(False)
    refresher, _, logs = drive(calls, [float(i) for i in range(1, 9)])
    eq(calls.count, C.MAX_MISSES, "stops after MAX_MISSES failed refreshes")
    ok(refresher.off, "switched off")
    eq(sum("failed" in l for l in logs), 1, f"the cutoff is logged once: {logs}")
    calls = Calls([False, False, True, False, False, True, True])
    refresher, _, _ = drive(calls, [float(i) for i in range(1, 8)])
    ok(not refresher.off and calls.count == 7, "a success resets the failure count")
    calls = Calls()
    _, ticks, _ = drive(calls, [1.0, 2.0], live=False)
    eq((ticks, calls.count), ([False, False], 0), "no zunder, no ticks")
    calls = Calls()
    _, ticks, _ = drive(calls, [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0] + [5.0] * 3)
    eq(calls.count, 5, "there is no visibility latch: ticking just continues")


def t_refresh_call(root):
    X.clear_run()
    reset_logs()
    eq(C.refresh(), True)
    eq(read("ZUNDER_LOG").split(), ["refresh", "speedtest"], "the tick argv is exactly: refresh speedtest")
    logs = []
    X.sh_script(X.BIN / "zunder", X.ZUNDER_OLD)
    with X.patched(C.syslog, syslog=logs.append):
        eq(C.refresh(), False)
    ok(any("exited 3" in l and "unknown command" in l for l in logs), f"an old zunder is logged: {logs}")
    X.sh_script(X.BIN / "zunder", "exec sleep 5\n")
    logs.clear()
    with X.patched(C.syslog, syslog=logs.append), X.patched(C, REFRESH_TIMEOUT=0.3):
        eq(C.refresh(), False)
    ok(any("timed out" in l for l in logs), f"a hung zunder is logged: {logs}")
    X.sh_script(X.BIN / "zunder", X.ZUNDER)
    logs.clear()
    with X.path_of(root / "minbin"), X.patched(C.syslog, syslog=logs.append):
        refuses(C.zunder, what="zunder")
        eq(C.refresh(), False)
    ok(any("not found" in l for l in logs), f"a missing zunder is logged: {logs}")
    ok(C.zunder().endswith("zunder"), "zunder resolves from PATH")
    ok(C.Runner(fold(X.TESTSTART)).live, "live refresh is on when zunder resolves")
    with X.path_of(root / "minbin"):
        ok(not C.Runner(fold(X.TESTSTART)).live, "live refresh is off when zunder cannot be found")
    for name in ("core.py", "charts.py"):
        ok("niri" not in (X.HERE / name).read_text(), f"{name} must not mention niri")
    ok("niri" not in Path(X.ENTRY).read_text(), "the entry must not mention niri")


# ═══ live refresh through real runners
def zlog(): return read("ZUNDER_LOG").splitlines()
def run_files(): return sorted(p.name for p in C.run_dir().iterdir())


def t_refresh(E, root):
    X.put_cli()
    reset_logs()
    run_session("slow", token="meter", tick=0.15)
    calls = zlog()
    ok(len(calls) >= 6, f"the slow run ticked: {calls}")
    eq(calls[-1], "refresh speedtest 1", "the final refresh comes after the result was written")
    ok(all(c in ("refresh speedtest 0", "refresh speedtest 1") for c in calls), f"every tick is exactly: refresh speedtest: {calls}")
    ok(all(c == "refresh speedtest 0" for c in calls[:5]), f"the first ticks happen while the test runs: {calls}")
    ok(len(calls) <= 16, f"ticks follow the interval: {len(calls)}")
    eq(read("NIRI_LOG"), "", "niri is never called")
    ok("query" not in run_files(), f"no query file: {run_files()}")
    ok("Speedtest finished" not in read("NOTE_LOG"), "a successful final refresh needs no notification")
    reset_logs()
    run_session("normal", token="list", tick=30.0)
    eq(zlog(), ["refresh speedtest 1"], "exactly one final refresh, whatever the view")
    reset_logs()
    run_session("limit", tick=30.0)
    eq(zlog(), ["refresh speedtest 1"], "an error is refreshed too")
    ok("Speedtest failed" in read("NOTE_LOG"), "and notified")
    reset_logs()
    X.sh_script(X.BIN / "zunder", X.ZUNDER_OLD)
    run_session("slow", tick=0.15)
    eq(len(zlog()), C.MAX_MISSES + 1, f"an old zunder: {C.MAX_MISSES} ticks, then only the final refresh: {zlog()}")
    ok("Speedtest finished" in read("NOTE_LOG") and "100.00 Mbps" in read("NOTE_LOG"), "a failed final refresh falls back to a notification")
    X.sh_script(X.BIN / "zunder", X.ZUNDER)
    reset_logs()
    start_session("slow", "list", tick=0.15)
    time.sleep(0.4)
    notes = []
    with X.patched(C, notify=notes.append):
        E.act(["--view", "meter"])
    X.wait_free()
    eq((C.state_dir() / "view").read_text().strip(), "meter", "the view toggle still stores the view")
    ok(all(c.startswith("refresh speedtest ") for c in zlog()), f"a view toggle changes nothing for the runner: {zlog()}")
    ok("query" not in run_files(), f"no query file after a toggle: {run_files()}")
    (C.state_dir() / "view").unlink()
    reset_logs()
    with X.path_of(root / "minbin"):
        started = time.monotonic()
        run_session("slow", tick=0.15)
    eq(zlog(), [], "no zunder, no ticks")
    ok("Speedtest finished" in read("NOTE_LOG"), "and the result is notified instead")
    ok(time.monotonic() - started < 10, "no unbounded loop")
    eq(sorted(set(run_files()) - {"img"}), ["run.json", "run.lock", "runner.json"], "the run dir holds only the run state")
    eq(read("NIRI_LOG"), "", "niri was never called, not even by the final refresh")



def t_failures(E, root):
    X.put_cli()
    reset_logs()
    start_session("slow", tick=30.0)
    time.sleep(0.3)
    run_json = C.run_dir() / "run.json"
    run_json.unlink()
    run_json.mkdir()
    X.wait_free()
    notes = read("NOTE_LOG").splitlines()
    ok(len(notes) >= 2, f"the user is told twice: {notes}")
    ok(notes[0].startswith("-a speedtest -- Speedtest failed: cannot write the run state"), f"told first, before the retry: {notes}")
    ok(notes[1].startswith("-a speedtest -- speedtest: cannot write the run state"), f"told again when the retry fails: {notes}")
    ok(not alive(cli_pid("slow")), "the CLI is reaped after a write failure")
    run_json.rmdir()
    reset_logs()
    use_session("normal")
    C.save_json(C.state_dir() / "last.json", {"marker": 1})
    last = C.state_dir() / "last.json"
    marker = last.read_text()
    def full(state): raise OSError(28, "No space left on device")

    with X.patched(C, store_last=full):
        runner = C.Runner(fold(*X.normal_events()))
        runner.keep_last()
    ok("not saved" in read("NOTE_LOG") and "No space" in read("NOTE_LOG"), read("NOTE_LOG"))
    eq(last.read_text(), marker)
    last.unlink()


# ═══ cancel and identity
def t_cancel(E, root):
    X.put_cli()
    real = {k: getattr(C, k) for k in ("WAIT_TERM", "WAIT_KILL")}
    reset_logs()
    start_session("slow", tick=30.0)
    ok(C.lock_held(), "runner holds the lock")
    refuses(C.start_run, "default", what="already running")
    ok(C.lock_held(), "a refused start leaves the runner alone")
    old_cli = cli_pid("slow")
    ident = json.loads((C.run_dir() / "runner.json").read_text())
    eq(set(ident), {"pid", "start"})
    ok(alive(ident["pid"]) and alive(old_cli), "both processes run")
    wrong = ident["start"] + 1 if isinstance(ident["start"], int) else f"{ident['start']}-x"
    (C.run_dir() / "runner.json").write_text(json.dumps({**ident, "start": wrong}))
    C.WAIT_TERM = C.WAIT_KILL = 1.0
    began = time.monotonic()
    refuses(C.restart, "default", what="cannot")
    ok(time.monotonic() - began < 0.8, "a mismatching identity is refused at once")
    ok(C.lock_held() and alive(ident["pid"]) and alive(old_cli), "nothing was signalled")
    (C.run_dir() / "runner.json").write_text("{bad")
    refuses(C.restart, "default", what="cannot")
    ok(C.lock_held() and alive(ident["pid"]), "unreadable identity")
    (C.run_dir() / "runner.json").unlink()
    refuses(C.restart, "default", what="cannot")
    ok(C.lock_held() and alive(ident["pid"]), "missing identity")
    (C.run_dir() / "runner.json").write_text(json.dumps(ident))
    C.WAIT_TERM = C.WAIT_KILL = 3.0
    use_session("normal")
    C.restart("meter", tick=30.0)
    X.wait_free()
    ok(not alive(ident["pid"]) and not alive(old_cli), "the previous run is gone")
    state, err = C.load_run()
    eq(err, None)
    ok(state["error"] is None and C.phase_of(state) == "done" and state["token"] == "meter", "the new run finished")
    reset_logs()
    (C.run_dir() / "runner.json").unlink()
    C.restart("default", tick=30.0)
    X.wait_free()
    eq(C.load_run()[0]["error"], None, "restart without anything running needs no identity")
    start_session("slow", tick=30.0)
    ident = json.loads((C.run_dir() / "runner.json").read_text())
    use_session("normal")
    ok(C.send(ident["pid"], ident["start"], signal.SIGTERM), "identity-checked signal")
    X.wait_free()
    state, err = C.load_run()
    eq(err, None)
    ok(state["loading"] is False and "cancelled" in state["error"], state["error"])
    ok("Speedtest failed" not in read("NOTE_LOG"), "a cancel is not a failure")
    ok(not alive(cli_pid("slow")), "the CLI died with the cancel")
    ok("cancelled" in E.build("")[0]["title"], "the cancel is shown")
    X.clear_run()
    reset_logs()
    use_session("resulthang")
    C.start_run("default", tick=30.0)
    end = time.monotonic() + 15
    while C.load_run()[0]["loading"]:
        ok(time.monotonic() < end, "the result never arrived")
        time.sleep(0.05)
    ident = json.loads((C.run_dir() / "runner.json").read_text())
    ok(C.send(ident["pid"], ident["start"], signal.SIGTERM), "cancel while the CLI lingers")
    X.wait_free()
    state, _ = C.load_run()
    eq(state["error"], None, "a SIGTERM after the result must not overwrite it")
    eq(state["result"]["result"]["url"], X.URL)
    ok(not alive(cli_pid("resulthang")), "the lingering CLI is reaped")
    X.clear_run()
    for key, value in real.items():
        setattr(C, key, value)
    if not X.LINUX_PROC:
        return
    victim = subprocess.Popen(["sleep", "30"], start_new_session=True)
    start = C.start_of(victim.pid)
    ok(start and C.send(victim.pid, start + 1, signal.SIGKILL) is False and victim.poll() is None, "mismatch is refused")
    ok(C.send(victim.pid, start, signal.SIGTERM) is True, "match is signalled")
    eq(victim.wait(timeout=3), -signal.SIGTERM)
    eq(C.send(999999, 1, signal.SIGTERM), False)
    plain = subprocess.Popen(["sleep", "30"])
    eq(C.send(plain.pid, C.start_of(plain.pid), signal.SIGKILL), False, "not a group leader")
    ok(plain.poll() is None, "plain process untouched")
    plain.kill()
    plain.wait()
    group = subprocess.Popen(["sh", "-c", "sleep 30 & echo $!; wait"], start_new_session=True, stdout=subprocess.PIPE, text=True)
    kid = int(group.stdout.readline())
    ok(alive(kid), "child runs")
    ok(C.send(group.pid, C.start_of(group.pid), signal.SIGKILL), "group kill")
    group.wait(timeout=3)
    time.sleep(0.3)
    ok(not alive(kid), "the whole process group died")
    group.stdout.close()


def run(E, root):
    t_runner(E, root)
    t_runner_units(E, root)
    t_start_guards(E, root)
    t_refresher()
    t_refresh_call(root)
    t_refresh(E, root)
    t_failures(E, root)
    t_cancel(E, root)
