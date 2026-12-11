# Speedtest selftest: offline, tty only, no rsvg-convert needed. Run it with: speedtest --selftest
import contextlib, hashlib, io, json, os, shutil, sys, tarfile, tempfile, time, urllib.request
from pathlib import Path
import core as C
import charts as H
import selftest_fx as X
from selftest_fx import NASTY, URL, eq, fold, ok, refuses, svg_ok


# ═══ formatting, thresholds, metadata
def t_format():
    s = C.speed_str
    for bad in (None, 0, float("nan"), float("inf"), -1, True, "5"):
        eq(s(bad), "?", f"speed_str({bad!r})")
    eq(s(1), "8 bps", "1 B/s")
    eq(s(249.875), "1999 bps", "just under 2000 bits")
    eq(s(250), "2.0 Kbps", "exactly 2000 bits")
    eq(s(12500000), "100.00 Mbps", "100 Mbps")
    eq(s(250e6), "2.000 Gbps", "2 Gbps")
    eq(s(125e6), "1000.00 Mbps", "1000 Mbps stays Mbps")
    eq(s(250e9), "2.000 Tbps", "2 Tbps")
    eq(s(1e15), "8000.000 Tbps", "unit cap")
    eq(s(1e300), "8000.000 Tbps", "huge value is clamped")
    eq(C.to_fixed(2.5, 0), "3", "half up")
    eq(C.to_fixed(0.125, 2), "0.13", "exact binary tie rounds up")
    eq(C.to_fixed(1.005, 2), "1.00", "inexact binary stays down")
    eq(C.to_fixed(0, 3), "0.000", "zero places")
    eq(C.ping_str(None), "?")
    eq(C.ping_str(0), "?")
    eq(C.ping_str(12.34), "12.3 ms")
    eq(C.ping_str(0.05), "0.1 ms")
    eq(C.ping_str(float("nan")), "?")
    eq(C.percent_str(None), None)
    eq(C.percent_str(1), None, "100% is hidden")
    eq(C.percent_str(0.995), None, "99.5% rounds to 100")
    eq(C.percent_str(0.994), "99%")
    eq(C.percent_str(0), "0%")
    eq(C.percent_str(0.625), "63%", "half up")
    eq(C.percent_str(1.5), "150%", "only exactly 100 is hidden")
    eq(C.mbps(None), 0)
    eq(C.mbps(125000), 1.0)


def t_thresholds():
    q, voice, video, stream = C.qualities, C.ACTIVITIES["Voice Call"], C.ACTIVITIES["Video Call"], C.ACTIVITIES["Streaming"]
    eq(list(C.ACTIVITIES), ["Voice Call", "Video Call", "Streaming"])
    eq(q(6250, 6250, voice), [], "0.05 Mbps is not above 0.05")
    eq(q(6251, 6251, voice), ["SD"])
    eq(q(12500, 12500, voice), ["SD"], "0.1 Mbps is not above 0.1")
    eq(q(12501, 12501, voice), ["SD", "HD"])
    eq(q(6251, 6250, voice), [], "upload equal to the limit")
    eq(q(6250, 6251, voice), [], "download equal to the limit")
    eq(q(0, 9e9, voice), [], "no download")
    eq(q(9e9, None, voice), [], "no upload")
    eq(q(125000, 125000, video), [])
    eq(q(125001, 125001, video), ["480"])
    eq(q(2500000, 2500000, video), ["480", "720", "1080"])
    eq(q(2500001, 2500001, video), ["480", "720", "1080", "4K"])
    eq(q(187500, 187500, stream), [])
    eq(q(187501, 187501, stream), ["480"])
    eq(q(3125000, 3125000, stream), ["480", "720", "1080"])
    eq(q(3125001, 3125001, stream), ["480", "720", "1080", "4K"])
    eq(C.ago(5, 50), "just now")
    eq(C.ago(0, 59), "just now")
    eq(C.ago(0, 60), "1 min ago")
    eq(C.ago(0, 3600), "1 h ago")
    eq(C.ago(0, 86400 * 2), "2 d ago")
    eq(C.ago(100, 0), "just now")


PRETTY = ("isp=ISP;packetLoss=Packet Loss;bandwidth=Bandwidth;bytes=Bytes;elapsed=Elapsed;high=High Latency;iqm=IQM;"
          "jitter=Jitter;low=Low Latency;latency=Latency;internalIp=Internal IP;name=Name;macAddr=Mac Address;"
          "isVpn=Is VPN;externalIp=External IP;id=ID;host=Host;port=Port;location=Location;country=Country;ip=IP;"
          "url=URL;persisted=Persisted;download=Download;interface=Internet Server Provider;ping=Ping;result=Result;"
          "progress=Progress;error=Error;server=Server;upload=Upload")


