# Speedtest core: paths, state files, formatting, Ookla CLI install, detached runner, live refresh.
import copy, fcntl, hashlib, io, json, math, os, re, selectors, shutil, signal, stat, subprocess, sys, syslog, tarfile, tempfile, time, traceback, urllib.request, zlib
from decimal import Context, Decimal, ROUND_HALF_UP
from pathlib import Path

CLI_VERSION = "1.2.0"
CLI_URL = f"https://install.speedtest.net/app/cli/ookla-speedtest-{CLI_VERSION}-linux-x86_64.tgz"
CLI_SHA256 = "5690596c54ff9bed63fa3732f818a05dbc2db19ad36ed68f21ca5f64d5cfeeb7"
CLI_BIN_SHA256 = "31f1124c5ab8acdae6b9fe1741e704df420f9f2e7d429679fabe62075453c051"
CLI_BIN_SIZE = 2613400
CLI_MEMBER = "speedtest"
CLI_ARGS = ["--format", "json", "--progress", "--accept-license", "--accept-gdpr"]
CLI_ENV_KEYS = ("HOME", "LANG", "PATH", "XDG_CONFIG_HOME", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy")
TERMS = (("Open Terms of Use", "https://www.speedtest.net/about/terms"), ("Open EULA", "https://www.speedtest.net/about/eula"),
         ("Open GDPR DPA", "https://www.speedtest.net/gdpr-dpa"))
MAX_ARCHIVE, MAX_BINARY, MAX_STATE = 10 << 20, 16 << 20, 1 << 20
MAX_NUM, MAX_TEXT, MAX_SAMPLES, MAX_LINE, MAX_OUT, MAX_ERR = 1e15, 200, 600, 1 << 16, 4 << 20, 64 << 10
DOWNLOAD_TIMEOUT, DOWNLOAD_TOTAL = 10, 120
WATCHDOG, TICK, POLL, WAIT_TERM, WAIT_KILL, WAIT_REAP, REFRESH_TIMEOUT, MAX_MISSES = 180.0, 1.0, 0.1, 3.0, 3.0, 5.0, 5.0, 3
BAD = "Could not read data from Speedtest"
PROC, PINENTRY = "/proc", "pinentry-gnome3"
ZUNDER_FALLBACK = "~/.cache/zunder-trial/zunder-0.3.6/zunder"
CANCELLED = ("83886179", "83886194")
SELF = os.path.realpath(sys.argv[0])
TOKENS, VIEWS = ("default", "meter", "list"), ("meter", "list")
QUERIES = {"default": "speedtest ", "meter": "speedtest meter ", "list": "speedtest list "}
NUM, STR, BOOL, URL = "num", "str", "bool", "url"
UNITS, PLACES = ("", "K", "M", "G", "T"), (0, 1, 2, 3, 3)
FD_RE = re.compile(r"[0-9]{1,4}")
LENGTH_RE = re.compile(r"[0-9]{1,12}")
URL_RE = re.compile(r"https://([a-z0-9-]+\.)*speedtest\.net/[^\s\x00-\x1f\"'<>\\]{0,200}")
RATE_RE = re.compile(r"Too many requests|Limit reached", re.I)
LOG_RE = re.compile(r"^\[[^\]]*\]\s*\[error\]\s*")
RATE_TEXT = "Speedtest rate limit reached. Ookla blocks frequent tests from the same network, wait a few minutes before running it again."
ACTIVITIES = {"Voice Call": {"SD": 0.05, "HD": 0.1}, "Video Call": {"480": 1, "720": 3, "1080": 5, "4K": 20},
              "Streaming": {"480": 1.5, "720": 5, "1080": 10, "4K": 25}}
PRETTY = dict(p.split("=") for p in (
    "isp=ISP;packetLoss=Packet Loss;bandwidth=Bandwidth;bytes=Bytes;elapsed=Elapsed;high=High Latency;iqm=IQM;jitter=Jitter;low=Low Latency;"
    "latency=Latency;internalIp=Internal IP;name=Name;macAddr=Mac Address;isVpn=Is VPN;externalIp=External IP;id=ID;host=Host;port=Port;"
    "location=Location;country=Country;ip=IP;url=URL;persisted=Persisted;download=Download;interface=Internet Server Provider;ping=Ping;"
    "result=Result;progress=Progress;error=Error;server=Server;upload=Upload").split(";"))
LATENCY = {"jitter": NUM, "high": NUM, "low": NUM, "iqm": NUM}
PING = {"high": NUM, "jitter": NUM, "latency": NUM, "low": NUM, "packetLoss": NUM, "progress": NUM}
SPEED = {"bandwidth": NUM, "bytes": NUM, "elapsed": NUM, "progress": NUM, "latency": LATENCY}
IFACE = {"isp": STR, "externalIp": STR, "internalIp": STR, "isVpn": BOOL, "macAddr": STR, "name": STR}
SERVER = {"country": STR, "host": STR, "id": NUM, "ip": STR, "location": STR, "name": STR, "port": NUM}
RESULT = {"id": STR, "persisted": BOOL, "url": URL}
EMPTY_PROGRESS = {"ping": None, "download": None, "upload": None}
EARLIER = {"download": ("ping",), "upload": ("ping", "download")}


class Err(Exception): pass


# ═══ paths and private files
def xdg(var, default): return Path(os.environ.get(var) or Path.home() / default)
def state_dir(): return xdg("XDG_STATE_HOME", ".local/state") / "zunder-speedtest"
def data_dir(): return xdg("XDG_DATA_HOME", ".local/share") / "zunder-speedtest"
def cli_dir(): return data_dir() / "cli"
def cli_path(): return cli_dir() / CLI_MEMBER
def img_dir(): return run_dir() / "img"
def theme_path(): return xdg("XDG_CONFIG_HOME", ".config") / "zunder/themes/noctalia.css"
def downloads_dir(): return Path(os.environ.get("XDG_DOWNLOAD_DIR") or Path.home() / "Downloads")
def gmt(): return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
def stamp(): return time.strftime("%Y%m%d-%H%M")
def mark(s): return "".join(" " if c in "<>&" else c for c in s)
def run_dir():
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base: raise Err("XDG_RUNTIME_DIR is not set: speedtest keeps its live state there")
    return Path(base) / "zunder-speedtest"
def zunder():
    found = shutil.which("zunder")
    if found: return found
    fallback = os.path.expanduser(ZUNDER_FALLBACK)
    if os.access(fallback, os.X_OK): return fallback
    raise Err(f"zunder was not found in PATH or at {ZUNDER_FALLBACK}")


def private_dir(path):
    if not path.parent.exists(): private_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=True)
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid(): raise Err(f"{path} is not owned by you or not a directory")
    os.chmod(path, 0o700)
