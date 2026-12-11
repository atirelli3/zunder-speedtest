# Speedtest selftest, UI side: consent and install gates, every view, verbs, images, clipboard, hygiene.
import contextlib, hashlib, io, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
import core as C
import charts as H
import selftest as T
import selftest_fx as X
from selftest_fx import NASTY, URL, acts, by_title, eq, fold, ok, png_ok, refuses, titles, view_rows

TERMS, EULA, GDPR = "https://www.speedtest.net/about/terms", "https://www.speedtest.net/about/eula", "https://www.speedtest.net/gdpr-dpa"
ISSUE = "Image preview unavailable"
GOOD_ACTIONS = ["Show Detailed List", "Open Results in Browser", "Run Again", "Copy Summary", "Copy Section",
                "Copy Meter Image", "Save Meter Image to Downloads", "Clear CLI Cache"]
LIST_TITLES = ["ISP", "Server", "Ping", "Download", "Upload", "Voice Call", "Video Call", "Streaming", "Result Link"]
METER_TITLES = ["Speedtest", "Voice Call", "Video Call", "Streaming", "ISP", "Server", "Ping", "Download", "Upload", "Result"]


def states():
    start = fold(X.TESTSTART)
    return {"start": start, "ping": fold(X.TESTSTART, X.ping(0.5)),
            "down": fold(X.TESTSTART, X.ping(1.0), X.speed("download", 0.62, 9e6)),
            "up": fold(X.TESTSTART, X.ping(1.0), X.speed("download", 1.0, 12e6, True), X.speed("upload", 0.8, 4e6)),
            "done": fold(*X.normal_events()),
            "err": C.fail_state(start, "The Internet connection appears to be offline.")}


def run_of(row): return X.split_run(row["action"]["run"])


# ═══ consent and install gates
def t_gate(E, root):
    for p in (C.state_dir(), C.run_dir(), C.data_dir()):
        shutil.rmtree(p, ignore_errors=True)
    rows = E.build("")
    eq(titles(rows), ["Accept Ookla Terms, EULA and GDPR"])
    eq(rows[0]["hint"], "first run")
    for url in (TERMS, EULA, GDPR):
        ok(url in rows[0]["preview"], f"{url} in the consent text")
    ok("result link" in rows[0]["preview"] and "speedtest.net" in rows[0]["preview"], "publication is stated")
    cmd, reopen = run_of(rows[0])
    eq(cmd[1:], ["--accept", "default"])
    eq(reopen[1:], ["show", "speedtest "])
    eq(set(rows[0]["action"]), {"run"})
    eq(acts(rows[0]), ["Open Terms of Use", "Open EULA", "Open GDPR DPA"])
    eq(rows[0]["actions"][1]["open"], EULA)
    eq(titles(E.build("list")), titles(rows))
    eq(titles(E.build("zzz")), titles(rows))
    C.private_dir(C.state_dir())
    path = C.state_dir() / "consent.json"
    path.write_text("{nope")
    rows = E.build("")
    eq(len(rows), 1)
    ok("consent.json" in rows[0]["title"], rows[0]["title"])
    refuses(C.write_consent, what="consent.json")
    eq(path.read_text(), "{nope", "a corrupt consent file is never overwritten")
    path.unlink()
    run = os.environ.pop("XDG_RUNTIME_DIR")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        E.show("")
    os.environ["XDG_RUNTIME_DIR"] = run
    lines = out.getvalue().splitlines()
    eq(len(lines), 1)
    ok("XDG_RUNTIME_DIR" in json.loads(lines[0])["title"], lines[0])
    notes, fetched = [], []
    with X.patched(C, notify=notes.append, fetch_archive=lambda url, dest, opener=None, clock=None: fetched.append(url)):
        for verb in ("--run", "--restart", "--install"):
            E.act([verb, "default"])
            ok("accept" in notes[-1], f"{verb}: {notes[-1]}")
            ok(not fetched, f"{verb} downloaded")
            ok(not C.run_dir().exists() and not C.data_dir().exists(), f"{verb} created directories")