def t_metadata():
    eq(C.PRETTY, dict(p.split("=") for p in PRETTY.split(";")), "pretty names")
    data = {"isp": "X", "ok": True, "no": False, "latency": {"iqm": 1, "low": 2.5, "high": 3.0}, "id": 3, "none": None}
    eq(C.flat_metadata(data), [("ISP", "X"), ("ok", "Yes"), ("no", "No"), None, ("Latency", ""), ("IQM", "1"),
                               ("Low Latency", "2.5"), ("High Latency", "3"), ("ID", "3"), ("none", "")], "flat list")
    eq(C.flat_metadata({"latency": {"iqm": 1}}), [("Latency", ""), ("IQM", "1")], "no separator at index 0")
    result = X.full_result()
    flat = C.flat_metadata(C.reorder(result))
    eq(flat[0], ("Internet Server Provider", ""))
    eq(flat[1], ("ISP", "Fastweb"))
    eq(flat.count(None), 7, "separators")
    for pair in (("URL", URL), ("Is VPN", "No"), ("Persisted", "Yes"), ("Server", "")):
        ok(pair in flat, f"{pair} in flat")
    heads = [x[0] for x in flat if x and not x[1] and x[0] != "Latency"]
    eq(heads, ["Internet Server Provider", "Server", "Ping", "Download", "Upload", "Result"], "section order")
    text = C.text_table(flat)
    ok("ISP: Fastweb" in text.splitlines(), "leaf line")
    ok("\n\n" in text, "separator is a blank line")
    eq(text.splitlines()[0], "Internet Server Provider")
    eq(C.summary(result),
       f"ISP: Fastweb; Server: Example ISP; Ping: 11.0 ms; Download: 100.00 Mbps; Upload: 50.00 Mbps; Result: {URL}")
    eq(C.summary(C.default_result()), "ISP: ; Server: ; Ping: ?; Download: ?; Upload: ?; Result: ")
    eq(C.summary({**C.default_result(), "ping": {}, "download": {}, "upload": {}, "server": {}, "result": {}}),
       "ISP: ; Server: ; Ping: ?; Download: ?; Upload: ?; Result: ", "summary of empty sections")


def t_failures():
    d = C.describe_failure
    eq(d("x NoNetworkConnection Limit reached", 1), "The Internet connection appears to be offline.", "offline first")
    for text in ("Too many requests", "LIMIT REACHED", "too many REQUESTS"):
        eq(d(text, 1), C.RATE_TEXT, text)
    first = "\n\n[2026-09-02 21:11:53.387] [error] Configuration - client error (UnknownException)\nmore\n"
    eq(d(first, 1), "Speedtest failed: Configuration - client error (UnknownException)")
    eq(d("plain\r\nnext", 1), "Speedtest failed: plain")
    eq(d("", 3), "Something went wrong (speedtest exited with code 3). Please try again.")
    eq(d("  \n ", None), "Something went wrong (speedtest exited with code unknown). Please try again.")
    eq(d("", -9), "Something went wrong (speedtest exited with code unknown). Please try again.", "killed by a signal")
    ok(len(d("e" * 5000, 1)) < 300, "long line is cut")
    eq(C.mark("a<b>&c"), "a b  c")
    eq(C.failure_note("Speedtest failed: x"), "Speedtest failed: x")
    eq(C.failure_note("offline"), "Speedtest failed: offline")


# ═══ events and run state
def refused_event(line, why=""):
    message = refuses(C.parse_event, line, what=C.BAD)
    ok(why in message, f"{line[:50]!r}: reason {message!r} lacks {why!r}")


def t_events():
    ev = C.parse_event
    for line in ('{"type":"log","message":"x"}', '{"type":5}', "{}", '{"type":"future"}', '{"type":[1]}',
                 '{"type":"log","level":"warn","message":"x"}', '{"type":"log","level":"error","message":5}'):
        eq(ev(line), None, line)
    eq(ev('{"type":"log","level":"error","message":"Limit \\u0001 reached"}'), ("log", {"message": "Limit   reached"}))
    refused_event("nope", "not JSON")
    refused_event("[1]", "not a JSON object")
    refused_event('{"type":"ping"}', "ping")
    refused_event('{"type":"ping","ping":[]}', "ping")
    refused_event('{"type":"ping","ping":{"latency":-1}}', "ping.latency")
    refused_event('{"type":"ping","ping":{"latency":NaN}}', "ping.latency")
    refused_event('{"type":"ping","ping":{"latency":Infinity}}', "ping.latency")
    refused_event('{"type":"ping","ping":{"latency":"5"}}', "ping.latency")
    refused_event('{"type":"ping","ping":{"latency":true}}', "ping.latency")
    refused_event('{"type":"ping","ping":{"latency":1e999}}', "ping.latency")
    refused_event('{"type":"ping","ping":{"progress":-0.1}}', "ping.progress")
    refused_event('{"type":"download","download":{"bandwidth":-5}}', "download.bandwidth")
    refused_event('{"type":"download","download":{"bandwidth":1e16}}', "download.bandwidth")
    refused_event('{"type":"download","download":{"bandwidth":1,"latency":5}}', "download.latency")
    refused_event('{"type":"testStart","interface":{},"server":{"name":5}}', "server.name")
    refused_event('{"type":"testStart","isp":5,"interface":{},"server":{}}', "isp")
    refused_event('{"type":"testStart","interface":{"isVpn":"no"},"server":{}}', "interface.isVpn")
    refused_event('{"type":"testStart","interface":[],"server":{}}', "interface")
    for url in ("javascript:alert(1)", "http://www.speedtest.net/result/1", "https://speedtest.net.evil.com/x",
                "https://evilspeedtest.net/x", "https://www.speedtest.net/a b", "https://www.speedtest.net/" + "a" * 300):
        refused_event(json.dumps(X.final(url=url)), "result.url")
    eq(ev(json.dumps(X.final(url="https://speedtest.net/result/c/1")))[0], "result")
    eq(ev(json.dumps(X.final(url="")))[0], "result")
    kind, data = ev(json.dumps(X.TESTSTART))
    eq(kind, "testStart")
    eq(data["isp"], "Fastweb")
    eq(list(data["interface"]), ["isp", "internalIp", "name", "macAddr", "isVpn", "externalIp"], "CLI key order, isp first")
    eq(list(data["server"]), list(X.SERVER), "server key order")
    own = ev(json.dumps({"type": "testStart", "interface": {**X.IFACE, "isp": "Own"}, "server": X.SERVER, "isp": "Top"}))[1]
    eq(own["interface"]["isp"], "Own")
    eq(own["isp"], "Top")
    text = ev(json.dumps({**X.TESTSTART, "isp": "a\x00b\x1b[31m" + "z" * 500}))[1]["isp"]
    ok(len(text) <= C.MAX_TEXT, "text is capped")
    ok(all(c.isprintable() for c in text), "text is printable")