def write_private(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f: f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
def save_json(path, data):
    private_dir(path.parent)
    write_private(path, json.dumps(data))
def load_json(path):
    try:
        with open(path, "rb") as f: raw = f.read(MAX_STATE + 1)
        if len(raw) > MAX_STATE: raise ValueError("file too large")
        return json.loads(raw), None
    except FileNotFoundError: return None, None
    except (OSError, ValueError, RecursionError) as e: return None, f"{path.name} unreadable: {e} (fix or delete {path})"
def invalid(path): return f"{path.name} unreadable: invalid content (fix or delete {path})"


# ═══ formatting, thresholds, metadata
def valid_num(v): return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= MAX_NUM
def clean_text(s, n=MAX_TEXT): return "".join(c if c.isprintable() else " " for c in s)[:n]
def to_fixed(x, places): return str(Decimal(x).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP, context=Context(prec=80)))
def speed_str(speed):
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 < speed < math.inf: return "?"
    bits, unit = min(speed, MAX_NUM) * 8.0, 0
    while bits >= 2000 and unit < 4: bits, unit = bits / 1000, unit + 1
    return f"{to_fixed(bits, PLACES[unit])} {UNITS[unit]}bps"
def ping_str(ping): return f"{to_fixed(ping, 1)} ms" if valid_num(ping) and ping else "?"
def percent_str(val):
    if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val): return None
    pct = math.floor(val * 100 + 0.5)
    return None if pct == 100 else f"{pct}%"
def mbps(bandwidth): return bandwidth * 8 / 1000 / 1000 if valid_num(bandwidth) and bandwidth else 0
def qualities(down, up, activity):
    d, u = mbps(down), mbps(up)
    return [q for q, need in activity.items() if d and u and d > need and u > need]
def ago(then, now):
    secs = now - then
    if secs < 60: return "just now"
    if secs < 3600: return f"{int(secs // 60)} min ago"
    if secs < 86400: return f"{int(secs // 3600)} h ago"
    return f"{int(secs // 86400)} d ago"
def pretty_value(v):
    if v is None: return ""
    if isinstance(v, bool): return "Yes" if v else "No"
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
def flat_metadata(data):
    items = []
    for i, (key, value) in enumerate(data.items()):
        if not isinstance(value, dict): items.append((PRETTY.get(key, key), pretty_value(value)))
        else: items += ([None] if i > 0 else []) + [(PRETTY.get(key, key), "")] + flat_metadata(value)
    return items