def t_accept(E, root):
    blob = b"#!/bin/sh\nexit 0\n"
    good = T.make_tgz([("speedtest", blob, "file")])
    X.pin(blob)
    notes, fetched, asked, answer = [], [], [], [False]

    def fetch(url, dest, opener=None, clock=None):
        fetched.append(url)
        Path(dest).write_bytes(good)

    def confirm(desc):
        asked.append(desc)
        return answer[0]

    with X.patched(C, notify=notes.append, confirm=confirm, fetch_archive=fetch, CLI_SHA256=hashlib.sha256(good).hexdigest()):
        E.act(["--accept", "default"])
        eq(len(asked), 1, "the confirm dialog is shown")
        for url in (TERMS, EULA, GDPR):
            ok(url in asked[0], f"{url} in the dialog")
        ok("result link on speedtest.net" in asked[0] and "%0A" in asked[0], asked[0])
        ok(not (C.state_dir() / "consent.json").exists(), "cancel writes no consent")
        ok(not fetched and "not accepted" in notes[-1], notes[-1])
        answer[0] = True
        E.act(["--accept", "default"])
        accepted = json.loads((C.state_dir() / "consent.json").read_text())
        ok(accepted["accepted"].endswith("Z"), "timestamp")
        eq(accepted["version"], 1)
        eq(X.mode(C.state_dir() / "consent.json"), 0o600)
        eq(X.mode(C.state_dir()), 0o700)
        eq(fetched, [C.CLI_URL])
        ok(C.cli_path().exists(), "installed")
        ok(any("installed" in n for n in notes), notes)

        def broken(desc): raise C.Err("pinentry-gnome3 is not available")

        C.confirm = broken
        (C.state_dir() / "consent.json").unlink()
        E.act(["--accept", "default"])
        ok("not available" in notes[-1] and not (C.state_dir() / "consent.json").exists(), notes[-1])
    C.write_consent()
    C.clear_cli()
    rows = E.build("")
    eq(titles(rows), ["Install the Speedtest CLI"])
    ok("sha256" in rows[0]["subtitle"], rows[0]["subtitle"])
    eq(rows[0]["hint"], "first run")
    ok("--install default" in rows[0]["action"]["run"], rows[0]["action"])
    X.put_cli("exit 0\n")
    C.cli_path().write_bytes(b"#!/bin/sh\nexit 1\n")
    ok("hash does not match" in E.build("")[0]["subtitle"], "a tampered binary is explained")
    X.put_cli("exit 0\n")
    os.chmod(C.cli_path(), 0o644)
    rows = E.build("")
    eq(titles(rows), ["Install the Speedtest CLI"])
    ok("not executable" in rows[0]["subtitle"], rows[0]["subtitle"])
    os.chmod(C.cli_path(), 0o755)
    with X.patched(C, notify=notes.append, fetch_archive=fetch, CLI_SHA256=hashlib.sha256(good).hexdigest()):
        C.cli_path().write_bytes(b"#!/bin/sh\nexit 1\n")
        E.act(["--install", "default"])
    ok("installed" in notes[-1], notes[-1])
    X.put_cli("exit 0\n")


# ═══ views
def t_commands(E):
    eq(titles(E.build("run")), ["Run Speedtest"])
    cmds = E.build("l")
    eq([r["hint"] for r in cmds], ["list"])
    eq(cmds[0]["action"], {"fill": "speedtest list "})
    eq([r["hint"] for r in E.build("m")], ["meter"])
    eq([r["hint"] for r in E.build("r")], ["run"])
    for query in ("zzz", "list x", "meter list", "runx"):
        rows = E.build(query)
        eq(len(rows), 1, query)
        ok("No speedtest command" in rows[0]["title"], rows[0]["title"])
        eq(rows[0]["action"], {"fill": "speedtest "})
    eq(E.build("  LIST ")[0]["title"], "Run Speedtest")
    rows = E.build("")
    eq(titles(rows), ["Run Speedtest"])
    eq(rows[0]["hint"], "never run")
    ok("--run default" in rows[0]["action"]["run"], rows[0]["action"])
    eq(acts(rows[0]), ["Show Detailed List", "Clear CLI Cache"])
    cmd, reopen = run_of(rows[0])
    ok(E.check(cmd[1], cmd[2:]), "the run string passes check()")
    eq(reopen[1:], ["show", "speedtest "])


def t_running(E, root):
    s = states()
    for key, hint in (("start", "Starting…"), ("ping", "Measuring latency…"), ("down", "Downloading 62%"), ("up", "Uploading 80%")):
        rows = view_rows(E, "", s[key], running=True)
        eq(rows[0]["title"], "Speedtest", key)
        eq(rows[0]["hint"], hint)
        ok("Run Again" not in acts(rows[0]) and "Clear CLI Cache" not in acts(rows[0]), f"{key}: no Run Again while running")
        eq(titles(rows), METER_TITLES, key)
        eq(len({r["image"] for r in rows}), 1, f"{key}: every meter row shows the same image")
        ok(all("preview" not in r for r in rows), "image rows carry no text")
        ok(png_ok(rows[0]["image"]), "image is a PNG")
    shutil.rmtree(C.img_dir(), ignore_errors=True)
    with X.path_of(X.ROOT / "nobin"):
        rows = view_rows(E, "", s["start"], running=True)
        for row in rows:
            ok(ISSUE in row["preview"] and "rsvg-convert" in row["preview"], f"{row['title']}: {row.get('preview', '')[:60]}")
            ok("image" not in row, "no image")
        ok("Status: Starting…" in rows[0]["preview"], "text dashboard")
    rows = view_rows(E, "list", s["down"], running=True)
    by = by_title(rows)
    eq(by["Download"]["subtitle"], "62%")
    eq(by["Upload"]["subtitle"], "")
    eq(by["Voice Call"]["hint"], "?")
    eq(by["Result Link"]["hint"], "?")
    eq(by["Ping"]["hint"], "11.2 ms")
    eq(by["Download"]["hint"], "72.00 Mbps")
    eq(by["Upload"]["hint"], "?")
    ok("Run Again" not in acts(rows[0]), "no Run Again in list view while running")
    ok(png_ok(by["Download"]["icon"]), "ring while downloading")
    ok("icon" not in by["Upload"] and "icon" not in by["Ping"], "no ring for idle phases")
    eq({r["title"]: r for r in view_rows(E, "list", s["up"], running=True)}["Upload"]["subtitle"], "80%")
    by = by_title(view_rows(E, "list", s["start"], running=True))
    eq(by["ISP"]["hint"], "Fastweb")
    eq(by["Download"]["hint"], "?")
    eq(by_title(view_rows(E, "meter", s["start"], running=True))["Voice Call"]["hint"], "?")
    rows = view_rows(E, "run", s["down"], running=True)
    eq(len(rows), 1)
    eq(rows[0]["hint"], "Downloading 62%")
    eq(rows[0]["action"], {"fill": "speedtest "})