def t_order():
    live = fold(X.TESTSTART, X.ping(0.5), X.speed("download", 0.3, 5e6))["result"]
    eq(list(live["ping"]), ["jitter", "latency", "progress"], "live ping keeps only the sent keys")
    ok("high" not in live["ping"] and "packetLoss" not in live["ping"], "no synthetic zeros")
    eq([t for t, _ in C.flat_metadata(live["interface"])],
       ["ISP", "Internal IP", "Name", "Mac Address", "Is VPN", "External IP"], "interface order")
    eq([t for t, _ in C.flat_metadata(live["ping"])], ["Jitter", "Latency", "Progress"], "ping rows")
    done = X.full_result()
    eq([t for t, _ in C.flat_metadata(done["download"]["latency"])], ["IQM", "Low Latency", "High Latency", "Jitter"])
    event = {"type": "ping", "ping": {"latency": 3.0, "jitter": 1.0, "mystery": 5, "low": 2.0}}
    eq(list(C.parse_event(json.dumps(event))[1]["ping"]), ["latency", "jitter", "low"], "raw order, unknown key dropped")
    eq(list(X.fold(event)["result"]["ping"]), ["latency", "jitter", "low"])
    nulls = C.parse_event('{"type":"ping","ping":{"latency":null,"jitter":2}}')[1]["ping"]
    eq(nulls, {"jitter": 2}, "null means absent")


def t_state():
    s0 = fold()
    eq(C.phase_of(s0), "starting")
    ok(s0["loading"] and s0["error"] is None, "new state loads")
    snap = json.dumps(s0)
    steps = [(X.TESTSTART, "starting"), (X.ping(0.5), "ping"), (X.speed("download", 0.3, 5e6), "download"),
             (X.speed("upload", 0.5, 4e6), "upload"), (X.final(), "done")]
    state = s0
    for event, phase in steps:
        before = json.dumps(state)
        state = C.apply_event(state, *C.parse_event(json.dumps(event)))
        ok(json.dumps(state) != before, f"{event['type']} changed the state")
        eq(C.phase_of(state), phase, event["type"])
    eq(json.dumps(s0), snap, "apply_event does not mutate")
    ok(state["loading"] is False, "result ends loading")
    eq(state["progress"], {"ping": None, "download": None, "upload": None})
    eq(state["result"]["server"]["name"], "Example ISP")
    eq(state["result"]["result"]["url"], URL)
    eq(state["result"]["isp"], "Fastweb")
    eq(state["result"]["download"]["latency"]["iqm"], 30.5)
    eq(state["samples"], {"download": [5e6], "upload": [4e6]})
    eq(fold(X.TESTSTART, X.ping(0.0))["progress"]["ping"], None, "zero progress is ignored")
    eq(fold(X.ping(1.7))["progress"]["ping"], 1.0, "progress is clamped")
    flat = fold(X.speed("download", 0.5, 0))
    eq(flat["samples"]["download"], [], "zero bandwidth is no sample")
    ok("latency" not in flat["result"]["download"], "no latency block yet")
    eq(flat["result"]["download"]["progress"], 0.5)
    many = fold(*[X.speed("download", 0.5, 1e6 + i) for i in range(700)])
    eq(len(many["samples"]["download"]), 600, "sample cap")
    eq(many["samples"]["download"][0], 1e6, "first samples are kept")