def reorder(r): return {k: r[k] for k in ("interface", "server", "ping", "download", "upload", "result")}
def text_table(items): return "\n".join("" if it is None else f"{it[0]}: {it[1]}" if it[1] else it[0] for it in items)
def summary(r):
    return "; ".join([f"ISP: {r['isp']}", f"Server: {r['server'].get('name', '')}", f"Ping: {ping_str(r['ping'].get('latency'))}",
                      f"Download: {speed_str(r['download'].get('bandwidth'))}", f"Upload: {speed_str(r['upload'].get('bandwidth'))}",
                      f"Result: {r['result'].get('url', '')}"])
def describe_failure(stderr, rc):
    if "NoNetworkConnection" in stderr: return "The Internet connection appears to be offline."
    if RATE_RE.search(stderr): return RATE_TEXT
    first = next((l for l in (LOG_RE.sub("", line).strip() for line in re.split(r"\r?\n", stderr)) if l), "")
    if first: return f"Speedtest failed: {clean_text(first)}"
    code = "unknown" if rc is None or rc < 0 else rc
    return f"Something went wrong (speedtest exited with code {code}). Please try again."


# ═══ events and run state
def zero(kind): return {NUM: 0, BOOL: False}.get(kind, "") if not isinstance(kind, dict) else zeroed(kind)
def zeroed(schema): return {k: zero(kind) for k, kind in schema.items() if k != "progress"}
def default_result():
    return {"isp": "", "packetLoss": 0, "download": zeroed(SPEED), "upload": zeroed(SPEED), "interface": zeroed(IFACE),
            "ping": zeroed(PING), "server": zeroed(SERVER), "result": zeroed(RESULT)}
def bad(why): return Err(f"{BAD}: {why}")
def clean_value(v, kind, path):
    if isinstance(kind, dict): return clean_section(v, kind, path)
    if kind == NUM and valid_num(v): return v
    if kind == STR and isinstance(v, str): return clean_text(v)
    if kind == BOOL and isinstance(v, bool): return v
    if kind == URL and isinstance(v, str) and (v == "" or URL_RE.fullmatch(v)): return v
    raise bad(f"invalid {path}")
def clean_section(raw, schema, path):
    if not isinstance(raw, dict): raise bad(f"invalid {path}")
    return {k: clean_value(v, schema[k], f"{path}.{k}") for k, v in raw.items() if k in schema and v is not None}
def text_of(ev, key): return "" if ev.get(key) is None else clean_value(ev[key], STR, key)
def number_of(ev, key): return 0 if ev.get(key) is None else clean_value(ev[key], NUM, key)
def clean_interface(ev):
    if not isinstance(ev.get("interface"), dict): raise bad("invalid interface")
    return clean_section({"isp": ev.get("isp"), **ev["interface"]}, IFACE, "interface")
def ev_start(ev): return {"isp": text_of(ev, "isp"), "interface": clean_interface(ev), "server": clean_section(ev.get("server"), SERVER, "server")}
def ev_ping(ev): return {"ping": clean_section(ev.get("ping"), PING, "ping")}
def ev_speed(kind): return lambda ev: {kind: clean_section(ev.get(kind), SPEED, kind)}
def ev_log(ev):
    message = ev.get("message")
    return {"message": clean_text(message)} if ev.get("level") == "error" and isinstance(message, str) else None
def ev_result(ev):
    return {"ping": clean_section(ev.get("ping"), PING, "ping"), "download": clean_section(ev.get("download"), SPEED, "download"),
            "upload": clean_section(ev.get("upload"), SPEED, "upload"), "packetLoss": number_of(ev, "packetLoss"), "isp": text_of(ev, "isp"),
            "interface": clean_interface(ev), "server": clean_section(ev.get("server"), SERVER, "server"),
            "result": clean_section(ev.get("result") or {}, RESULT, "result")}
EVENTS = {"testStart": ev_start, "ping": ev_ping, "download": ev_speed("download"), "upload": ev_speed("upload"), "result": ev_result, "log": ev_log}
def parse_event(line):
    try: ev = json.loads(line)
    except (ValueError, RecursionError): raise bad("not JSON") from None
    if not isinstance(ev, dict): raise bad("not a JSON object")
    kind = ev.get("type")
    if not isinstance(kind, str) or kind not in EVENTS: return None
    data = EVENTS[kind](ev)
    return None if data is None else (kind, data)

