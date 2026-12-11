# Speedtest charts: the Raycast SVG gauge, sparkline, latency, summary and dashboard bodies in a 300 px portrait layout, plus the SVG to PNG step.
import hashlib, html, math, os, re, shutil, subprocess, tempfile
from pathlib import Path
import core as C

W, GAUGE_W, GAUGE_H, SCALE = 300, 300, 240, 0.8
TICKS, START_DEG, SWEEP_DEG = [0, 1, 5, 10, 50, 100, 500, 1000], 150, 240
FONT = 'font-family="JetBrainsMono Nerd Font, sans-serif"'
ACCENTS = {"download": "#228CF6", "upload": "#7B4EF8", "ping": "#FFCC47", "good": "#4EF8A7", "bad": "#F84E4E"}
DARK = {"text": "#ffffff", "muted": "#8a8a8a", "faint": "#3a3a3a", "card": "#242424", "track": "#333333"}
DEFINE = re.compile(r"@define-color\s+(\w+)\s+(?:(#[0-9a-fA-F]{6})|alpha\(\s*(#[0-9a-fA-F]{6})\s*,\s*[0-9.]+\s*\))\s*;")
THEME_MAP = (("text", "fg"), ("muted", "muted"), ("track", "faint"), ("card", "ghost"))
PNG_SIGNATURE, KEEP_FRAMES, RENDER_TIMEOUT, CSS_BYTES = b"\x89PNG\r\n\x1a\n", 60, 10, 65536
LAT_H, SPARK_H, PILL_H, PILL_GAP, GAP = 150, 100, 32, 6, 10
EXPORT_PAD, EXPORT_BG = 16, "#1c1c1e"
EXPORT_W = W + 2 * EXPORT_PAD
ORDER = ["starting", "ping", "download", "upload", "done"]


# ═══ palette and primitives
def read_css(path):
    try: return Path(path).read_bytes()[:CSS_BYTES].decode("utf-8", "replace")
    except OSError: return ""
def palette(path=None):
    defs = {m.group(1): m.group(2) or m.group(3) for m in DEFINE.finditer(read_css(path or C.theme_path()))}
    t = {**DARK, **ACCENTS, **{key: defs[name] for key, name in THEME_MAP if name in defs}}
    return {**t, "faint": t["track"]}
def xml(s): return html.escape(str(s), quote=True)
def fin(v, hi=1e15):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v: return 0.0
    try: return min(max(float(v), 0.0), hi)
    except OverflowError: return hi
def n1(v): return f"{fin(v):.1f}"
def svg(w, h, body): return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" viewBox="0 0 {w:.0f} {h:.0f}">{body}</svg>'
def text(x, y, s, size, fill, weight=None, anchor=None, raw=False):
    extra = (f' text-anchor="{anchor}"' if anchor else "") + (f' font-weight="{weight}"' if weight else "")
    return f'<text x="{n1(x)}" y="{n1(y)}"{extra} {FONT} font-size="{size}" fill="{fill}">{s if raw else xml(s)}</text>'
def rect(x, y, w, h, fill, rx=12, opacity=None, border=""):
    return f'<rect x="{n1(x)}" y="{n1(y)}" width="{n1(w)}" height="{n1(h)}" rx="{rx}" fill="{fill}"' + (f' fill-opacity="{opacity}"' if opacity is not None else "") + f"{border}/>"
def ellipsize(s, n): return s if len(s) <= n else s[:n - 1] + "…"
def wrap(s, width, lines):
    out, cur = [], ""
    for word in s.split():
        if cur and len(cur) + 1 + len(word) > width: out, cur = out + [cur], word
        else: cur = f"{cur} {word}".strip()
    out = out + [cur]
    kept = [ellipsize(l, width) for l in out[:lines]]
    return kept[:-1] + [ellipsize(kept[-1], width - 1) + "…"] if len(out) > lines else kept
def stack(parts, gap=GAP):
    y, out = 0.0, []
    for h, body in parts:
        out.append(f'<g transform="translate(0,{y:.1f})">{body}</g>')
        y += h + gap
    return max(y - gap, 0.0), "".join(out)
def polar(cx, cy, r, deg):
    a = math.radians(deg)
    return cx + math.cos(a) * r, cy + math.sin(a) * r