def t_state_rules():
    stale = fold(X.TESTSTART, X.ping(0.97), X.speed("download", 0.4, 5e6))
    eq(stale["progress"]["ping"], 1.0, "ping is complete once download runs")
    later = C.apply_event(stale, *C.parse_event(json.dumps(X.speed("upload", 0.2, 3e6))))
    eq((later["progress"]["ping"], later["progress"]["download"], later["progress"]["upload"]), (1.0, 1.0, 0.2))
    eq(fold(X.speed("upload", 0.2, 3e6))["progress"], {"ping": None, "download": None, "upload": 0.2}, "absent stays absent")
    done = fold(*X.normal_events())
    after = C.apply_event(done, *C.parse_event(json.dumps(X.speed("download", 0.5, 1e6))))
    eq(after, done, "events after the result are ignored")
    only = fold(X.final())
    eq(only["result"]["server"]["name"], "Example ISP", "result fills a missing server")
    eq(only["result"]["isp"], "Fastweb", "result fills a missing isp")
    start = fold(X.TESTSTART, X.final(isp="Other", server={**X.SERVER, "name": "Other ISP"}))
    eq(start["result"]["server"]["name"], "Example ISP", "testStart server wins")
    eq(start["result"]["isp"], "Fastweb", "testStart isp wins")
    eq(fold(X.final())["result"]["packetLoss"], 0)
    eq(C.finish_state(fold(X.TESTSTART), 1, "Too many requests")["error"], C.RATE_TEXT)
    eq(C.finish_state(fold(X.TESTSTART), 0, "")["error"], "Speedtest ended without a result")
    eq(C.finish_state(done, 7, "boom"), done, "a finished run keeps its result")
    failed = C.fail_state(fold(X.TESTSTART), "x")
    eq(C.phase_of(failed), "error")
    ok(failed["loading"] is False, "failure ends loading")
    eq(C.status_label("starting", {}), "Starting…")
    eq(C.status_label("ping", {}), "Measuring latency…")
    eq(C.status_label("done", {}), "Finished")
    eq(C.status_label("error", {}), "Failed")
    eq(C.status_label("download", {"download": 0.62}), "Downloading 62%")
    eq(C.status_label("upload", {"upload": 0.8}), "Uploading 80%")
    eq(C.status_label("download", {"download": 1}), "Downloading")
    eq(C.status_label("upload", {"upload": 0.999}), "Uploading")
    good = fold(*X.normal_events())
    for key, value in (("v", 2), ("loading", "yes"), ("token", "x; reboot"), ("error", 5), ("limits", {"watchdog": -1, "tick": 1}),
                       ("progress", {"ping": 1.5, "download": None, "upload": None}),
                       ("progress", {"ping": -1, "download": None, "upload": None}), ("samples", {"download": ["a"], "upload": []}),
                       ("result", {**good["result"], "ping": 3})):
        refuses(C.clean_state, {**good, key: value}, what=C.BAD)
    eq(C.clean_state(good), good, "a good state round-trips")


# ═══ palette and chart geometry
CSS = ("@define-color bg alpha(#000000, 0.75);\n@define-color fg #efdfda;\n@define-color muted #D9C2B9;\n"
       "@define-color faint #a18c84;\n@define-color ghost alpha(#54433c, 0.5);\n@define-color accent #ffb596;\n")


def t_palette(root):
    css = root / "theme.css"
    css.write_text(CSS)
    t = H.palette(css)
    eq((t["text"], t["muted"], t["track"], t["faint"], t["card"]), ("#efdfda", "#D9C2B9", "#a18c84", "#a18c84", "#54433c"))
    for key, color in (("download", "#228CF6"), ("upload", "#7B4EF8"), ("ping", "#FFCC47"), ("good", "#4EF8A7"), ("bad", "#F84E4E")):
        eq(t[key], color, key)
    dark = H.palette(root / "missing.css")
    eq((dark["text"], dark["card"], dark["track"], dark["muted"]), ("#ffffff", "#242424", "#333333", "#8a8a8a"))
    css.write_text("garbage {{{\n@define-color fg red;\n@define-color muted #12\"><script>;\n@define-color faint #12345;\n")
    eq(H.palette(css), dark, "unparseable theme falls back")
    css.write_text("@define-color fg #112233;")
    eq(H.palette(css)["text"], "#112233")
    eq(H.palette(css)["muted"], dark["muted"], "missing names keep the default")
    css.write_bytes(b"\xff\xfe\x00 @define-color fg #112233;")
    eq(H.palette(css)["text"], "#112233", "undecodable bytes are replaced")
    os.environ["XDG_CONFIG_HOME"], old = str(root / "cfg"), os.environ["XDG_CONFIG_HOME"]
    (root / "cfg" / "zunder" / "themes").mkdir(parents=True)
    (root / "cfg" / "zunder" / "themes" / "noctalia.css").write_text(CSS)
    eq(H.palette()["text"], "#efdfda", "default theme path")
    os.environ["XDG_CONFIG_HOME"] = old