def new_state(token, watchdog, tick):
    return {"v": 1, "loading": True, "error": None, "token": token, "limits": {"watchdog": watchdog, "tick": tick},
            "progress": dict(EMPTY_PROGRESS), "samples": {"download": [], "upload": []}, "result": default_result()}
def note_progress(progress, key, val):
    if val: progress[key] = min(float(val), 1.0)
def apply_event(state, kind, data):
    if not state["loading"] or kind == "log": return state
    st = copy.deepcopy(state)
    res, prog = st["result"], st["progress"]
    if kind == "testStart": res.update(interface=data["interface"], isp=data["isp"], server=data["server"])
    elif kind == "ping":
        res["ping"] = data["ping"]
        note_progress(prog, "ping", data["ping"].get("progress"))
    elif kind in ("download", "upload"):
        res[kind] = data[kind]
        for earlier in EARLIER[kind]:
            if prog[earlier] is not None: prog[earlier] = 1.0
        note_progress(prog, kind, data[kind].get("progress"))
        bandwidth = data[kind].get("bandwidth")
        if bandwidth and len(st["samples"][kind]) < MAX_SAMPLES: st["samples"][kind].append(bandwidth)
    else:
        res.update(ping=data["ping"], download=data["download"], upload=data["upload"], packetLoss=data["packetLoss"], interface=data["interface"], result=data["result"])
        res["isp"] = res["isp"] or data["isp"]
        res["server"] = res["server"] if any(res["server"].values()) else data["server"]
        st.update(loading=False, progress=dict(EMPTY_PROGRESS))
    return st
def fail_state(state, message): return {**copy.deepcopy(state), "loading": False, "error": clean_text(message, 300)}
def finish_state(state, rc, stderr):
    if not state["loading"] or state["error"]: return state
    return fail_state(state, describe_failure(stderr, rc) if rc else "Speedtest ended without a result")
def phase_of(state):
    if state["error"]: return "error"
    if not state["loading"]: return "done"
    return next((k for k in ("upload", "download", "ping") if state["progress"][k] is not None), "starting")
def status_label(phase, progress):
    pct = lambda k: percent_str(progress.get(k)) or ""
    return {"starting": "Starting…", "ping": "Measuring latency…", "download": f"Downloading {pct('download')}".strip(),
            "upload": f"Uploading {pct('upload')}".strip(), "done": "Finished", "error": "Failed"}[phase]
def failure_note(error): return error if error.startswith("Speedtest failed") else f"Speedtest failed: {error}"

def clean_result(raw):
    if not isinstance(raw, dict): raise bad("invalid result")
    return {"isp": text_of(raw, "isp"), "packetLoss": number_of(raw, "packetLoss"), "download": clean_section(raw.get("download"), SPEED, "download"),
            "upload": clean_section(raw.get("upload"), SPEED, "upload"), "interface": clean_section(raw.get("interface"), IFACE, "interface"),
            "ping": clean_section(raw.get("ping"), PING, "ping"), "server": clean_section(raw.get("server"), SERVER, "server"),
            "result": clean_section(raw.get("result"), RESULT, "result")}
def clean_samples(raw):
    if not isinstance(raw, dict) or set(raw) != {"download", "upload"}: raise bad("invalid samples")
    if not all(isinstance(v, list) and len(v) <= MAX_SAMPLES and all(valid_num(x) for x in v) for v in raw.values()): raise bad("invalid samples")
    return {k: list(v) for k, v in raw.items()}
def clean_progress(raw):
    if not isinstance(raw, dict) or set(raw) != set(EMPTY_PROGRESS): raise bad("invalid progress")
    if not all(v is None or (valid_num(v) and v <= 1) for v in raw.values()): raise bad("invalid progress")
    return dict(raw)
def clean_limits(raw):
    watchdog_ok = isinstance(raw, dict) and valid_num(raw.get("watchdog")) and 0 < raw["watchdog"] <= 3600
    if not (watchdog_ok and valid_num(raw.get("tick")) and 0.05 <= raw["tick"] <= 60): raise bad("invalid limits")
    return {"watchdog": raw["watchdog"], "tick": raw["tick"]}
def clean_state(raw):
    if not isinstance(raw, dict) or raw.get("v") != 1 or not isinstance(raw.get("loading"), bool) or raw.get("token") not in TOKENS: raise bad("invalid state")
    if raw.get("error") is not None and not isinstance(raw["error"], str): raise bad("invalid error")
    return {"v": 1, "loading": raw["loading"], "error": raw["error"], "token": raw["token"], "limits": clean_limits(raw.get("limits")),
            "progress": clean_progress(raw.get("progress")), "samples": clean_samples(raw.get("samples")), "result": clean_result(raw.get("result"))}