def t_done(E, root):
    s = states()
    rows = view_rows(E, "", s["done"])
    eq(titles(rows), ["Run Speedtest"] + METER_TITLES, "a finished run keeps the Run row on top")
    ok(re.fullmatch("last test just now", rows[0]["hint"]), rows[0]["hint"])
    ok("--run default" in rows[0]["action"]["run"], "Enter on the Run row starts a test")
    hero = rows[1]
    eq(hero["hint"], "Finished")
    eq(acts(hero), GOOD_ACTIONS)
    by = by_title(rows)
    eq(by["Voice Call"]["hint"], "SD HD")
    eq(by["Video Call"]["hint"], "480 720 1080 4K")
    eq(by["Streaming"]["hint"], "480 720 1080 4K")
    eq(by["ISP"]["hint"], "Fastweb")
    eq(by["Server"]["hint"], "Example ISP")
    eq(by["Ping"]["hint"], "11.0 ms")
    eq(by["Download"]["hint"], "100.00 Mbps")
    eq(by["Upload"]["hint"], "50.00 Mbps")
    eq(by["Result"]["hint"], URL)
    eq(by["Result"]["action"], {"open": URL})
    eq(set(hero["action"]), {"run"})
    cmd, reopen = run_of(hero)
    eq(cmd[1:], ["--view", "list"])
    eq(reopen[1:], ["show", "speedtest list "])
    again = next(a for a in hero["actions"] if a["title"] == "Run Again")
    cmd, reopen = X.split_run(again["run"])
    eq(cmd[1:], ["--restart", "default"])
    eq(reopen[1:], ["show", "speedtest "])
    copy = {a["title"]: a for a in hero["actions"]}
    eq(copy["Copy Summary"]["copy"], C.summary(s["done"]["result"]))
    eq(copy["Open Results in Browser"]["open"], URL)
    eq(json.loads(copy["Copy Section"]["copy"])["server"]["name"], "Example ISP")
    sections = {t: json.loads({a["title"]: a for a in by[t]["actions"]}["Copy Section"]["copy"]) for t in by if t != "Run Speedtest"}
    eq(sections["Server"], s["done"]["result"]["server"])
    eq(sections["ISP"], s["done"]["result"]["interface"])
    for title in ("Voice Call", "Video Call", "Streaming"):
        eq(sections[title], s["done"]["result"], f"{title} copies the whole result")
    for action in hero["actions"]:
        ok(action["title"] and len({"run", "open", "copy", "fill"} & set(action)) == 1, str(action))
        if "run" in action:
            cmd, reopen = X.split_run(action["run"])
            ok(E.check(cmd[1], cmd[2:]) and reopen[1] == "show", str(action))
    no_url = fold(*X.normal_events()[:-1], X.final(url=""))
    rows = view_rows(E, "", no_url)
    ok("Open Results in Browser" not in acts(rows[1]), "no URL, no Open Results")
    eq(by_title(rows)["Result"]["hint"], "?")
    eq(set(by_title(rows)["Result"]["action"]), {"run"}, "Result row without URL toggles the view")
    big = {"bandwidth": 1000}
    quiet = fold(X.TESTSTART, X.final(download=big, upload=big))
    eq(by_title(view_rows(E, "meter", quiet))["Voice Call"]["hint"], "Not enough bandwidth")
    eq(by_title(view_rows(E, "meter", {**s["start"], "loading": False}))["Voice Call"]["hint"], "?", "no speeds at all")
    rows = view_rows(E, "list", s["done"])
    eq(titles(rows), ["Run Speedtest"] + LIST_TITLES)
    ok("Show Meter" in acts(rows[1]) and "Show Detailed List" not in acts(rows[1]), "list view offers the meter")
    by = by_title(rows)
    eq(by["ISP"]["hint"], "Fastweb")
    eq(by["Streaming"]["hint"], "480 720 1080 4K")
    eq(by["Result Link"]["hint"], URL)
    eq(by["Result Link"]["action"], {"open": URL})
    ok(by["ISP"]["preview"].startswith("ISP: Fastweb"), by["ISP"]["preview"][:40])
    ok("Server" not in by["ISP"]["preview"] and "Country: Italy" in by["Server"]["preview"], "per-section text")
    for key in ("Download", "Upload", "Latency"):
        ok(key in by["Voice Call"]["preview"], f"{key} in the call quality text")
    ok(all(r["subtitle"] == "" for r in rows[1:]), "no subtitles when finished")
    link = by["Result Link"]
    ok("image" not in link and "Internet Server Provider" in link["preview"], "Result Link is the full flat table as text")
    ok(f"URL: {URL}" in link["preview"] and "Packet loss" not in link["preview"], "table only, no card")
    for key in ("Ping", "Download", "Upload"):
        ok(png_ok(by[key]["image"]) and "preview" not in by[key], f"{key} has an image")
    for key in ("ISP", "Server", "Voice Call", "Video Call", "Streaming"):
        ok("preview" in by[key] and "image" not in by[key], f"{key} has text")