def arc_path(cx, cy, r, from_deg, to_deg):
    (x0, y0), (x1, y1) = polar(cx, cy, r, from_deg), polar(cx, cy, r, to_deg)
    return f"M {x0:.2f} {y0:.2f} A {r} {r} 0 {1 if to_deg - from_deg > 180 else 0} 1 {x1:.2f} {y1:.2f}"
def stroke_arc(d, color, width, extra=""): return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round"{extra}/>'


# ═══ gauge
def gauge_fraction(m):
    last = len(TICKS) - 1
    if not isinstance(m, (int, float)) or not m > 0: return 0.0
    if m >= TICKS[last]: return 1.0
    for i in range(last):
        if m < TICKS[i + 1]: return (i + (m - TICKS[i]) / (TICKS[i + 1] - TICKS[i])) / last
    return 1.0
def split_speed(bandwidth):
    value, _, unit = C.speed_str(bandwidth).partition(" ")
    return (value, unit) if unit else ("—", "Mbps")
def tick_mark(t, cx, cy, r, i, mark):
    deg = START_DEG + SWEEP_DEG * i / (len(TICKS) - 1)
    (x1, y1), (x2, y2), (tx, ty) = polar(cx, cy, r + 11, deg), polar(cx, cy, r + 17, deg), polar(cx, cy, r + 29, deg)
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{t["muted"]}" stroke-width="2"/>'
            + text(tx, ty + 4, mark, 14, t["muted"], anchor="middle"))
def gauge_body(t, bandwidth, progress, label, color, status=None, status_color=None):
    cx, cy, r, width = GAUGE_W / 2, 150, 110, 14
    fraction = gauge_fraction(C.mbps(bandwidth))
    knob_deg = START_DEG + SWEEP_DEG * fraction
    value, unit = split_speed(bandwidth)
    prog = None if progress is None else fin(progress, 1.0)
    running = prog is not None and prog < 1
    filled = stroke_arc(arc_path(cx, cy, r, START_DEG, knob_deg), color, width) if fraction > 0 else ""
    ring = stroke_arc(arc_path(cx, cy, r - 18, START_DEG, START_DEG + SWEEP_DEG * max(prog, 0.005)), color, 3, ' opacity="0.45"') if running else ""
    kx, ky = polar(cx, cy, r, knob_deg)
    caption = status if status is not None else f"{math.floor(prog * 100 + 0.5)}% · {label}" if running else label
    return (stroke_arc(arc_path(cx, cy, r, START_DEG, START_DEG + SWEEP_DEG), t["track"], width) + filled + ring
            + "".join(tick_mark(t, cx, cy, r, i, m) for i, m in enumerate(TICKS))
            + f'<circle cx="{kx:.1f}" cy="{ky:.1f}" r="10" fill="{t["text"]}" stroke="{color}" stroke-width="3"/>'
            + text(cx, cy + 4, value, 38, t["text"], "700", "middle") + text(cx, cy + 28, unit, 14, t["muted"], anchor="middle")
            + text(cx, GAUGE_H - 8, caption, 13, status_color or color, "600", "middle"))