def clean_last(raw):
    if not isinstance(raw, dict) or not valid_num(raw.get("when")): raise bad("invalid last result")
    return {"when": raw["when"], "result": clean_result(raw.get("result")), "samples": clean_samples(raw.get("samples"))}
def load_checked(path, clean):
    data, err = load_json(path)
    if err or data is None: return None, err
    try: return clean(data), None
    except Err: return None, invalid(path)
def load_run(): return load_checked(run_dir() / "run.json", clean_state)
def save_run(state): save_json(run_dir() / "run.json", state)
def load_last(): return load_checked(state_dir() / "last.json", clean_last)
def store_last(state):
    _, err = load_last()
    if err: raise Err(err)
    save_json(state_dir() / "last.json", {"when": time.time(), "result": state["result"], "samples": state["samples"]})


# ═══ consent, view, snapshot
def load_consent():
    data, err = load_json(state_dir() / "consent.json")
    if err is None and data is not None and not (isinstance(data, dict) and isinstance(data.get("accepted"), str)): err = invalid(state_dir() / "consent.json")
    return data, err
def write_consent():
    data, err = load_consent()
    if err: raise Err(err)
    if data is None: save_json(state_dir() / "consent.json", {"version": 1, "accepted": gmt()})
def require_consent():
    data, err = load_consent()
    if err: raise Err(err)
    if data is None: raise Err("accept the Ookla terms first: open speedtest and press Enter on the consent row")
def load_view():
    path = state_dir() / "view"
    try: raw = path.read_text().strip()
    except FileNotFoundError: return "meter", None
    except (OSError, ValueError) as e: return "meter", f"view unreadable: {e} (fix or delete {path})"
    if raw in VIEWS: return raw, None
    return "meter", f"view unreadable: {clean_text(raw, 20)!r} is not meter or list (fix or delete {path})"
def set_view(view):
    if view not in VIEWS: raise Err("view must be meter or list")
    _, err = load_view()
    if err: raise Err(err)
    private_dir(state_dir())
    write_private(state_dir() / "view", view)
def lock_held():
    try: fd = os.open(run_dir() / "run.lock", os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError: return False
    try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: return True
    finally: os.close(fd)
    return False
def run_mtime():
    try: return os.stat(run_dir() / "run.json").st_mtime
    except FileNotFoundError: return None
def snapshot():
    consent, cerr = load_consent()
    run, rerr = load_run()
    last, lerr = load_last()
    view, verr = load_view()
    why = cli_status()
    return {"consent": consent is not None, "installed": why == "", "cli_why": why, "run": run, "run_when": run_mtime(), "running": bool(run) and lock_held(),
            "last": last, "view": view, "errors": [e for e in (cerr, rerr, lerr, verr) if e], "fatal": bool(cerr or rerr)}
def view_data(snap):
    run, last = snap["run"], snap["last"]
    if run:
        stale = run["loading"] and not snap["running"]
        data = {**run, "loading": False, "error": "Speedtest was interrupted: the runner stopped before the result"} if stale else run
        return {"phase": phase_of(data), "loading": data["loading"], "progress": data["progress"], "samples": data["samples"],
                "result": data["result"], "error": data["error"], "when": snap["run_when"] or time.time()}
    if last: return {"phase": "done", "loading": False, "progress": dict(EMPTY_PROGRESS), "samples": last["samples"], "result": last["result"], "error": None, "when": last["when"]}
    return None


# ═══ notifications and the confirm dialog
def notify(msg):
    msg = mark(msg)
    syslog.syslog(msg[:1000])
    try:
        if subprocess.run(["notify-send", "-a", "speedtest", "--", msg[:300]], timeout=5).returncode == 0: return
    except (OSError, subprocess.TimeoutExpired): pass
    print(msg, file=sys.stderr)
def pinentry(desc, command, prompt):
    script = f"SETTITLE speedtest\nSETDESC {desc}\nSETPROMPT {prompt}\n{command}\nBYE\n"
    try: return subprocess.run([PINENTRY], capture_output=True, text=True, timeout=55, input=script).stdout.splitlines()
    except OSError: raise Err(f"{PINENTRY} is not available") from None
    except subprocess.TimeoutExpired: raise Err("the dialog timed out") from None
def confirm(desc):
    lines = pinentry(desc, "CONFIRM", "OK")
    if len(lines) < 6 or not all(l.startswith("OK") for l in lines[:4]): raise Err("the dialog did not start")
    last = lines[4:-1][-1]
    if last.startswith("OK"): return True
    if any(c in last for c in CANCELLED): return False
    raise Err(f"the dialog failed: {last[:80]}")


# ═══ the installed CLI: pinned download, pinned binary, private directories
def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20): h.update(chunk)
    return h.hexdigest()