def t_errors(E, root):
    s = states()
    msg = "The Internet connection appears to be offline."
    for query in ("", "list", "meter"):
        rows = view_rows(E, query, s["err"])
        eq(titles(rows), [msg, "Run Speedtest"], query)
        eq(rows[0]["action"], {"copy": msg})
        eq(acts(rows[0]), ["Run Again", "Clear CLI Cache"])
        ok("--restart" in rows[0]["actions"][0]["run"], "Run Again restarts")
        ok(rows[0]["glyph"], "glyph")
    eq(titles(view_rows(E, "run", s["err"])), ["Run Speedtest"])
    rows = view_rows(E, "", C.fail_state(s["start"], NASTY))
    ok(not set("<>&") & set(rows[0]["title"]), rows[0]["title"])
    eq(rows[0]["action"], {"copy": NASTY}, "the copy action keeps the raw text")
    rows = view_rows(E, "", s["down"], running=False)
    ok("interrupted" in rows[0]["title"], rows[0]["title"])
    eq(acts(rows[0]), ["Run Again", "Clear CLI Cache"])
    eq(titles(view_rows(E, "run", s["down"])), ["Run Speedtest"])


def t_memory(E, root):
    s = states()
    C.store_last(s["done"])
    rows = E.build("")
    eq(titles(rows)[:2], ["Run Speedtest", "Speedtest"])
    ok(re.fullmatch("last test just now", rows[0]["hint"]), rows[0]["hint"])
    eq(rows[1]["hint"], "Finished")
    ok("Run Again" in acts(rows[1]), "Run Again is offered under a stored result")
    eq(titles(E.build("list"))[:3], ["Run Speedtest", "ISP", "Server"])
    eq(E.build("run")[0]["title"], "Run Speedtest")
    eq(X.mode(C.state_dir() / "last.json"), 0o600)
    last, err = C.load_last()
    eq(err, None)
    eq(last["result"], s["done"]["result"])
    eq(last["samples"], s["done"]["samples"])
    eq(C.set_view("list"), None)
    eq((C.state_dir() / "view").read_text().strip(), "list")
    eq(X.mode(C.state_dir() / "view"), 0o600)
    eq(E.build("")[1]["title"], "ISP", "remembered list view")
    eq(E.build("meter")[1]["title"], "Speedtest", "explicit keyword wins")
    eq(E.build("list")[1]["title"], "ISP")
    refuses(C.set_view, "grid", what="view")
    (C.state_dir() / "view").write_text("grid")
    rows = E.build("")
    ok("view" in rows[0]["title"] and "grid" in rows[0]["title"], rows[0]["title"])
    eq(titles(rows)[1:3], ["Run Speedtest", "Speedtest"], "an invalid view falls back to the meter")
    refuses(C.set_view, "meter", what="view")
    eq((C.state_dir() / "view").read_text(), "grid", "a corrupt view file is never overwritten")
    (C.state_dir() / "view").write_text("meter")
    (C.state_dir() / "last.json").write_text('{"result": 5}')
    rows = E.build("")
    ok("last.json" in rows[0]["title"], rows[0]["title"])
    eq(rows[1]["title"], "Run Speedtest")
    refuses(C.store_last, s["done"], what="last.json")
    eq((C.state_dir() / "last.json").read_text(), '{"result": 5}', "a corrupt last.json is never overwritten")
    (C.state_dir() / "last.json").write_text("[1,")
    ok("last.json" in E.build("")[0]["title"], "truncated JSON")
    (C.state_dir() / "last.json").unlink()
    C.save_run(s["done"])
    (C.run_dir() / "run.json").write_text("{broken")
    rows = E.build("")
    eq(len(rows), 1)
    ok("run.json" in rows[0]["title"], rows[0]["title"])
    notes = []
    with X.patched(C, notify=notes.append):
        E.act(["--run", "default"])
    ok("run.json" in notes[-1], notes[-1])
    eq((C.run_dir() / "run.json").read_text(), "{broken", "a corrupt run.json is never overwritten")
    ok(not C.lock_held(), "no runner was started")
    X.clear_run()
    nasty = fold(X.TESTSTART)
    nasty["result"]["server"]["name"] = nasty["result"]["isp"] = NASTY
    rows = view_rows(E, "list", nasty, running=True)
    for row in rows:
        for key in ("title", "subtitle", "hint", "preview"):
            ok(not set("<>&") & set(row.get(key, "")), f"{row['title']}.{key}")
    ok(NASTY.replace("<", " ").replace(">", " ").replace("&", " ") in by_title(rows)["Server"]["hint"], "marked text kept")
    copied = {a["title"]: a for a in by_title(rows)["Server"]["actions"]}["Copy Section"]["copy"]
    eq(json.loads(copied)["name"], NASTY, "copied data is raw")
    for query in ("list", "meter", "", "run"):
        for row in E.build(query):
            ok(row["title"] and len(row["action"]) == 1 and set(row["action"]) <= {"run", "fill", "open", "copy"}, str(row))
    (C.state_dir() / "last.json").unlink(missing_ok=True)