def t_geometry():
    for deg, want in ((0, (10.0, 0.0)), (90, (0.0, 10.0)), (180, (-10.0, 0.0))):
        got = H.polar(0, 0, 10, deg)
        ok(abs(got[0] - want[0]) < 1e-9 and abs(got[1] - want[1]) < 1e-9, f"polar {deg}: {got}")
    eq(H.arc_path(150, 150, 110, 150, 390), "M 54.74 205.00 A 110 110 0 1 1 245.26 205.00", "large arc")
    eq(H.arc_path(150, 150, 110, 0, 90), "M 260.00 150.00 A 110 110 0 0 1 150.00 260.00", "small arc")
    eq(H.arc_path(150, 150, 110, 0, 180), "M 260.00 150.00 A 110 110 0 0 1 40.00 150.00", "exactly 180 is not large")
    t = H.palette(Path("/nonexistent.css"))
    knob = lambda bw: H.gauge_body(t, bw, None, "Download", t["download"])
    ok('<circle cx="54.7" cy="205.0" r="10"' in knob(0), "knob rests at the start")
    ok('<circle cx="245.3" cy="205.0" r="10"' in knob(2e9), "knob rests at the end")
    ok('<circle cx="150.0" cy="40.0" r="10"' in knob(3.75e6), "knob at 30 Mbps is at the top of the dial")
    eq(H.gauge_fraction(0), 0)
    eq(H.gauge_fraction(-3), 0)
    eq(H.gauge_fraction(float("nan")), 0)
    eq(H.gauge_fraction(1), 1 / 7)
    eq(H.gauge_fraction(5), 2 / 7)
    eq(H.gauge_fraction(1000), 1)
    eq(H.gauge_fraction(5000), 1)
    eq(H.gauge_fraction(0.5), 0.5 / 7)
    ok(abs(H.gauge_fraction(30) - 3.5 / 7) < 1e-12, "30 Mbps sits halfway between 10 and 50")
    ok('font-size="14" fill="#8a8a8a">1000<' in knob(0), "tick labels are 14 units")


def t_svg(root):
    t = H.palette(root / "missing.css")
    eq(H.xml("<>&\"'"), "&lt;&gt;&amp;&quot;&#x27;")
    eq(H.xml("a&amp;"), "a&amp;amp;")
    hostile = [float("nan"), float("inf"), -float("inf"), -5, 1e308, 1e-320, None, 0, "7", True]
    bad_samples = [float("nan"), float("inf"), -3, 1e308, 5, "x", None, 1, 2]
    for bw in hostile:
        for prog in (None, 0, 0.5, 7, -2, float("nan"), float("inf")):
            svg_ok(H.svg(300, 240, H.gauge_body(t, bw, prog, "Download", t["download"])))
    for samples in (bad_samples, [], [5], [0, 0, 0], [1e12, 2e12]):
        svg_ok(H.svg(300, 100, H.sparkline_body(t, samples, t["download"], 300, 100, "Download")))
    for lat in ({}, {"latency": 0}, {"latency": float("nan"), "low": float("inf"), "high": -1, "jitter": 1e308},
                {"latency": 5, "low": 9, "high": 1, "jitter": 99}, {"latency": 1e308, "high": 1e308}):
        svg_ok(H.svg(H.W, H.LAT_H, H.latency_body(t, lat, NASTY, t["ping"])))
    for progress in (float("nan"), 9, -9):
        svg_ok(H.ring_svg(t, progress, "#112233"))
    r = X.full_result()
    r["server"]["name"] = r["interface"]["isp"] = r["interface"]["name"] = NASTY
    r["isp"] = NASTY
    r["result"]["url"] = "https://www.speedtest.net/result/c/" + "a" * 120
    d = X.view_dict(phase="done", result=r)
    for phase in ("starting", "ping", "download", "upload", "done", "error"):
        base = {**d, "phase": phase, "progress": {"ping": 0.5, "download": 0.4, "upload": 0.9},
                "error": NASTY + "x" * 300 if phase == "error" else None}
        for samples in (d["samples"], {"download": bad_samples, "upload": []}):
            markup = H.dashboard_svg(t, {**base, "samples": samples})
            eq(svg_ok(markup).get("viewBox"), "0 0 300 616", f"{phase} viewBox")
            ok(NASTY not in markup, f"{phase}: raw name in markup")
    up = {**d, "phase": "upload", "loading": True, "progress": {"ping": None, "download": None, "upload": 0.4}}
    dn = {**d, "phase": "download", "loading": True, "progress": {"ping": None, "download": 0.4, "upload": None}}
    up_svg, dn_svg = H.dashboard_svg(t, up), H.dashboard_svg(t, dn)
    ok("40% · Upload" in up_svg and "40% · Download" in dn_svg, "running caption")
    ok(up_svg.index("Upload") < up_svg.index("Download"), "the running gauge comes first (upload)")
    ok(dn_svg.index("Download") < dn_svg.index("Upload"), "the running gauge comes first (download)")
    ok("waiting…" in dn_svg, "the waiting gauge says so")
    blank = X.view_dict(phase="starting", loading=True, result=C.default_result(), samples={"download": [], "upload": []})
    ok("connecting…" in H.dashboard_svg(t, blank), "starting caption")
    ok("measuring…" in H.dashboard_svg(t, {**blank, "phase": "ping"}), "ping pill")
    err_svg = H.dashboard_svg(t, {**d, "phase": "error", "error": "Boom"})
    ok("Speedtest failed" in err_svg and "Boom" in err_svg, "error box")
    ok("Speedtest failed" not in dn_svg and "Speedtest failed" not in H.dashboard_svg(t, d), "no error box otherwise")
    for markup in (H.ping_svg(t, r), H.speed_svg(t, "Download", d), H.speed_svg(t, "Upload", up), H.export_svg(t, d)):
        svg_ok(markup)
        ok(NASTY not in markup, "raw name in markup")
    for markup in (H.ping_svg(t, blank["result"]), H.speed_svg(t, "Download", blank), H.dashboard_svg(t, blank),
                   H.export_svg(t, {**blank, "phase": "done", "loading": False})):
        svg_ok(markup)
    w, h, body = H.dashboard_parts(t, d)
    eq((w, h), (300, 616))
    ok("JetBrainsMono Nerd Font, sans-serif" in body, "font family")
    export = H.export_svg(t, d)
    ok('width="332"' in export and "#1c1c1e" in export, "export canvas")
    ok("Packet loss" in export, "the summary card is part of the export")
    ok("Packet loss" not in H.dashboard_svg(t, d), "the pane dashboard stays within the pane height")
    long_url = "https://www.speedtest.net/result/c/" + "a" * 90
    items = [("Internet Server Provider", ""), ("ISP", NASTY), None, ("URL", long_url), ("Name", "x")]
    markup = H.svg(300, 200, H.table_body(t, items, 0)[0])
    svg_ok(markup)
    ok("…" in markup and NASTY not in markup and "&lt;b&gt;" in markup, "table escapes and shortens")
    big = H.sparkline_body(t, [1e6, 125e6, 125e6], t["download"], 300, 100)
    label = next(x for x in big.split("<text") if "Mbps" in x and "peak" not in x)
    ok('text-anchor="end"' in label and 'x="286.0"' in label, f"last value is right-aligned: {label[:90]}")
    ok(len(C.speed_str(125e6)) * 7.2 <= 96, "1000 Mbps fits the label column")