def private_problem(path):
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077: return f"{path} is not a private directory of yours"
    return ""
def cli_status():
    try:
        for folder in (data_dir(), cli_dir()):
            problem = private_problem(folder)
            if problem: return problem
        info = os.lstat(cli_path())
    except FileNotFoundError: return "missing"
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022: return "the Speedtest CLI is not a plain file of yours"
    if info.st_size != CLI_BIN_SIZE: return "the Speedtest CLI size does not match the pinned binary: install it again"
    if file_sha256(cli_path()) != CLI_BIN_SHA256: return "the Speedtest CLI hash does not match the pinned binary: install it again"
    if not os.access(cli_path(), os.X_OK): return "the Speedtest CLI is not executable (noexec mount?)"
    return ""
def cli_ready(): return cli_status() == ""
def cli_env(): return {k: os.environ[k] for k in CLI_ENV_KEYS if k in os.environ}

class HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"): raise Err("refused a redirect to a non-https address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)
def stream_to(resp, dest, clock):
    total, end, read = 0, clock() + DOWNLOAD_TOTAL, getattr(resp, "read1", resp.read)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            while chunk := read(65536):
                total += len(chunk)
                if total > MAX_ARCHIVE: raise Err("the download is too large")
                if clock() > end: raise Err("the download is too slow")
                f.write(chunk)
        if total == 0: raise Err("the download is empty")
    except BaseException:
        Path(dest).unlink(missing_ok=True)
        raise
def fetch_archive(url, dest, opener=None, clock=time.monotonic):
    if not url.startswith("https://"): raise Err("the download address must be https")
    opener = opener or urllib.request.build_opener(HttpsOnly()).open
    try: resp = opener(urllib.request.Request(url, headers={"User-Agent": "zunder-speedtest"}), timeout=DOWNLOAD_TIMEOUT)
    except Err: raise
    except (OSError, ValueError) as e: raise Err(f"download failed: {e}") from None
    try:
        if not resp.geturl().startswith("https://"): raise Err("the download was redirected to a non-https address")
        declared = resp.headers.get("Content-Length")
        if declared is not None and not LENGTH_RE.fullmatch(str(declared)): raise Err("the download has an invalid Content-Length")
        if declared is not None and int(declared) > MAX_ARCHIVE: raise Err("the download is too large")
        stream_to(resp, dest, clock)
    except OSError as e: raise Err(f"download failed: {e}") from None
    finally: resp.close()
def read_archive(path):
    with open(path, "rb") as f: return f.read(MAX_ARCHIVE + 1)
def read_member(data):
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            for m in tf:
                if m.name != CLI_MEMBER: continue
                if not m.isreg(): raise Err("the speedtest member is not a regular file")
                if m.size > MAX_BINARY: raise Err("the speedtest binary is too large")
                with tf.extractfile(m) as f: blob = f.read(m.size)
                if len(blob) != m.size: raise Err("the archive cannot be read: truncated")
                return blob
    except (tarfile.TarError, EOFError, OSError, zlib.error) as e: raise Err(f"the archive cannot be read: {e}") from None
    raise Err("the archive has no file named speedtest")
def place_cli(blob):
    private_dir(cli_dir())
    fd, tmp = tempfile.mkstemp(dir=cli_dir(), prefix=".speedtest-")
    try:
        with os.fdopen(fd, "wb") as f: f.write(blob)
        os.chmod(tmp, 0o755)
        os.replace(tmp, cli_path())
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
def install_cli(fetch=None, sha256=None, url=None):
    require_consent()
    fetch, sha256, url = fetch or fetch_archive, sha256 or CLI_SHA256, url or CLI_URL
    if not url.startswith("https://"): raise Err("the download address must be https")
    if cli_ready(): return "Speedtest CLI already installed"
    private_dir(data_dir())
    tmp = Path(tempfile.mkdtemp(dir=data_dir(), prefix=".tmp-"))
    try:
        fetch(url, tmp / "archive.tgz")
        data = read_archive(tmp / "archive.tgz")
        if len(data) > MAX_ARCHIVE: raise Err("the download is too large")
        if hashlib.sha256(data).hexdigest() != sha256: raise Err("the download hash does not match the pinned sha256: nothing installed")
        blob = read_member(data)
        if len(blob) != CLI_BIN_SIZE or hashlib.sha256(blob).hexdigest() != CLI_BIN_SHA256:
            raise Err("the extracted binary does not match the pinned sha256 and size: nothing installed")
        place_cli(blob)
    except OSError as e: raise Err(f"install failed: {e}") from None
    finally: shutil.rmtree(tmp, ignore_errors=True)
    return f"Speedtest CLI {CLI_VERSION} installed (sha256 verified)"