# ═══ sparkline, latency, summary, table
def sparkline_body(t, samples, color, w, h, title=None):
    pad, label_w = 14, 96
    top = 22 if title else 0
    card = rect(0, 0, w, h, t["card"]) + (text(pad, pad + 4, title, 11, t["muted"], "600") if title else "")
    values = [fin(v) for v in samples]
    if len(values) < 2:
        mid = (h + top) / 2
        return (card + f'<line x1="{pad}" y1="{mid:.1f}" x2="{w - pad}" y2="{mid:.1f}" stroke="{t["faint"]}" stroke-width="2" stroke-dasharray="6 6"/>'
                + text(w / 2, mid - 12, "waiting for samples…", 13, t["muted"], anchor="middle"))
    peak = max(max(values), 1)
    plot_top, plot_bottom = pad + top + 16, h - pad
    pts = [(pad + i / (len(values) - 1) * (w - pad * 2 - label_w), plot_bottom - v / peak * (plot_bottom - plot_top)) for i, v in enumerate(values)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    (last_x, last_y), last = pts[-1], values[-1]
    label_y = min(max(last_y, plot_top + 6), plot_bottom - 16) + 5
    return (card + f'<line x1="{pad}" y1="{plot_top}" x2="{w - pad - label_w}" y2="{plot_top}" stroke="{t["faint"]}" stroke-width="1" stroke-dasharray="4 4"/>'
            + text(pad, plot_top - 5, f"peak {C.speed_str(peak)}", 11, t["muted"])
            + f'<polygon points="{pad},{plot_bottom} {line} {last_x:.1f},{plot_bottom}" fill="{color}" opacity="0.18"/>'
            + f'<polyline points="{line}" fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>'
            + f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="4.5" fill="{color}"/>'
            + text(w - pad, label_y, C.speed_str(last), 12, t["text"], "600", "end") + text(w - pad, h - pad + 2, f"{len(values)} samples", 11, t["muted"], anchor="end"))
def latency_body(t, data, title, color):
    x0, x1, track_y = 24, W - 24, 88
    d = {k: fin(data.get(k), 1e6) for k in ("latency", "low", "high", "jitter")}
    card = rect(0, 0, W, LAT_H, t["card"])
    if not d["latency"]:
        return (card + f'<line x1="{x0}" y1="{track_y}" x2="{x1}" y2="{track_y}" stroke="{t["faint"]}" stroke-width="6" stroke-linecap="round"/>'
                + text(W / 2, track_y - 28, f"waiting for {title.lower()}…", 14, t["muted"], anchor="middle"))
    domain = max(d["high"], d["latency"] + d["jitter"], 1) * 1.15
    to_x = lambda ms: x0 + ms / domain * (x1 - x0)
    clamp_x = lambda x: min(max(x, x0 + 24), x1 - 24)
    low_x, high_x, lat_x, half = to_x(d["low"]), to_x(d["high"]), to_x(d["latency"]), max(to_x(d["jitter"]) - x0, 0) / 2
    jitter = f'jitter <tspan font-weight="600" fill="{t["text"]}">{C.ping_str(d["jitter"])}</tspan>'
    return (card + text(x0, 40, C.ping_str(d["latency"]), 24, t["text"], "700") + text(x0, 58, title, 12, t["muted"])
            + text(x1, 40, jitter, 12, t["muted"], anchor="end", raw=True)
            + f'<line x1="{x0}" y1="{track_y}" x2="{x1}" y2="{track_y}" stroke="{t["track"]}" stroke-width="6" stroke-linecap="round"/>'
            + f'<line x1="{low_x:.1f}" y1="{track_y}" x2="{high_x:.1f}" y2="{track_y}" stroke="{t["muted"]}" stroke-width="6" stroke-linecap="round" opacity="0.55"/>'
            + rect(lat_x - half, track_y - 12, half * 2, 24, color, 6, 0.28)
            + f'<circle cx="{lat_x:.1f}" cy="{track_y}" r="8" fill="{color}"/><circle cx="{lat_x:.1f}" cy="{track_y}" r="3.5" fill="{t["card"]}"/>'
            + text(clamp_x(low_x), track_y + 34, f"low {C.ping_str(d['low'])}", 11, t["muted"], anchor="middle")
            + text(clamp_x(high_x), track_y + 34, f"high {C.ping_str(d['high'])}", 11, t["muted"], anchor="middle")
            + text(x0, track_y + 52, "0 ms", 11, t["muted"]) + text(x1, track_y + 52, f"{domain:.0f} ms", 11, t["muted"], anchor="end"))
def ring_svg(t, progress, color):
    c, r = 16, 11
    circumference = 2 * math.pi * r
    offset = circumference * (1 - min(max(fin(progress, 1.0), 0.02), 1))
    return svg(32, 32, f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{t["track"]}" stroke-width="4"/>'
               f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{color}" stroke-width="4" stroke-linecap="round" stroke-dasharray="{circumference:.2f}" '
               f'stroke-dashoffset="{offset:.2f}" transform="rotate(-90 {c} {c})"/>')
def summary_body(t, r):
    bars = [("Download", r["download"].get("bandwidth"), t["download"]), ("Upload", r["upload"].get("bandwidth"), t["upload"])]
    peak = max(max(fin(b) for _, b, _ in bars), 1)
    out = []
    for i, (label, bw, color) in enumerate(bars):
        y, width = 12 + i * 52, max(fin(bw) / peak * 272, 6 if fin(bw) > 0 else 0)
        out.append(text(14, y + 16, label, 13, t["muted"]) + text(286, y + 16, C.speed_str(bw), 14, t["text"], "600", "end")
                   + rect(14, y + 24, 272, 14, t["faint"], 7) + rect(14, y + 24, width, 14, color, 7))
    y, p = 12 + len(bars) * 52 + 4, r["ping"]
    lines = ([("Ping", C.ping_str(p.get("latency"))), ("Jitter", C.ping_str(p.get("jitter"))), ("Packet loss", f"{C.to_fixed(fin(p.get('packetLoss')), 1)}%")]
             if p.get("latency") else [("Ping", "—")])
    for j, (label, value) in enumerate(lines):
        out.append((f'<circle cx="20" cy="{y + j * 20 - 4}" r="5" fill="{t["ping"]}"/>' if j == 0 else "") + text(34, y + j * 20, label, 13, t["muted"]) + text(286, y + j * 20, value, 13, t["text"], "600", "end"))
    h = y + len(lines) * 20 + 4
    return h, rect(0, 0, W, h, t["card"]) + "".join(out)
def table_body(t, items, y0=0):
    out, y = [], y0
    for it in items:
        if it is None: y += 8
        elif not it[1]:
            out.append(text(14, y + 14, it[0], 12, t["text"], "700"))
            y += 20
        elif len(it[1]) <= 24:
            out.append(text(22, y + 11, it[0], 11, t["muted"]) + text(286, y + 11, it[1], 11, t["text"], anchor="end"))
            y += 15
        else:
            out.append(text(22, y + 11, it[0], 11, t["muted"]) + text(22, y + 26, ellipsize(it[1], 40), 11, t["text"]))
            y += 30
    return "".join(out), y - y0


# ═══ row images and the dashboard
def stepper_body(t, d, y):
    phase, r = d["phase"], d["result"]
    values = {"ping": C.ping_str(r["ping"].get("latency")) if r["ping"].get("latency") else "",
              "download": C.speed_str(r["download"].get("bandwidth")) if r["download"].get("bandwidth") else "",
              "upload": C.speed_str(r["upload"].get("bandwidth")) if r["upload"].get("bandwidth") else ""}
    out = []
    for i, (key, title) in enumerate((("ping", "Ping"), ("download", "Download"), ("upload", "Upload"))):
        value, color = values[key], t[key]
        done = value != "" if phase == "error" else ORDER.index(phase) > ORDER.index(key)
        active = phase == key
        lit = active or done
        top = y + i * (PILL_H + PILL_GAP)
        border = f' stroke="{color}" stroke-width="2"' if active else ""
        out.append(rect(0, top, W, PILL_H, color if lit else t["card"], 12, 0.28 if active else 0.16 if done else 1, border)
                   + f'<circle cx="18" cy="{top + PILL_H / 2}" r="5" fill="{color if lit else t["track"]}"/>'
                   + text(34, top + 20, title, 12, t["text"] if lit else t["muted"], "600")
                   + text(W - 14, top + 20, "measuring…" if active and not value else value or "pending", 12, t["text"] if lit else t["muted"], anchor="end"))
    return "".join(out)
def error_box(t, message, y):
    lines = wrap(message or "Something went wrong. Please try again.", 36, 3)
    body = text(W / 2, y + 26, "Speedtest failed", 16, t["bad"], "600", "middle")
    body += "".join(text(W / 2, y + 48 + i * 15, line, 12, t["muted"], anchor="middle") for i, line in enumerate(lines))
    return rect(0, y, W, SPARK_H, t["bad"], 12, 0.14) + body
def meter(t, d, kind):
    label, phase, color, speed = kind.capitalize(), d["phase"], t[kind], d["result"][kind]
    bandwidth = speed.get("bandwidth")
    if phase == kind: return gauge_body(t, bandwidth, d["progress"][kind], label, color)
    finished = (bandwidth or 0) > 0 if phase == "error" else ORDER.index(phase) > ORDER.index(kind)
    if finished: return gauge_body(t, bandwidth, None, label, color)
    waiting = label if phase == "error" else f"{label} · {'connecting…' if phase == 'starting' else 'waiting…'}"
    return gauge_body(t, 0, None, label, color, waiting, t["muted"])
def dashboard_parts(t, d):
    phase = d["phase"]
    kinds = ("upload", "download") if phase == "upload" else ("download", "upload")
    parts, y = [], 0.0
    for kind in kinds:
        parts.append(f'<g transform="translate({(W - GAUGE_W * SCALE) / 2:.1f},{y:.1f}) scale({SCALE})">{meter(t, d, kind)}</g>')
        y += GAUGE_H * SCALE + 8
    live = kinds[0]
    parts.append(error_box(t, d["error"], y) if phase == "error"
                 else f'<g transform="translate(0,{y:.1f})">{sparkline_body(t, d["samples"][live], t[live], W, SPARK_H, f"{live.capitalize()} over time")}</g>')
    y += SPARK_H + 8
    parts.append(stepper_body(t, d, y))
    return W, y + 3 * PILL_H + 2 * PILL_GAP, "".join(parts)
def dashboard_svg(t, d): return svg(*dashboard_parts(t, d))
def export_svg(t, d):
    w, h, body = dashboard_parts(t, d)
    total, stacked = stack([(h, body)] + ([summary_body(t, d["result"])] if d["phase"] == "done" else []))
    full_w, full_h = w + 2 * EXPORT_PAD, total + 2 * EXPORT_PAD
    return svg(full_w, full_h, rect(0, 0, full_w, full_h, EXPORT_BG, 18) + f'<g transform="translate({EXPORT_PAD},{EXPORT_PAD})">{stacked}</g>')
def with_table(t, parts, items):
    table, height = table_body(t, items)
    h, body = stack(parts + [(height, table)])
    return svg(W, h, body)
def ping_svg(t, r): return with_table(t, [(LAT_H, latency_body(t, r["ping"], "Idle latency", t["ping"]))], C.flat_metadata(r["ping"]))
def speed_svg(t, label, d):
    key = label.lower()
    speed, color = d["result"][key], t[key]
    lat = speed.get("latency") or {}
    parts = [(GAUGE_H * SCALE, f'<g transform="translate({(W - GAUGE_W * SCALE) / 2:.1f},0) scale({SCALE})">{gauge_body(t, speed.get("bandwidth"), d["progress"][key], label, color)}</g>'),
             (SPARK_H, sparkline_body(t, d["samples"][key], color, W, SPARK_H)),
             (LAT_H, latency_body(t, {**lat, "latency": lat.get("iqm")}, f"{label} latency (IQM)", color))]
    return with_table(t, parts, C.flat_metadata(speed))


# ═══ SVG to PNG
def frame_time(path):
    try: return path.stat().st_mtime
    except FileNotFoundError: return None
def prune():
    aged = [(t, p) for p in C.img_dir().glob("*.png") if (t := frame_time(p)) is not None]
    for _, old in sorted(aged, reverse=True)[KEEP_FRAMES:]: old.unlink(missing_ok=True)
def rasterize(rsvg, svg_text, px, out):
    work = Path(tempfile.mkdtemp(dir=C.img_dir(), prefix=".r-"))
    try:
        (work / "in.svg").write_text(svg_text)
        try: run = subprocess.run([rsvg, "-w", str(px), "-o", str(work / "out.png"), str(work / "in.svg")], capture_output=True, text=True, timeout=RENDER_TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired: raise C.Err("rsvg-convert timed out") from None
        except OSError as e: raise C.Err(f"rsvg-convert could not run: {e}") from None
        if run.returncode: raise C.Err(f"rsvg-convert failed: {run.stderr.strip()[:120] or 'exit ' + str(run.returncode)}")
        if (work / "out.png").read_bytes()[:8] != PNG_SIGNATURE: raise C.Err("rsvg-convert did not produce a PNG")
        os.chmod(work / "out.png", 0o600)
        os.replace(work / "out.png", out)
    finally: shutil.rmtree(work, ignore_errors=True)
def render_png(svg_text, px):
    out = C.img_dir() / f"{hashlib.sha256(f'{px}:{svg_text}'.encode()).hexdigest()[:32]}.png"
    try: os.utime(out)
    except FileNotFoundError: pass
    else: return out
    rsvg = shutil.which("rsvg-convert")
    if not rsvg: raise C.Err("rsvg-convert is not installed (package librsvg)")
    C.private_dir(C.img_dir())
    rasterize(rsvg, svg_text, px, out)
    prune()
    return out