# ═══ install
def make_tgz(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(data)
            elif kind == "symlink":
                info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            elif kind == "hardlink":
                info.type, info.linkname = tarfile.LNKTYPE, "other"
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
            tf.addfile(info, io.BytesIO(data) if kind == "file" else None)
    return buf.getvalue()


class Resp:
    def __init__(self, data, length=None, url=C.CLI_URL, clock=None):
        self.body, self.at, self.url, self.clock = data, 0, url, clock
        self.headers = {} if length is None else {"Content-Length": length if isinstance(length, str) else str(length)}

    def read(self, n=-1):
        if self.clock:
            self.clock[0] += 30
            chunk, self.at = self.body[self.at:self.at + 1], self.at + 1
            return chunk
        chunk, self.at = self.body[self.at:self.at + n], self.at + n
        return chunk

    def geturl(self): return self.url
    def close(self): pass


def left_over(): return sorted(p.name for p in C.data_dir().iterdir()) if C.data_dir().exists() else []
def opener_of(resp):
    return lambda req, timeout=None: resp


def t_install():
    blob = b"#!/bin/sh\necho hi\n"
    good = make_tgz([("speedtest.md", b"doc", "file"), ("speedtest", blob, "file")])
    sha = hashlib.sha256(good).hexdigest()
    X.pin(blob)
    eq(C.CLI_URL, "https://install.speedtest.net/app/cli/ookla-speedtest-1.2.0-linux-x86_64.tgz")
    eq(C.CLI_SHA256, "5690596c54ff9bed63fa3732f818a05dbc2db19ad36ed68f21ca5f64d5cfeeb7")
    eq(C.MAX_ARCHIVE, 10 * 1024 * 1024)
    calls = []

    def fetch_of(data):
        def fetch(url, dest):
            calls.append(url)
            Path(dest).write_bytes(data)
        return fetch

    refuses(C.install_cli, fetch_of(good), sha, what="accept")
    eq((calls, left_over()), ([], []), "nothing happens before consent")
    C.write_consent()

    def refused(data, what, digest=None):
        calls.clear()
        refuses(C.install_cli, fetch_of(data), digest or hashlib.sha256(data).hexdigest(), what=what)
        eq(calls, [C.CLI_URL], f"{what}: fetched once")
        eq(left_over(), [], f"{what}: nothing left on disk")

    refused(good, "hash", digest="0" * 64)
    refused(good, "hash", digest=sha.upper()[:-1] + "0")
    refused(make_tgz([("speedtest", b"#!/bin/sh\necho evil\n", "file")]), "extracted binary")
    refused(make_tgz([("speedtest", blob + b" ", "file")]), "extracted binary")
    for name in ("../speedtest", "./speedtest", "bin/speedtest", "speedtest.md"):
        refused(make_tgz([(name, blob, "file")]), "no file named speedtest")
    for kind in ("symlink", "hardlink", "dir"):
        refused(make_tgz([("speedtest", b"", kind)]), "not a regular file")
    refused(good[: len(good) // 2], "cannot be read")
    refused(b"not a tar at all", "cannot be read")
    refused(make_tgz([("speedtest", b"x" * (C.MAX_BINARY + 1), "file")]), "too large")

    def netfail(url, dest): raise C.Err("download failed: boom")
    refuses(C.install_cli, netfail, sha, what="download failed")
    eq(left_over(), [], "network failure leaves nothing")

    def crash(url, dest):
        Path(dest).write_bytes(b"partial")
        raise OSError("disk")

    refuses(C.install_cli, crash, sha, what="disk")
    eq(left_over(), [], "disk failure leaves nothing")
    refuses(C.install_cli, fetch_of(good), sha, "http://install.speedtest.net/x.tgz", what="https")
    eq(left_over(), [])
    reads = []
    real_read = C.read_archive

    def spy(path):
        reads.append(path)
        data = real_read(path)
        Path(path).write_bytes(make_tgz([("speedtest", b"#!/bin/sh\necho swapped\n", "file")]))
        return data

    with X.patched(C, read_archive=spy):
        message = C.install_cli(fetch_of(good), sha)
    eq(len(reads), 1, "the archive is read once")
    ok("installed" in message, message)
    eq(C.cli_path().read_bytes(), blob, "the hashed buffer is what gets extracted")
    eq((X.mode(C.cli_path()), X.mode(C.cli_dir()), X.mode(C.data_dir())), (0o755, 0o700, 0o700))
    eq(left_over(), ["cli"])
    eq([p.name for p in C.cli_dir().iterdir()], ["speedtest"])
    calls.clear()
    ok("already installed" in C.install_cli(fetch_of(b"bad"), "0" * 64), "second install is a no-op")
    eq(calls, [], "no download when installed")
    C.cli_path().write_bytes(blob + b"!")
    calls.clear()
    ok("installed" in C.install_cli(fetch_of(good), sha), "a tampered binary is replaced")
    eq((calls, C.cli_path().read_bytes()), ([C.CLI_URL], blob))
    C.clear_cli()
    ok(not C.cli_dir().exists() and C.data_dir().exists(), "clear removes only cli/")
    C.private_dir(C.data_dir() / "keep")
    C.clear_cli()
    ok((C.data_dir() / "keep").exists(), "clear keeps siblings")
    shutil.rmtree(C.data_dir() / "keep")
    old = os.umask(0)
    try:
        C.install_cli(fetch_of(good), sha)
    finally:
        os.umask(old)
    eq((X.mode(C.cli_path()), X.mode(C.cli_dir())), (0o755, 0o700), "modes do not depend on the umask")
    C.clear_cli()
    shutil.rmtree(C.data_dir())


def t_download(root):
    dest = root / "dl.tgz"
    cap = C.MAX_ARCHIVE
    refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(Resp(b"x", length=cap + 1)), what="too large")
    ok(not dest.exists(), "header refusal writes nothing")
    big = Resp(b"x" * (cap + 5))
    refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(big), what="too large")
    ok(not dest.exists(), "stream refusal removes the partial file")
    refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(Resp(b"x" * (cap + 5), length=5)), what="too large")
    for length in ("12abc", "²", "٣", "-1", "", "1 2"):
        refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(Resp(b"x", length=length)), what="Content-Length")
    refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(Resp(b"x", url="http://evil.example/x")), what="https")
    refuses(C.fetch_archive, "http://install.speedtest.net/x", dest, opener_of(Resp(b"x")), what="https")
    refuses(C.fetch_archive, "file:///etc/passwd", dest, opener_of(Resp(b"x")), what="https")

    def boom(req, timeout=None): raise OSError("network down")

    refuses(C.fetch_archive, C.CLI_URL, dest, boom, what="download failed")
    refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(Resp(b"")), what="empty")
    ok(not dest.exists(), "empty download is removed")
    C.fetch_archive(C.CLI_URL, dest, opener_of(Resp(b"hello", length=5)))
    eq(dest.read_bytes(), b"hello")
    eq(X.mode(dest), 0o600)
    dest.unlink()
    clock = [0.0]
    slow = Resp(b"x" * 1000, clock=clock)
    refuses(C.fetch_archive, C.CLI_URL, dest, opener_of(slow), clock=lambda: clock[0], what="too slow")
    ok(slow.at <= 6, f"the total deadline stops a trickle after {slow.at} reads")
    ok(not dest.exists(), "slow download is removed")
    handler = C.HttpsOnly()
    req = urllib.request.Request(C.CLI_URL)
    refuses(handler.redirect_request, req, None, 302, "Found", {}, "http://evil.example/x", what="https")
    followed = handler.redirect_request(req, io.BytesIO(b""), 302, "Found", {}, "https://install.speedtest.net/y")
    ok(followed is not None, "an https redirect is followed")