def clear_cli():
    if cli_dir().exists() or cli_dir().is_symlink(): shutil.rmtree(cli_dir())


# ═══ process identity, start and cancel
def start_of(pid):
    try: fields = Path(f"{PROC}/{pid}/stat").read_bytes().decode("utf-8", "replace").rpartition(")")[2].split()
    except OSError: return None
    try: return int(fields[19])
    except (ValueError, IndexError): return None
def send(pid, start, sig):
    if start_of(pid) != start: return False
    try: os.killpg(pid, sig)
    except ProcessLookupError: return False
    return True
def wait_unlocked(limit):
    end = time.monotonic() + limit
    while lock_held():
        if time.monotonic() >= end: return False
        time.sleep(POLL)
    return True
def runner_identity():
    data, err = load_json(run_dir() / "runner.json")
    ok = isinstance(data, dict) and isinstance(data.get("pid"), int) and data["pid"] > 1 and isinstance(data.get("start"), (int, str))
    if err or not ok: raise Err("cannot stop the running speedtest: its runner cannot be identified")
    return data["pid"], data["start"]
def cancel_previous():
    if not lock_held(): return
    pid, start = runner_identity()
    for sig, wait in ((signal.SIGTERM, WAIT_TERM), (signal.SIGKILL, WAIT_KILL)):
        if not send(pid, start, sig): break
        if wait_unlocked(wait): return
    if lock_held(): raise Err("cannot stop the running speedtest")
