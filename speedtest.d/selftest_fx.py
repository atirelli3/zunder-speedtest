# Speedtest selftest fixtures: isolated dirs, fake binaries on PATH, fake CLI sessions, event builders.
import contextlib, fcntl, hashlib, json, os, re, shlex, shutil, stat, subprocess, tempfile, time
import xml.etree.ElementTree as ET
from pathlib import Path
import core as C

HERE = Path(__file__).resolve().parent
ENTRY = C.SELF
URL = "https://www.speedtest.net/result/c/abc-123"
NASTY = "<b>x</b> & \"q\" 'a'"
SKIPPED = []
ROOT = BIN = None
LINUX_PROC = False
WRAPPER = '#!/bin/sh\nSPEEDTEST_FAKE=$(cat "${0%/*}/session")\nprintf \'%s\\n\' "$@" > "$SPEEDTEST_FAKE.argv"\n. "$SPEEDTEST_FAKE"\n'
NIRI_TRIPWIRE = 'echo "$@" >> "$FAKE_NIRI_LOG"\n'
RSVG = ('while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2;; -w) w="$2"; shift 2;; *) in="$1"; shift;; esac; done\n'
        'echo "$w $in" >> "$FAKE_RSVG_LOG"; cp "$in" "$FAKE_RSVG_LAST"\n'
        '[ -n "$FAKE_RSVG_SLEEP" ] && exec sleep "$FAKE_RSVG_SLEEP"\n'
        '[ -n "$FAKE_RSVG_FAIL" ] && { [ "$FAKE_RSVG_FAIL" = all ] || [ "$FAKE_RSVG_FAIL" = "$w" ]; } &&'
        ' { echo "boom" >&2; exit 1; }\n'
        '[ -n "$FAKE_RSVG_BAD" ] && { echo junk > "$out"; exit 0; }\n'
        'printf \'\\211PNG\\r\\n\\032\\n\' > "$out"; head -c 64 /dev/zero >> "$out"\n')
ZUNDER = ('echo "$@ $(grep -c \'"loading": false\' "$XDG_RUNTIME_DIR/zunder-speedtest/run.json" 2>/dev/null)"'
          ' >> "$FAKE_ZUNDER_LOG"\n')
ZUNDER_OLD = 'echo "$@" >> "$FAKE_ZUNDER_LOG"\necho "unknown command: refresh" >&2\nexit 3\n'
WL_COPY = ('printf "%s\\n" "$*" > "$FAKE_WL_ARGS"\n[ -n "$FAKE_WL_SLEEP" ] && exec sleep "$FAKE_WL_SLEEP"\n'
           '[ -n "$FAKE_WL_FAIL" ] && { echo "wl-boom" >&2; exit 2; }\ncat > "$FAKE_WL_DATA"\n')
LOGS = ("NIRI_LOG", "ZUNDER_LOG", "NOTE_LOG", "RSVG_LOG", "RSVG_LAST", "WL_ARGS", "WL_DATA")