# ═══ files, directories, notifications, CLI pinning
def t_files(root):
    deep = root / "private" / "a" / "b"
    C.private_dir(deep)
    for p in (deep, deep.parent, deep.parent.parent):
        eq(X.mode(p), 0o700, f"{p.name} is private")
    os.chmod(deep, 0o755)
    C.private_dir(deep)
    eq(X.mode(deep), 0o700, "an existing dir is tightened")
    C.write_private(deep / "f", "x")
    eq(X.mode(deep / "f"), 0o600)
    real_replace = os.replace

    def failing(src, dst): raise OSError("disk full")

    os.replace = failing
    try:
        try:
            C.write_private(deep / "g", "x")
        except OSError:
            pass
        else:
            raise AssertionError("write_private hid the failure")
    finally:
        os.replace = real_replace
    eq(sorted(p.name for p in deep.iterdir()), ["f"], "a failed write leaves no temp file")
    shared = root / "shared"
    shared.mkdir()
    real_uid = os.getuid
    os.getuid = lambda: real_uid() + 1
    try:
        refuses(C.private_dir, shared, what="not owned")
    finally:
        os.getuid = real_uid
    link = root / "link"
    os.symlink(shared, link)
    refuses(C.private_dir, link, what="not owned")
    run = os.environ.pop("XDG_RUNTIME_DIR")
    try:
        refuses(C.run_dir, what="XDG_RUNTIME_DIR")
    finally:
        os.environ["XDG_RUNTIME_DIR"] = run
    eq(C.run_dir(), Path(run) / "zunder-speedtest")