def start_run(token, watchdog=WATCHDOG, tick=TICK):
    require_consent()
    why = cli_status()
    if why: raise Err("the Speedtest CLI is not installed" if why == "missing" else why)
    if start_of(os.getpid()) is None: raise Err("cannot read process start times: not starting a run")
    private_dir(run_dir())
    fd = os.open(run_dir() / "run.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise Err("a speedtest is already running") from None
        _, err = load_run()
        if err: raise Err(err)
        save_run(new_state(token, watchdog, tick))
        child = subprocess.Popen([sys.executable, "-I", "-B", SELF, "--runner", str(fd)], pass_fds=(fd,), start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        start = start_of(child.pid)
        if start is None:
            os.killpg(child.pid, signal.SIGKILL)
            raise Err("cannot identify the speedtest runner process")
        save_json(run_dir() / "runner.json", {"pid": child.pid, "start": start})
    finally: os.close(fd)
def restart(token, watchdog=WATCHDOG, tick=TICK):
    require_consent()
    cancel_previous()
    start_run(token, watchdog, tick)


# ═══ live refresh: zunder re-runs the open speedtest search in place, and ignores it when hidden or elsewhere
def refresh():
    try: out = subprocess.run([zunder(), "refresh", "speedtest"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=REFRESH_TIMEOUT)
    except (Err, OSError) as e:
        syslog.syslog(f"speedtest: zunder refresh failed: {e}")
        return False
    except subprocess.TimeoutExpired:
        syslog.syslog("speedtest: zunder refresh timed out")
        return False
    if out.returncode: syslog.syslog(f"speedtest: zunder refresh exited {out.returncode}: {out.stderr[:200]!r}")
    return out.returncode == 0
def zunder_found():
    try: return bool(zunder())
    except Err: return False

class Refresher:
    def __init__(self, interval, live, start):
        self.interval, self.live, self.next, self.off, self.misses = interval, live, start + interval, False, 0

    def step(self, now):
        if not self.live or self.off or now < self.next: return False
        self.next = now + self.interval
        if refresh(): self.misses = 0
        else:
            self.misses += 1
            if self.misses >= MAX_MISSES:
                self.off = True
                syslog.syslog(f"speedtest: live refresh stopped: {MAX_MISSES} refreshes failed (zunder without the refresh command?)")
        return True


# ═══ the detached runner
class Runner:
    def __init__(self, state):
        self.state, self.buf, self.total, self.err, self.logs = state, b"", 0, bytearray(), []
        self.cancelled, self.told, self.live = False, False, zunder_found()

    def commit(self, state):
        self.state = state
        save_run(state)
    def commit_safe(self, state):
        try: self.commit(state)
        except OSError as e: notify(f"speedtest: cannot write the run state: {e}")
    def stop(self, *_): self.cancelled = True
    def error_text(self): return self.err.decode("utf-8", "replace") + "\n" + "\n".join(self.logs)
    def keep_last(self):
        try: store_last(self.state)
        except (Err, OSError) as e: notify(f"speedtest: result not saved: {e}")
    def line(self, raw):
        if len(raw) > MAX_LINE: raise bad("line too long")
        text = raw.decode("utf-8", "replace").strip()
        if not text: return
        try: parsed = parse_event(text)
        except Err as e:
            syslog.syslog(f"speedtest: {e}: {text[:200]}")
            raise
        if parsed is None: return
        kind, data = parsed
        if kind == "log" and len(self.logs) < 50: self.logs.append(f"[log] [error] {data['message']}")
        elif kind != "log":
            self.commit(apply_event(self.state, kind, data))
            if kind == "result": self.keep_last()
    def feed(self, chunk):
        self.total += len(chunk)
        if self.total > MAX_OUT: raise bad("output too large")
        *lines, self.buf = (self.buf + chunk).split(b"\n")
        if len(self.buf) > MAX_LINE: raise bad("line too long")
        for raw in lines: self.line(raw)
    def read(self, sel, key):
        chunk = os.read(key.fd, 65536)
        if not chunk: sel.unregister(key.fileobj)
        elif key.data == "err": self.err += chunk[:max(0, MAX_ERR - len(self.err))]
        else: self.feed(chunk)
    def pump(self, proc):
        limits, sel = self.state["limits"], selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ, "out")
        sel.register(proc.stderr, selectors.EVENT_READ, "err")
        start = time.monotonic()
        refresher = Refresher(limits["tick"], self.live, start)
        while sel.get_map() and not self.cancelled:
            if time.monotonic() - start > limits["watchdog"]: raise Err(f"Speedtest timed out after {limits['watchdog']:g} s")
            for key, _ in sel.select(POLL): self.read(sel, key)
            refresher.step(time.monotonic())
        if self.buf.strip() and not self.cancelled: self.line(self.buf)
    def reap(self, proc, kill):
        if kill and proc.poll() is None: proc.kill()
        try: return proc.wait(timeout=WAIT_REAP)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()
    def execute(self):
        why = cli_status()
        if why:
            self.commit_safe(fail_state(self.state, why))
            return
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        if not self.live: syslog.syslog("speedtest: zunder not found, no live refresh")
        proc = subprocess.Popen([str(cli_path()), *CLI_ARGS], env=cli_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        failure, done = None, False
        try:
            self.pump(proc)
            done = True
        except Err as e: failure = str(e)
        except OSError as e:
            failure = f"cannot write the run state: {e}"
            self.told = True
            notify(failure_note(failure))
        finally: rc = self.reap(proc, kill=not done or self.cancelled)
        loading = self.state["loading"]
        if loading and self.cancelled: self.commit_safe(fail_state(self.state, "Speedtest cancelled"))
        elif failure and loading: self.commit_safe(fail_state(self.state, failure))
        else: self.commit_safe(finish_state(self.state, rc, self.error_text()))
    def conclude(self):
        if self.cancelled: return
        error, res = self.state["error"], self.state["result"]
        message = failure_note(error) if error else (
            f"Speedtest finished: ping {ping_str(res['ping'].get('latency'))}, download {speed_str(res['download'].get('bandwidth'))}, "
            f"upload {speed_str(res['upload'].get('bandwidth'))}")
        refreshed = refresh()
        if error and not self.told: notify(message)
        elif not error and not refreshed: notify(message)
    def run(self):
        try:
            self.execute()
            self.conclude()
        except Exception as e:
            syslog.syslog(traceback.format_exc()[:2000])
            self.commit_safe(fail_state(self.state, f"{type(e).__name__}: {e}"))
            notify(failure_note(self.state["error"]))
def run_runner(fd_text):
    if not FD_RE.fullmatch(fd_text): raise Err("bad lock descriptor")
    if not lock_held(): raise Err("the runner must be started by speedtest --run")
    state, err = load_run()
    if err or state is None or not state["loading"]: raise Err(err or "there is no run to execute")
    Runner(state).run()