def t_show(E):
    out = io.StringIO()

    def boom(q): raise ZeroDivisionError("kaboom")

    with X.patched(E, build=boom), contextlib.redirect_stdout(out):
        E.show("")
    lines = out.getvalue().splitlines()
    eq(len(lines), 1, "one error row")
    ok(json.loads(lines[0])["title"].startswith("speedtest: ZeroDivisionError"), lines[0])


# ═══ verbs
def t_verbs(E, root):
    for verb, arg in (("--accept", "default"), ("--install", "meter"), ("--run", "list"), ("--restart", "default"),
                      ("--copy-image", "default"), ("--save-image", "list"), ("--clear-cache", "meter"), ("--view", "list"),
                      ("--view", "meter")):
        ok(E.check(verb, [arg]), f"{verb} {arg}")
    bad = [("--view", ["default"]), ("--run", ["default; reboot"]), ("--run", ["$(reboot)"]), ("--run", ["`reboot`"]),
           ("--run", [""]), ("--run", ["DEFAULT"]), ("--run", ["meter\n"]), ("--run", [" meter"]), ("--run", ["12"]),
           ("--run", []), ("--run", ["default", "x"]), ("--rm", ["default"]), ("--runner", ["3"]),
           ("--selftest", ["default"]), ("--clear-cache", ["../x"]), ("run", ["default"])]
    for verb, args in bad:
        ok(not E.check(verb, args), f"{verb} {args} was accepted")
    notes = []
    with X.patched(C, notify=notes.append):
        E.act(["--run", "default; reboot"])
        eq(notes[-1], "speedtest: bad action")
        E.act(["--bogus", "default"])
        eq(notes[-1], "speedtest: bad action")
        saved = E.VERBS["--view"]
        E.VERBS["--view"] = lambda arg: 1 / 0
        try:
            E.act(["--view", "list"])
        finally:
            E.VERBS["--view"] = saved
        ok(notes[-1].startswith("speedtest: ZeroDivisionError"), notes[-1])
    out = io.StringIO()
    shutil.rmtree(C.state_dir(), ignore_errors=True)
    with contextlib.redirect_stdout(out):
        E.main(["--accept"])
    ok(not (C.state_dir() / "consent.json").exists(), "a typed verb does nothing")
    eq(json.loads(out.getvalue().splitlines()[0])["title"], "Accept Ookla Terms, EULA and GDPR")
    for typed in ("--run", "--restart", "--install", "--clear-cache", "--runner"):
        with contextlib.redirect_stdout(io.StringIO()):
            E.main([typed])
    ok(not (C.run_dir() / "run.json").exists(), "typed verbs started nothing")
    py = [sys.executable, "-I", "-B", E.SELF]
    refused = subprocess.run(py + ["--selftest"], capture_output=True, text=True)
    ok(refused.returncode != 0 and "needs a terminal" in refused.stderr, refused.stderr)
    C.save_run(fold(X.TESTSTART))
    manual = subprocess.run(py + ["--runner", "99"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    ok(manual.returncode != 0, "a hand-started runner is refused")
    state = C.load_run()[0]
    ok(state["loading"] is True and state["error"] is None, "the staged run was not touched")
    ok(not C.lock_held(), "no lock taken")
    X.clear_run()
    bad_fd = subprocess.run(py + ["--runner", "x1"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    ok(bad_fd.returncode != 0 and "descriptor" in bad_fd.stderr, bad_fd.stderr)
    first = subprocess.run(py + [""], capture_output=True, text=True)
    eq(first.returncode, 0)
    ok(json.loads(first.stdout.splitlines()[0])["title"].startswith("Accept"), first.stdout[:80])
    C.write_consent()


def t_confirm():
    with X.patched(C, PINENTRY="/nonexistent-pinentry"):
        refuses(C.confirm, "x", what=("not available", "did not start"))
    ok4 = ["OK Pleased to meet you", "OK", "OK", "OK"]
    canned = {}
    with X.patched(C, pinentry=lambda d, c, p: canned["lines"]):
        for lines, want in ((ok4 + ["OK", "OK closing connection"], True),
                            (ok4 + ["ERR 83886179 Operation cancelled", "OK closing connection"], False),
                            (ok4 + ["ERR 83886194 Not confirmed", "OK closing connection"], False)):
            canned["lines"] = lines
            eq(C.confirm("x"), want, str(lines))
        for lines, what in ((ok4[:2] + ["ERR 1 bad", "OK", "OK", "OK"], "did not start"),
                            (ok4 + ["ERR 5 other failure", "OK closing connection"], "ERR 5"), (["OK"], "did not start")):
            canned["lines"] = lines
            refuses(C.confirm, "x", what=what)


def t_cache_verb(E, root):
    notes, asked, answer = [], [], [False]
    X.put_cli("exit 0\n")
    keep = C.state_dir() / "keepme"
    keep.write_text("x")

    def confirm(desc):
        asked.append(desc)
        return answer[0]

    with X.patched(C, notify=notes.append, confirm=confirm):
        E.act(["--clear-cache", "default"])
        ok(asked, "the dialog was shown")
        ok(C.cli_path().exists() and keep.exists(), "cancel keeps everything")
        answer[0] = True
        fd = X.lock_in_test()
        shown = len(asked)
        E.act(["--clear-cache", "default"])
        ok(C.cli_path().exists() and "running" in notes[-1], notes[-1])
        eq(len(asked), shown, "no dialog while a speedtest is running")
        os.close(fd)

        held = []

        def start_run_then_ok(desc):
            held.append(X.lock_in_test())
            return True

        C.confirm = start_run_then_ok
        E.act(["--clear-cache", "default"])
        ok(C.cli_path().exists(), "a run that started during the dialog keeps the CLI")
        ok("running" in notes[-1], notes[-1])
        os.close(held[0])
        C.confirm = confirm
        E.act(["--clear-cache", "default"])
        ok(not C.cli_dir().exists() and keep.exists() and C.data_dir().exists(), "only cli/ is removed")
        ok("cleared" in notes[-1], notes[-1])
    keep.unlink()
    X.put_cli("exit 0\n")


# ═══ images and clipboard
def render_count(): return len(X.read("RSVG_LOG").splitlines())


def t_images(E, root):
    s = states()
    shutil.rmtree(C.img_dir(), ignore_errors=True)
    X.reset_logs()
    rows = view_rows(E, "meter", s["down"], running=True)
    image = Path(rows[0]["image"])
    ok(png_ok(image) and "preview" not in rows[0], "hero image")
    eq(X.mode(image), 0o600)
    eq(X.mode(C.img_dir()), 0o700)
    eq(image.parent, C.img_dir())
    width, src = X.read("RSVG_LOG").splitlines()[0].split(" ", 1)
    eq(width, "600")
    ok(not Path(src).exists(), "the temporary SVG is removed")
    first = render_count()
    eq(view_rows(E, "meter", s["down"], running=True)[0]["image"], str(image))
    eq(render_count(), first, "an unchanged frame is not rendered again")
    old = time.time() - 5000
    os.utime(image, (old, old))
    view_rows(E, "meter", s["down"], running=True)
    ok(image.stat().st_mtime > old + 1000, "a cache hit refreshes the file age")
    changed = fold(X.TESTSTART, X.ping(1.0), X.speed("download", 0.7, 9e6))
    ok(view_rows(E, "meter", changed, running=True)[0]["image"] != str(image), "a changed frame has a new file")
    eq(render_count(), first + 1)
    T.svg_ok(Path(os.environ["FAKE_RSVG_LAST"]).read_text())
    rows = view_rows(E, "list", s["down"], running=True)
    by = by_title(rows)
    for key in ("Ping", "Download", "Upload"):
        ok(png_ok(by[key]["image"]) and "preview" not in by[key], key)
    for key in ("ISP", "Server", "Voice Call", "Video Call", "Streaming", "Result Link"):
        ok("preview" in by[key] and "image" not in by[key], key)
    widths = [line.split(" ", 1)[0] for line in X.read("RSVG_LOG").splitlines()]
    ok("64" in widths and "600" in widths, str(widths))
    ok(png_ok(by_title(view_rows(E, "list", fold(X.TESTSTART, X.ping(0.5)), running=True))["Ping"]["icon"]), "ping ring")
    with X.patched(H, KEEP_FRAMES=3):
        for i in range(8):
            view_rows(E, "meter", fold(X.TESTSTART, X.speed("download", 0.1 + i / 20, 1e6 + i)), running=True)
    eq(len(list(C.img_dir().glob("*.png"))), 3, "old frames are pruned")
    ok(not list(C.img_dir().glob(".*")) and not list(C.img_dir().glob("*.svg")), "no temporary files")
    fresh = lambda p: fold(X.TESTSTART, X.speed("download", p, 1e6))
    os.environ["FAKE_RSVG_FAIL"] = "all"
    rows = view_rows(E, "meter", fresh(0.77), running=True)
    for row in rows:
        ok("image" not in row and ISSUE in row["preview"], row["title"])
        ok("rsvg-convert failed" in row["preview"] and "boom" in row["preview"], row["preview"][:90])
    eq(rows[0]["preview"].count("Status:"), 1, "text dashboard follows the notice")
    by = by_title(view_rows(E, "list", fresh(0.77), running=True))
    ok(ISSUE in by["Download"]["preview"] and "icon" not in by["Download"], "list rows fall back too")
    ok(ISSUE in by["Ping"]["preview"] and "Jitter" in by["Ping"]["preview"], "ping text")
    os.environ["FAKE_RSVG_FAIL"] = "64"
    by = by_title(view_rows(E, "list", fresh(0.78), running=True))
    ok(png_ok(by["Download"]["image"]) and "icon" not in by["Download"], "only the ring failed")
    ok("icon unavailable" in by["Download"]["subtitle"] and "boom" in by["Download"]["subtitle"], by["Download"]["subtitle"])
    ok("78%" in by["Download"]["subtitle"], "progress is still shown")
    os.environ.pop("FAKE_RSVG_FAIL")
    os.environ["FAKE_RSVG_BAD"] = "1"
    rows = view_rows(E, "meter", fresh(0.79), running=True)
    ok("did not produce a PNG" in rows[0]["preview"] and "image" not in rows[0], rows[0].get("preview", "")[:80])
    os.environ.pop("FAKE_RSVG_BAD")
    os.environ["FAKE_RSVG_SLEEP"] = "5"
    with X.patched(H, RENDER_TIMEOUT=0.3):
        rows = view_rows(E, "meter", fresh(0.8), running=True)
    ok("timed out" in rows[0]["preview"], rows[0].get("preview", "")[:80])
    os.environ.pop("FAKE_RSVG_SLEEP")
    ok(not list(C.img_dir().glob(".*")), "failed renders leave nothing behind")
    shutil.rmtree(C.img_dir(), ignore_errors=True)
    C.img_dir().write_text("not a directory")
    rows = view_rows(E, "meter", fresh(0.81), running=True)
    ok(ISSUE in rows[0]["preview"], "an unwritable image dir falls back to text")
    C.img_dir().unlink()
    with X.path_of(X.ROOT / "nobin"):
        rows = view_rows(E, "meter", s["done"])
        ok("rsvg-convert is not installed" in rows[1]["preview"] and "image" not in rows[1], rows[1].get("preview", "")[:80])
        ok("Finished" in rows[1]["preview"] and "Result" in rows[1]["preview"], "text carries the status and the table")
        refuses(H.render_png, "<svg/>", 10, what="not installed")
    ghost = C.img_dir() / "ghost.png"
    C.private_dir(C.img_dir())
    keep = []
    for i in range(5):
        p = C.img_dir() / f"f{i}.png"
        p.write_bytes(b"x")
        os.utime(p, (1000 + i, 1000 + i))
        keep.append(p)

    class Dir:
        def glob(self, pattern): return keep + [ghost]

    with X.patched(H, KEEP_FRAMES=2), X.patched(C, img_dir=lambda: Dir()):
        H.prune()
    eq([p.exists() for p in keep], [False, False, False, True, True], "prune keeps the newest and survives a vanished file")
    eq(H.frame_time(ghost), None)
    shutil.rmtree(C.img_dir(), ignore_errors=True)


def t_clipboard(E, root):
    s = states()
    notes = []
    with X.patched(C, notify=notes.append, stamp=lambda: "20261105-1200"):
        C.save_run(s["done"])
        X.reset_logs()
        E.act(["--copy-image", "default"])
        eq(X.read("WL_ARGS").strip(), "-t image/png")
        ok(png_ok(os.environ["FAKE_WL_DATA"]), "wl-copy gets a PNG")
        ok("copied" in notes[-1], notes[-1])
        width, _ = X.read("RSVG_LOG").splitlines()[-1].split(" ", 1)
        eq(width, "664")
        ok('width="332"' in Path(os.environ["FAKE_RSVG_LAST"]).read_text(), "export canvas")
        os.environ["FAKE_WL_FAIL"] = "1"
        E.act(["--copy-image", "default"])
        ok("wl-copy failed" in notes[-1] and "wl-boom" in notes[-1], notes[-1])
        os.environ.pop("FAKE_WL_FAIL")
        os.environ["FAKE_WL_SLEEP"] = "5"
        with X.patched(E, WL_TIMEOUT=0.3):
            E.act(["--copy-image", "default"])
        ok("wl-copy timed out" in notes[-1], notes[-1])
        os.environ.pop("FAKE_WL_SLEEP")
        E.act(["--save-image", "default"])
        E.act(["--save-image", "default"])
        dl = Path(os.environ["XDG_DOWNLOAD_DIR"])
        eq(sorted(p.name for p in dl.iterdir()), ["speedtest-20261105-1200-2.png", "speedtest-20261105-1200.png"])
        ok(all(png_ok(p) for p in dl.iterdir()), "saved files are PNGs")
        ok("Saved" in notes[-1], notes[-1])
        eq(X.mode(dl / "speedtest-20261105-1200.png"), 0o600)
        (dl / "speedtest-20261105-1200.png").write_bytes(b"precious")
        E.act(["--save-image", "default"])
        eq((dl / "speedtest-20261105-1200.png").read_bytes(), b"precious", "never overwrites")
        ok((dl / "speedtest-20261105-1200-3.png").exists(), "next free name")
        for p in dl.iterdir():
            p.unlink()
        secret = X.ROOT / "secret"
        secret.write_text("keep")
        os.symlink(secret, dl / "speedtest-20261105-1200.png")
        E.act(["--save-image", "default"])
        eq(secret.read_text(), "keep", "a symlink at the target is not written through")
        ok(png_ok(dl / "speedtest-20261105-1200-2.png"), "next name used")
        for p in dl.iterdir():
            p.unlink()
        real_fdopen = os.fdopen

        class Full:
            def __init__(self, fd): os.close(fd)
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def write(self, data): raise OSError(28, "No space left on device")

        os.fdopen = lambda fd, mode="r": Full(fd)
        try:
            E.act(["--save-image", "default"])
        finally:
            os.fdopen = real_fdopen
        ok("No space" in notes[-1], notes[-1])
        eq(list(dl.iterdir()), [], "a failed write leaves no partial file")
        for n in range(1, 100):
            (dl / f"speedtest-20261105-1200{'' if n == 1 else f'-{n}'}.png").write_text("x")
        E.act(["--save-image", "default"])
        ok("too many" in notes[-1].lower(), notes[-1])
        eq(len(list(dl.iterdir())), 99)
        for p in dl.iterdir():
            p.unlink()
        shutil.rmtree(C.img_dir(), ignore_errors=True)
        os.environ["FAKE_RSVG_FAIL"] = "all"
        E.act(["--copy-image", "default"])
        ok("rsvg-convert failed" in notes[-1], notes[-1])
        os.environ.pop("FAKE_RSVG_FAIL")
        X.clear_run()
        E.act(["--copy-image", "default"])
        ok("no speedtest result" in notes[-1].lower(), notes[-1])
        C.store_last(s["done"])
        E.act(["--copy-image", "default"])
        ok("copied" in notes[-1], "a stored result can be exported")
        (C.state_dir() / "last.json").unlink()
        C.save_run(s["done"])
        shutil.rmtree(C.img_dir(), ignore_errors=True)
        with X.path_of(X.ROOT / "nobin"):
            E.act(["--copy-image", "default"])
            ok("rsvg-convert is not installed" in notes[-1], notes[-1])
        shutil.rmtree(C.img_dir(), ignore_errors=True)
        with X.path_of(X.ROOT / "rsvgonly"):
            E.act(["--copy-image", "default"])
            ok("wl-copy" in notes[-1], notes[-1])
        X.clear_run()
    real_path = os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep) if p != str(X.BIN))
    real_rsvg = shutil.which("rsvg-convert", path=real_path)
    if not real_rsvg:
        X.SKIPPED.append("rsvg-convert render")
        return
    t = H.palette(root / "missing.css")
    d = X.view_dict(phase="done", result=X.full_result())
    with X.path_of(Path(real_rsvg).parent):
        for markup in (H.dashboard_svg(t, d), H.ping_svg(t, d["result"]), H.speed_svg(t, "Download", d), H.speed_svg(t, "Upload", d),
                       H.export_svg(t, d), H.ring_svg(t, 0.5, t["ping"]), H.dashboard_svg(t, {**d, "phase": "error", "error": NASTY})):
            ok(png_ok(H.render_png(markup, 600)), "real rsvg-convert renders")


def run(E, root):
    X.put_cli("exit 0\n")
    t_gate(E, root)
    t_accept(E, root)
    t_commands(E)
    C.write_consent()
    X.put_cli("exit 0\n")
    for p in C.state_dir().glob("*"):
        if p.name != "consent.json":
            p.unlink()
    t_running(E, root)
    t_done(E, root)
    t_errors(E, root)
    t_memory(E, root)
    t_show(E)
    t_verbs(E, root)
    t_confirm()
    t_cache_verb(E, root)
    t_images(E, root)
    t_clipboard(E, root)


def hygiene(E, root):
    for p in (C.state_dir(), C.run_dir(), C.data_dir(), C.cli_dir()):
        if p.exists():
            eq(X.mode(p), 0o700, str(p))
    for p in list(C.state_dir().glob("*")) + list(C.run_dir().glob("*")):
        if p.is_file():
            eq(X.mode(p), 0o600, str(p))
    ok(not list(X.HERE.rglob("__pycache__")) and not list(X.HERE.parent.glob("__pycache__")), "no __pycache__")
    lines = Path(E.SELF).read_text().splitlines()
    eq(lines[0], "#!/usr/bin/env python3")
    ok("# @zunder.name Speedtest" in lines[:6] and "# @zunder.prefix speedtest" in lines[:6], "header")
    helps = [l for l in lines[:8] if l.startswith("# @zunder.help ")]
    eq(len(helps), 3)
    ok(all(" — " in l for l in helps), "help separator")
    eq([h.split(" — ")[0][len("# @zunder.help "):] for h in helps], ["speedtest", "speedtest list", "speedtest run"])
    ok(os.access(E.SELF, os.X_OK), "entry is executable")
    for p in [Path(E.SELF)] + sorted(X.HERE.glob("*.py")):
        ok(len(p.read_text().splitlines()) < 800, f"{p.name} is under 800 lines")