def t_notify(root):
    err = io.StringIO()
    with X.path_of(X.ROOT / "nobin"), contextlib.redirect_stderr(err):
        C.notify("hello <b> & bye")
    eq(err.getvalue().strip(), "hello  b    bye", "fallback prints a clean message on stderr")
    X.reset_logs()
    C.notify("<i>x</i> & y")
    eq(X.read("NOTE_LOG").strip(), "-a speedtest --  i x /i    y", "notify-send gets a clean message")
    X.sh_script(X.BIN / "notify-send", "exit 1\n")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        C.notify("failed send")
    eq(err.getvalue().strip(), "failed send", "a failing notify-send falls back to stderr")
    X.sh_script(X.BIN / "notify-send", 'printf "%s\\n" "$*" >> "$FAKE_NOTE_LOG"\n')


def t_cli_status(root):
    blob = b"#!/bin/sh\nexit 0\n"
    X.put_cli(blob.decode()[len("#!/bin/sh\n"):])
    eq(C.cli_status(), "", "pinned binary is ready")
    ok(C.cli_ready(), "ready")
    C.cli_path().write_bytes(blob.replace(b"0", b"1"))
    ok("hash" in C.cli_status(), C.cli_status())
    C.cli_path().write_bytes(blob + b"x")
    ok("size" in C.cli_status(), C.cli_status())
    X.put_cli(blob.decode()[len("#!/bin/sh\n"):])
    os.chmod(C.cli_path(), 0o666)
    ok("plain file" in C.cli_status(), "group/other writable binary")
    os.chmod(C.cli_path(), 0o644)
    ok("not executable" in C.cli_status(), C.cli_status())
    os.chmod(C.cli_path(), 0o755)
    os.chmod(C.cli_dir(), 0o755)
    ok("private" in C.cli_status(), "cli dir with a loose mode")
    os.chmod(C.cli_dir(), 0o700)
    real = C.cli_path()
    moved = C.data_dir() / "real-cli"
    os.rename(C.cli_dir(), moved)
    os.symlink(moved, C.cli_dir())
    ok("private" in C.cli_status(), "symlinked cli dir")
    ok(not C.cli_ready(), "a symlinked dir is not ready")
    os.unlink(C.cli_dir())
    os.rename(moved, C.cli_dir())
    plain = C.data_dir() / "plain"
    os.rename(C.cli_dir(), plain)
    C.cli_dir().write_text("a file, not a directory")
    os.chmod(C.cli_dir(), 0o600)
    ok("private" in C.cli_status(), f"a file in place of cli/: {C.cli_status()}")
    C.cli_dir().unlink()
    os.rename(plain, C.cli_dir())
    os.symlink(real, C.cli_dir() / "other")
    eq(C.cli_status(), "", "extra entries in cli/ are ignored")
    os.unlink(C.cli_dir() / "other")
    os.unlink(real)
    os.symlink("/bin/sh", real)
    ok("plain file" in C.cli_status(), "symlinked binary")
    os.unlink(real)
    eq(C.cli_status(), "missing")
    ok(not C.cli_ready(), "missing is not ready")
    shutil.rmtree(C.data_dir())
    eq(C.cli_status(), "missing", "no data dir at all")
    env = C.cli_env()
    ok(set(env) <= {"HOME", "LANG", "PATH", "XDG_CONFIG_HOME", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"}, str(set(env)))
    eq(env["HTTPS_PROXY"], "http://proxy.invalid:3128")
    ok("XDG_RUNTIME_DIR" not in env and "NIRI_SOCKET" not in env, "no session variables")


def t_defaults():
    import inspect
    eq((C.WATCHDOG, C.TICK, C.MAX_MISSES), (180.0, 1.0, 3), "documented run defaults")
    for fn in (C.start_run, C.restart):
        params = inspect.signature(fn).parameters
        eq((params["watchdog"].default, params["tick"].default), (C.WATCHDOG, C.TICK), f"{fn.__name__} defaults")


def run(E):
    import selftest_run as R
    import selftest_ui as U
    root = Path(tempfile.mkdtemp(prefix="speedtest-selftest-"))
    saved = dict(os.environ)
    pins = (C.CLI_BIN_SHA256, C.CLI_BIN_SIZE, C.SELF)
    try:
        X.setup(root)
        for test in (t_format, t_thresholds, t_metadata, t_failures, t_events, t_order, t_state, t_state_rules, t_defaults, t_geometry):
            test()
        for test in (t_palette, t_svg, t_download, t_files, t_notify):
            test(root)
        t_install()
        t_cli_status(root)
        R.t_proc(root)
        R.portable_proc()
        U.run(E, root)
        R.run(E, root)
        U.hygiene(E, root)
    finally:
        os.environ.clear()
        os.environ.update(saved)
        C.CLI_BIN_SHA256, C.CLI_BIN_SIZE, C.SELF = pins
        shutil.rmtree(root, ignore_errors=True)
    print("selftest ok" + (f" ({', '.join(X.SKIPPED)} checks skipped)" if X.SKIPPED else ""))