def jl(*events): return "\n".join(json.dumps(e) for e in events) + "\n"
def mode(p): return stat.S_IMODE(os.stat(p).st_mode)
def titles(rows): return [r["title"] for r in rows]
def acts(row): return [a["title"] for a in row["actions"]]
def by_title(rows): return {r["title"]: r for r in rows}
def eq(got, want, what=""): assert got == want, f"{what}: got {got!r}, wanted {want!r}"
def ok(cond, what): assert cond, what
def png_ok(p): return Path(p).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def sh_script(path, body):
    Path(path).write_text("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


def refuses(fn, *args, what, **kw):
    wants = (what,) if isinstance(what, str) else what
    try:
        fn(*args, **kw)
    except C.Err as e:
        assert any(w in str(e) for w in wants), f"{getattr(fn, '__name__', fn)} refused with {str(e)!r}, wanted {what!r}"
        return str(e)
    raise AssertionError(f"{getattr(fn, '__name__', fn)} was not refused ({what})")


def svg_ok(markup):
    root = ET.fromstring(markup)
    assert root.tag.endswith("svg"), "root is not svg"
    bad = re.search(r"(?i)\b(nan|inf|infinity)\b", markup)
    assert bad is None, f"non-finite number in markup near {markup[max(0, bad.start() - 40):bad.end() + 10]!r}"
    return root


@contextlib.contextmanager
def path_of(*dirs):
    old = os.environ["PATH"]
    os.environ["PATH"] = os.pathsep.join(map(str, dirs))
    try:
        yield
    finally:
        os.environ["PATH"] = old


@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


# ═══ CLI events
IFACE = {"internalIp": "192.168.1.5", "name": "wlan0", "macAddr": "AA:BB:CC:DD:EE:FF", "isVpn": False, "externalIp": "1.2.3.4"}
SERVER = {"id": 123, "host": "speed.example.net", "port": 8080, "name": "Example ISP", "location": "Milan",
          "country": "Italy", "ip": "5.6.7.8"}
TESTSTART = {"type": "testStart", "timestamp": "t", "isp": "Fastweb", "interface": IFACE, "server": SERVER}


def ping(progress, latency=11.2):
    return {"type": "ping", "ping": {"jitter": 0.4, "latency": latency, "progress": progress}}


def speed(kind, progress, bandwidth, latency=False):
    body = {"bandwidth": bandwidth, "bytes": int(bandwidth * progress), "elapsed": int(progress * 1000), "progress": progress}
    if latency:
        body["latency"] = {"iqm": 30.5, "low": 10.1, "high": 80.2, "jitter": 8.0}
    return {"type": kind, kind: body}


def final(url=URL, **over):
    down, up = speed("download", 1, 12500000, True)["download"], speed("upload", 1, 6250000, True)["upload"]
    del down["progress"], up["progress"]
    event = {"type": "result", "timestamp": "t", "ping": {"jitter": 0.5, "latency": 11.0, "low": 10.0, "high": 12.0},
             "download": down, "upload": up, "packetLoss": 0, "isp": "Fastweb", "interface": IFACE, "server": SERVER,
             "result": {"id": "abc-123", "url": url, "persisted": True}}
    return {**event, **over}


def normal_events():
    return [TESTSTART, ping(0.5), ping(1.0), speed("download", 0.3, 5e6), speed("download", 0.6, 9e6),
            speed("download", 1.0, 12.5e6, True), speed("upload", 0.5, 4e6), speed("upload", 1.0, 6.25e6, True), final()]


def fold(*events):
    state = C.new_state("default", 180.0, 1.0)
    for event in events:
        parsed = C.parse_event(json.dumps(event))
        if parsed:
            state = C.apply_event(state, *parsed)
    return state


def full_result(**over): return {**fold(*normal_events())["result"], **over}


def view_dict(state=None, **over):
    state = state or fold(*normal_events())
    base = {"phase": C.phase_of(state), "loading": state["loading"], "progress": state["progress"],
            "samples": state["samples"], "result": state["result"], "error": state["error"], "when": 1}
    return {**base, **over}


# ═══ isolated environment, fake binaries, fake CLI
def setup(root):
    global ROOT, BIN
    ROOT, BIN = root, root / "bin"
    for var, sub in (("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "run"),
                     ("XDG_CONFIG_HOME", "config"), ("XDG_DOWNLOAD_DIR", "dl"), ("HOME", "home")):
        (root / sub).mkdir()
        os.environ[var] = str(root / sub)
    BIN.mkdir()
    sh_script(BIN / "niri", NIRI_TRIPWIRE)
    sh_script(BIN / "zunder", ZUNDER)
    sh_script(BIN / "notify-send", 'printf "%s\\n" "$*" >> "$FAKE_NOTE_LOG"\n')
    sh_script(BIN / "wl-copy", WL_COPY)
    sh_script(BIN / "rsvg-convert", RSVG)
    for name in ("nobin", "rsvgonly"):
        (root / name).mkdir()
    sh_script(root / "nobin" / "zunder", ZUNDER)
    sh_script(root / "rsvgonly" / "rsvg-convert", RSVG)
    for tool in ("cp", "head"):
        os.symlink(shutil.which(tool), root / "rsvgonly" / tool)
    (root / "minbin").mkdir()
    for tool in ("sleep", "cat", "sed", "tail", "head", "grep", "env"):
        os.symlink(shutil.which(tool), root / "minbin" / tool)
    sh_script(root / "minbin" / "notify-send", 'printf "%s\\n" "$*" >> "$FAKE_NOTE_LOG"\n')
    for var in LOGS:
        os.environ["FAKE_" + var] = str(root / ("fake-" + var.lower()))
    os.environ["PATH"] = os.pathsep.join([str(BIN), os.environ["PATH"]])
    os.environ["HTTPS_PROXY"] = "http://proxy.invalid:3128"
    os.environ["LANG"] = "C"


def pin(blob): C.CLI_BIN_SHA256, C.CLI_BIN_SIZE = hashlib.sha256(blob).hexdigest(), len(blob)


def put_cli(body=None):
    C.private_dir(C.cli_dir())
    sh_script(C.cli_path(), body if body is not None else WRAPPER[len("#!/bin/sh\n"):])
    pin(C.cli_path().read_bytes())
    launcher = ROOT / "launcher.py"
    launcher.write_text(f"import runpy, sys\nsys.dont_write_bytecode = True\nsys.argv[0] = {ENTRY!r}\n"
                        f"sys.path.insert(0, {str(HERE)!r})\nimport core\ncore.CLI_BIN_SHA256 = {C.CLI_BIN_SHA256!r}\n"
                        f"core.CLI_BIN_SIZE = {C.CLI_BIN_SIZE}\nrunpy.run_path({ENTRY!r}, run_name='__main__')\n")
    C.SELF = str(launcher)


def session(name, out="", err="", rc=0, slow=0, hang=False, raw=""):
    body = 'echo $$ > "$SPEEDTEST_FAKE.pid"\n' + raw + "\n"
    if out and slow:
        body += f"while IFS= read -r l; do printf '%s\\n' \"$l\"; sleep {slow}; done <<'EOF'\n{out}EOF\n"
    elif out:
        body += f"cat <<'EOF'\n{out}EOF\n"
    if err:
        body += f"cat >&2 <<'EOF'\n{err}\nEOF\n"
    if hang:
        body += "exec sleep 600\n"
    (BIN / f"session-{name}").write_text(body + f"exit {rc}\n")


def start_session(name, token="default", **kw):
    Path(str(BIN / f"session-{name}") + ".pid").unlink(missing_ok=True)
    use_session(name)
    C.start_run(token, **kw)
    end = time.monotonic() + 15
    while not Path(str(BIN / f"session-{name}") + ".pid").exists():
        assert time.monotonic() < end, f"the {name} CLI did not start"
        time.sleep(0.02)


def use_session(name): (C.cli_dir() / "session").write_text(str(BIN / f"session-{name}"))
def cli_pid(name): return int(Path(str(BIN / f"session-{name}") + ".pid").read_text())


def reset_logs():
    for var in LOGS:
        for suffix in ("", ".n"):
            Path(os.environ["FAKE_" + var] + suffix).unlink(missing_ok=True)


def read(var):
    path = Path(os.environ["FAKE_" + var])
    return path.read_text() if path.exists() else ""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat_file = Path(f"/proc/{pid}/stat")
    return not (stat_file.exists() and stat_file.read_text().rpartition(")")[2].split()[0] == "Z")


def wait_free(limit=25.0):
    end = time.monotonic() + limit
    while C.lock_held():
        assert time.monotonic() < end, "runner did not finish"
        time.sleep(0.05)


def run_session(name, token="default", **kw):
    use_session(name)
    C.start_run(token, **kw)
    wait_free()
    state, err = C.load_run()
    assert err is None, err
    return state


# ═══ staged run state
def lock_in_test():
    C.private_dir(C.run_dir())
    fd = os.open(C.run_dir() / "run.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def clear_run():
    (C.run_dir() / "run.json").unlink(missing_ok=True)


def view_rows(E, query, state, running=False):
    fd = None
    C.save_run(state)
    if running:
        fd = lock_in_test()
    try:
        return E.build(query)
    finally:
        if fd is not None:
            os.close(fd)
        clear_run()


def split_run(command):
    first, _, rest = command.partition("; ")
    return shlex.split(first), shlex.split(rest)
