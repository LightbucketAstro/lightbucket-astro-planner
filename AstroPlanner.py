"""
Lightbucket Astro Planner — astrophotography planner.

A Tkinter desktop application for planning deep-sky astrophotography sessions.
Calculates recommended sub-exposure times, tonight's imaging window, target
visibility, framing, and moon/twilight conditions based on the observer's
location, equipment, and sky conditions.  Exports target lists to NINA
(Nighttime Imaging 'N' Astronomy) as .ninaTargetSet files.

Major components
----------------
Module-level astronomy helpers :
    Julian date, alt/az, moon phase & position, twilight, transit, and
    the nightly imaging-window scan.
AstroApp (Tk class) :
    Sidebar UI — Explore, Tonight's Plan, Manage Equipment, Settings —
    plus day/night theming, the modal Frame dialog (DSS image with FOV
    overlay + altitude chart), and catalog search. The Plan tab combines
    target browsing, tonight's committed plan, and a collapsible
    schedule-timeline (Gantt) strip.

File layout on disk
-------------------
~/LightbucketAstroPlanner/astro_gear.json        — equipment inventory, preferences, last session
~/LightbucketAstroPlanner/astro_gear.json.bak    — copy of the gear file as it was at launch
~/LightbucketAstroPlanner/ngc_catalog.csv        — NGC/IC catalog (downloaded on first run)
~/LightbucketAstroPlanner/ngc_addendum.csv       — OpenNGC addendum (non-NGC/IC objects)
~/LightbucketAstroPlanner/sessions/*.json        — saved session plans
~/LightbucketAstroPlanner/skymap_catalog/        — optional Extended/Full sky-map tiers
~/LightbucketAstroPlanner/crash.log, skymap.log  — diagnostics
%LOCALAPPDATA%\\LightbucketAstroPlanner\\...       — equivalent paths on Windows
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog, font as tkfont
import json
import os
import sys
import platform
import math
import colorsys
import csv
import urllib.request
import urllib.error
import urllib.parse
import queue
import subprocess
import re
import webbrowser
import ssl
import threading
import io
import time
import traceback
import shutil
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from PIL import Image, ImageTk

__version__ = "2.4.0"

# ── Update checking (GitHub Releases) ──────────────────────────────────────
# The app is distributed solely through GitHub Releases, so the public,
# unauthenticated releases API is all we need to find out whether a newer
# build exists.  Rate limit for unauthenticated calls is 60/hour per IP —
# far beyond our once-a-day check.
#
# Policy is deliberately "notify, don't install":  the builds are unsigned,
# so silently downloading and swapping a running app would fight Gatekeeper
# and SmartScreen and risk corrupting an install mid-session.  Instead we
# surface a dismissible banner and hand the user to the release page.
UPDATE_REPO         = "LightbucketAstro/lightbucket-astro-planner"
UPDATE_API_URL      = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_RELEASES_URL = f"https://github.com/{UPDATE_REPO}/releases/latest"
# Minimum seconds between automatic checks (24 h).  Manual "Check now"
# from Settings ignores this throttle.
UPDATE_CHECK_INTERVAL_S = 86400
# Network timeout for the version probe.  Kept short: a slow or captive
# network must never delay startup, and a missed check is harmless.
UPDATE_CHECK_TIMEOUT_S = 10


def _parse_version(text):
    """Parse a version string into a comparable tuple of ints.

    Accepts the shapes GitHub tags actually take — ``v1.2.0``, ``1.2.0``,
    ``1.2``, ``v1.2.0-beta2`` — and returns e.g. ``(1, 2, 0)``.  Any
    pre-release suffix is ignored for ordering purposes, which is the
    conservative choice: a user running ``1.2.0-beta2`` will not be nagged
    to "update" to the ``1.2.0`` final, and will be told about ``1.2.1``.

    Returns ``None`` when nothing numeric can be recovered, so callers can
    treat an unparseable tag as "no update" rather than guessing.
    """
    if not text:
        return None
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(text))
    if not m:
        return None
    try:
        return tuple(int(p) for p in m.group(1).split("."))
    except ValueError:
        return None

# ── Sky-map catalog tiers (optional downloads) ─────────────────────────────
# Pinned to the d3-celestial commit our bundled engine + stars.6 came from, so
# downloaded data matches the renderer.  Files land in the user data dir and
# are served (overriding the bundled lean set) by the local sky-map server.
SKYMAP_CATALOG_PIN = "7e720a3de062059d4c5400a379146a601d9010e0"
SKYMAP_CATALOG_BASE = ("https://raw.githubusercontent.com/ofrohn/d3-celestial/"
                       + SKYMAP_CATALOG_PIN + "/data/")
SKYMAP_TIERS = {
    "lean": {
        "label": "Lean", "blurb": "stars ≤ 6, Messier", "bundled": True,
        "stars": "stars.6.json", "dsos": "messier.json", "maglimit": 6, "files": [],
    },
    "extended": {
        "label": "Extended", "blurb": "stars ≤ 8, DSOs ≤ 6  ·  ~7 MB", "bundled": False,
        "stars": "stars.8.json", "dsos": "dsos.6.json", "maglimit": 8,
        "files": ["stars.8.json", "dsos.6.json", "starnames.json", "dsonames.json"],
    },
    "full": {
        "label": "Full", "blurb": "stars ≤ 14, DSOs ≤ 14  ·  ~19 MB", "bundled": False,
        "stars": "stars.14.json", "dsos": "dsos.14.json", "maglimit": 14,
        "files": ["stars.14.json", "dsos.14.json", "starnames.json", "dsonames.json"],
    },
}


def _resource_path(relative):
    """Return an absolute path to a bundled resource.

    Works in three contexts:
      • Dev / ``python AstroPlanner.py`` — resolves relative to this file.
      • PyInstaller one-file bundle — resolves into ``sys._MEIPASS``, the
        temp folder PyInstaller extracts data files into at launch.
      • PyInstaller one-folder bundle — ``sys._MEIPASS`` is still set and
        points at the bundle's internal folder, so the same code works.

    Use this for any file shipped INSIDE the app (logo, icons, default
    catalog seed, etc.).  Do NOT use it for user data — that still goes
    through ``get_data_path()`` / ``LOCALAPPDATA`` / ``~/LightbucketAstroPlanner``.
    """
    base = getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent
    return Path(base) / relative


def _run_skymap_child(url):
    """Sky-map viewer subprocess entry point.

    The main app relaunches itself with ``--skymap-url <url>`` so the
    interactive sky map runs in its own process.  pywebview must own the
    main thread (Cocoa requires it), so a separate process is the only way
    for it to coexist with Tkinter.  If pywebview is unavailable or its
    renderer can't start (e.g. missing WebView2 on Windows), fall back to
    the default browser — the URL is served over localhost either way.
    """
    try:
        import webview
        webview.create_window("Lightbucket Sky Map", url,
                              width=1100, height=750, resizable=True)
        webview.start()
    except Exception:
        # Record why the embedded window couldn't open — a silent fallback is
        # otherwise impossible to diagnose — then open the browser instead.
        try:
            import tempfile
            logp = os.path.join(tempfile.gettempdir(), "lightbucket_skymap.log")
            with open(logp, "w", encoding="utf-8") as fh:
                fh.write("Embedded sky map (pywebview) could not start; "
                         "fell back to the browser.\n\n")
                fh.write(traceback.format_exc())
        except Exception:
            pass
        try:
            webbrowser.open(url)
        except Exception:
            pass


def _macos_should_force_clam():
    """Return True when the app should switch to the ``clam`` ttk theme on macOS.

    The native macOS ``aqua`` theme draws Entry and Combobox fields using
    AppKit, which ignores ``fieldbackground`` overrides and adapts the field
    color to the OS appearance setting. In dark mode, that cooperates with
    our white foreground — fields go dark, white text reads fine. In light
    mode, the field stays white while our explicit ``foreground=#ffffff``
    setting still applies, producing white-on-white text in every dropdown
    and entry. Switching to ``clam`` (a pure-Python renderer) makes ttk
    honor every color override, fixing the bug at the cost of the native
    aqua look.

    Detection runs ``defaults read -g AppleInterfaceStyle``: on macOS this
    prints ``Dark`` in dark mode and exits with status 1 (key not found) in
    light mode — the standard system signal. Returns True when light mode
    is detected, False when dark mode is confirmed.

    If detection fails (timeout, missing binary, unexpected error) we
    return True and force clam anyway — losing the aqua look in dark mode
    is a smaller cost than leaving the white-on-white bug in place for a
    user whose detection happened to fail.

    Always returns False on non-macOS platforms; callers handle Windows
    and Linux separately.
    """
    if platform.system() != "Darwin":
        return False
    try:
        result = subprocess.run(
            ["defaults", "read", "-g", "AppleInterfaceStyle"],
            capture_output=True, text=True, timeout=1.0,
        )
        # "Dark" in stdout => dark mode (keep aqua). Anything else
        # (exit 1, empty stdout, unexpected value) => treat as light mode.
        return "Dark" not in result.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        # Detection failed — fall back to forcing clam (safe default).
        return True


# --- HTTPS CERTIFICATES ---
# Every HTTPS request is verified. The context trusts the operating
# system's certificate store (so corporate/antivirus root certificates
# keep working) PLUS the certifi bundle that ships with the app (so a
# Python build with no CA list of its own — e.g. python.org on macOS —
# still works). Use _urlopen() for every request; never urllib's default.
def _build_ssl_context():
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:   # certifi missing — the system store alone still verifies
        pass
    return ctx


_SSL_CONTEXT = _build_ssl_context()


def _is_cert_error(exc):
    """True if ``exc`` (or the error it wraps) is a certificate failure."""
    reason = getattr(exc, "reason", exc)
    return isinstance(reason, ssl.SSLCertVerificationError) or (
        isinstance(reason, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason))


def _urlopen(url_or_request, timeout, insecure_fallback=False):
    """urllib.request.urlopen with certificate verification.

    ``insecure_fallback=True`` is ONLY for read-only public data where a
    tampered response is harmless (catalog files, DSS pictures): if the
    certificate can't be verified, the request is retried unverified and
    the fact is logged. Never set it for the update check, location lookup
    or anything that decides what the user is told to download or trust."""
    try:
        return urllib.request.urlopen(url_or_request, timeout=timeout, context=_SSL_CONTEXT)
    except (urllib.error.URLError, ssl.SSLError) as exc:
        if not (insecure_fallback and _is_cert_error(exc)):
            raise
        target = getattr(url_or_request, "full_url", url_or_request)
        sys.stderr.write(f"[https] certificate not verified for {target} — "
                         f"retrying unverified (read-only data): {exc!r}\n")
        return urllib.request.urlopen(url_or_request, timeout=timeout,
                                      context=ssl._create_unverified_context())

# --- DARKNESS STANDARD ---
# Sun altitude (degrees) below which the sky counts as dark. Every
# imaging window, dark range, altitude chart, Gantt band and the
# header's Dusk/Dawn use this one value so they always agree.
# −18° = astronomical twilight (true dark for deep-sky imaging).
DARK_SUN_ALT = -18.0

# --- PLANNING DATE ---
# None means "use today".  Set to a datetime.date to plan for a future night.
_PLANNING_DATE = None  # datetime.date | None

def _planning_local_noon():
    """Return a naive local datetime: noon on the active planning date, or
    *now* in live mode (no planning date). Used by all astronomical scan
    functions so they scan from the right night."""
    real_now = datetime.now()
    if _PLANNING_DATE is not None:
        return real_now.replace(year=_PLANNING_DATE.year,
                                month=_PLANNING_DATE.month,
                                day=_PLANNING_DATE.day,
                                hour=12, minute=0, second=0, microsecond=0)
    return real_now


def _utc_offset_hours():
    """Return the local-time UTC offset in fractional hours (e.g. −5.0 for EST)
    in effect on the active planning date (or now, in live mode).

    Using the planning date's own offset — not today's — keeps times right
    when the planned night falls on the other side of a DST change.  Used
    by every function that converts a JD timestamp into a local HH:MM string.
    """
    ref = _planning_local_noon()
    try:
        off = ref.astimezone().utcoffset()
        if off is not None:
            return off.total_seconds() / 3600.0
    except (OverflowError, OSError, ValueError):
        pass
    real_now = datetime.now()
    now_utc  = datetime.now(timezone.utc).replace(tzinfo=None)
    return (real_now - now_utc).total_seconds() / 3600.0


def _jd_local_noon():
    """Return the Julian Date at local noon on the active planning date.

    All nightly scan functions start their 30-hour sweep from noon so that
    the entire dark window (dusk through dawn) falls within the scan range.
    This helper consolidates the 'back up from _jd_now() to noon' arithmetic
    that was previously duplicated in five places.
    """
    plan = _planning_local_noon()
    elapsed_h = (plan.hour - 12) + plan.minute / 60.0 + plan.second / 3600.0
    return _jd_now() - (elapsed_h % 24.0) / 24.0


# --- TOOLTIP HELPER ---
class ToolTip:
    """Lightweight hover tooltip for any tkinter widget."""
    def __init__(self, widget, text):
        self.widget  = widget
        self.text    = text
        self._win    = None
        self.suppress = None     # optional callable: True → don't show right now
        widget.bind("<Enter>",  self._show, add="+")
        widget.bind("<Leave>",  self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _show(self, event=None):
        """Show the tooltip window anchored below the widget."""
        if self._win or (self.suppress and self.suppress()):
            return
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._win = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tk.Label(tw, text=self.text, justify="left",
                 background=DAY_TAB_BG, foreground=DAY_FG,
                 relief="solid", borderwidth=1,
                 font=("Helvetica", 9)).pack(ipadx=6, ipady=3)

    def _hide(self, event=None):
        """Destroy the tooltip window if one is currently shown."""
        if self._win:
            self._win.destroy()
            self._win = None


class ScoreTip:
    """Hover popover for a tonight-score ring: a title line and one bar per
    factor. ``content()`` returns (title, [(label, part 0–1 or None, text)])
    and is called on each hover, so it always reflects the current data."""
    def __init__(self, widget, content, is_night=lambda: False):
        self.widget, self.content, self.is_night = widget, content, is_night
        self._win = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _show(self, event=None):
        if self._win:
            return
        title, lines = self.content()
        x = self.widget.winfo_rootx() + self.widget.winfo_width() + 8
        y = self.widget.winfo_rooty() - 6
        self._win = ScoreTip.popup(self.widget, x, y, title, lines, self.is_night())

    @staticmethod
    def popup(parent, x, y, title, lines, nm):
        """Build the breakdown popup at screen (x, y); returns its Toplevel."""
        bg, edge, tx, mu, track = (("#140000", "#661111", "#ff5555", "#aa2222", "#2a0808") if nm
                                   else ("#0b1520", "#38bdf8", "#e6edf5", "#8ea3b8", "#1c2b3d"))
        tw = tk.Toplevel(parent)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tw.configure(bg=edge)
        inner = tk.Frame(tw, bg=bg)
        inner.pack(padx=1, pady=1)
        tk.Label(inner, text=title, bg=bg, fg=tx, font=("Helvetica", 10, "bold"),
                 anchor="w").pack(fill="x", padx=10, pady=(8, 4))
        for label, part, text in lines:
            row = tk.Frame(inner, bg=bg)
            row.pack(fill="x", padx=10, pady=2)
            tk.Label(row, text=label, bg=bg, fg=mu, width=8, anchor="w",
                     font=("Helvetica", 9)).pack(side="left")
            bar = tk.Canvas(row, width=70, height=6, bg=bg, highlightthickness=0)
            bar.pack(side="left", padx=(0, 8))
            bar.create_rectangle(0, 0, 70, 6, fill=track, outline="")
            if part is not None and part > 0:
                if nm:
                    col = "#ff4040" if part >= 0.8 else "#b04010" if part >= 0.5 else "#661111"
                else:
                    col = "#4ade80" if part >= 0.8 else "#fbbf24" if part >= 0.5 else "#f87171"
                bar.create_rectangle(0, 0, max(2, 70 * part), 6, fill=col, outline="")
            tk.Label(row, text=text, bg=bg, fg=tx, anchor="w",
                     font=("Helvetica", 9)).pack(side="left")
        tk.Frame(inner, bg=bg, height=6).pack()
        return tw

    def _hide(self, event=None):
        if self._win:
            self._win.destroy()
            self._win = None


# ═══════════════════════════════════════════════════════════════════════
# ROTATOR TAPE (position-angle control)
# ═══════════════════════════════════════════════════════════════════════
# ── Schedule timeline (Rig Lanes) — pure helpers, no Tk ──────────────
# Times are "continuous hours": local clock hours that keep counting past
# midnight (01:30 → 25.5) so a night is one increasing range.

SCHEDULE_ORDERS = (("transit", "Transit"), ("sets", "Sets first"), ("plan", "Plan order"))


def _fmt_hm(h):
    """Continuous hours → 'HH:MM', rounded to the nearest minute."""
    m = int(round(h * 60.0)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _norm_h(h, ax_start):
    """Clock hours → continuous hours on a night axis starting at ax_start."""
    return h if h >= ax_start - 0.01 else h + 24.0


def lane_rows(spans):
    """Stack (key, start, end) spans into the fewest sub-rows so that no two
    spans in a row overlap. Returns ({key: row}, n_rows). Greedy by start
    time, which is optimal for intervals; touching spans share a row."""
    rows_end, out = [], {}
    for key, st, en in sorted(spans, key=lambda t: (t[1], t[2])):
        for r, end in enumerate(rows_end):
            if st >= end - 1e-6:
                rows_end[r] = en
                out[key] = r
                break
        else:
            out[key] = len(rows_end)
            rows_end.append(en)
    return out, max(len(rows_end), 1)


def overlap_info(spans):
    """For (start, end) spans: (number of overlapping pairs, merged ranges
    where two or more spans are booked at once)."""
    iv = sorted((a, b) for a, b in spans if b > a)
    pairs = 0
    for i in range(len(iv)):
        for j in range(i + 1, len(iv)):
            if iv[j][0] >= iv[i][1] - 1e-6:
                break
            pairs += 1
    events = sorted([(a, 1) for a, _ in iv] + [(b, -1) for _, b in iv])
    depth, start, clash = 0, None, []
    for t, d in events:
        depth += d
        if depth >= 2 and start is None:
            start = t
        elif depth < 2 and start is not None:
            if t - start > 1e-6:
                clash.append((start, t))
            start = None
    return pairs, clash


def _free_gaps(busy, lo, hi):
    """Free (start, end) gaps inside [lo, hi] around the busy spans."""
    gaps, cur = [], lo
    for a, b in sorted(busy):
        if b <= cur:
            continue
        if a >= hi:
            break
        if a > cur:
            gaps.append((cur, min(a, hi)))
        cur = max(cur, b)
    if cur < hi:
        gaps.append((cur, hi))
    return gaps


CLOUD_API = "https://api.open-meteo.com/v1/forecast"
CLOUD_TTL_S, CLOUD_FAIL_TTL_S = 3600, 600
CLEAR_MAX_PCT = 25              # an hour at or under this much cloud counts as clear


def cloud_url(lat, lon, start_date, end_date):
    """Open-Meteo request for hourly cloud cover (UTC unix times)."""
    q = urllib.parse.urlencode({
        "latitude": f"{float(lat):.4f}", "longitude": f"{float(lon):.4f}",
        "hourly": "cloud_cover,cloud_cover_low,cloud_cover_mid,cloud_cover_high",
        "timeformat": "unixtime", "timezone": "GMT",
        "start_date": start_date, "end_date": end_date})
    return f"{CLOUD_API}?{q}"


def parse_clouds(js):
    """Open-Meteo JSON → [(unix, total, low, mid, high)], skipping hours
    with no total. Raises ValueError on an error reply."""
    if not isinstance(js, dict) or js.get("error"):
        raise ValueError((js or {}).get("reason") or "bad reply")
    h = js.get("hourly") or {}
    t = h.get("time") or []
    cols = [h.get(k) or [None] * len(t) for k in
            ("cloud_cover", "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high")]
    out = []
    for i, ts in enumerate(t):
        tot = cols[0][i] if i < len(cols[0]) else None
        if ts is None or tot is None:
            continue
        out.append((int(ts), float(tot)) + tuple(
            (float(c[i]) if i < len(c) and c[i] is not None else None) for c in cols[1:]))
    return out


def clear_stretch(hours, lo, hi, limit=CLEAR_MAX_PCT):
    """Longest run of whole hours (start_h, total%) at or under ``limit``
    inside [lo, hi], as (start, end) — or None (no clear hour)."""
    best, cur = None, None
    for h0, tot in sorted(hours):
        a, b = max(h0, lo), min(h0 + 1.0, hi)
        if b <= a:
            continue
        if tot <= limit:
            cur = (cur[0], b) if cur and abs(cur[1] - a) < 1e-6 else (a, b)
            if best is None or cur[1] - cur[0] > best[1] - best[0] + 1e-9:
                best = cur
        else:
            cur = None
    return best


DROP_STEP_H = 5.0 / 60.0       # drops snap to 5 minutes
DROP_MIN_GAP_H = 0.25          # a gap shorter than this can't take a drop
SUGGEST_MIN_GAP_H = 0.75       # gaps this long get suggestion chips


def _snap_into(start, dur, lo, hi, step=DROP_STEP_H):
    """Snap ``start`` to the step grid, keeping [start, start+dur] inside
    [lo, hi] (falls back to the edge itself when no grid point fits)."""
    s_ = round(start / step) * step
    if s_ < lo - 1e-9:
        s_ = math.ceil(lo / step - 1e-9) * step
    if s_ + dur > hi + 1e-9:
        s_ = math.floor((hi - dur) / step + 1e-9) * step
    if s_ < lo - 1e-9 or s_ + dur > hi + 1e-9:
        s_ = lo
    return s_


def plan_drop(cursor_h, ws, we, busy, default_h, free=False):
    """Where a dragged target lands on a lane (continuous hours).

    ``ws``/``we``: the target's window; ``busy``: the lane's booked spans.
    Snap mode (default): the free gap inside the window under the cursor —
    else the nearest — sized min(default_h, gap), centered on the cursor,
    5-minute steps. ``free``: full default hours (cut to the window) where
    the cursor is; overlaps allowed. Returns dict(start, dur, gap, short,
    overlap) or None when the window has no gap of DROP_MIN_GAP_H."""
    if ws is None or we is None or we - ws < DROP_MIN_GAP_H:
        return None
    if free:
        dur = min(default_h, we - ws)
        st = _snap_into(cursor_h - dur / 2.0, dur, ws, we)
        ov = any(a < st + dur - 1e-6 and st < b - 1e-6 for a, b in busy)
        return {"start": st, "dur": dur, "gap": None, "short": dur < default_h - 1e-6,
                "overlap": ov}
    gaps = [g for g in _free_gaps([(max(a, ws), min(b, we)) for a, b in busy if b > ws and a < we],
                                  ws, we) if g[1] - g[0] >= DROP_MIN_GAP_H - 1e-9]
    if not gaps:
        return None
    dist = lambda g: 0.0 if g[0] <= cursor_h <= g[1] else min(abs(cursor_h - g[0]), abs(cursor_h - g[1]))
    a, b = min(gaps, key=dist)
    dur = min(default_h, b - a)
    st = _snap_into(cursor_h - dur / 2.0, dur, a, b)
    dur = min(dur, b - st)
    return {"start": st, "dur": dur, "gap": (a, b), "short": dur < default_h - 1e-6,
            "overlap": False}


def gap_fill(gap, ws, we, default_h):
    """(start, dur) to fill ``gap`` with a target whose window is ws–we:
    from the later of the two starts, as long as both allow (capped at
    default_h), snapped to 5 minutes; None when under DROP_MIN_GAP_H."""
    lo, hi = max(gap[0], ws), min(gap[1], we)
    if hi - lo < DROP_MIN_GAP_H - 1e-9:
        return None
    st = math.ceil(lo / DROP_STEP_H - 1e-9) * DROP_STEP_H
    if st > hi - DROP_MIN_GAP_H + 1e-9:
        st = lo
    dur = min(default_h, hi - st)
    return st, dur


def auto_schedule(blocks, order="transit"):
    """Pack one rig's targets into the night — a camera shoots one at a time.

    ``blocks``: dicts with key, ws/we (the target's window), dur, transit
    (or None) and idx (plan order), in continuous hours. Targets are taken
    in the chosen order — transit time, earliest window end ("sets first")
    or plan order — and each goes in the earliest free slot inside its own
    window. If everything fitted, each block then slides toward its transit
    as far as its window and neighbors allow (only when nothing is left
    over, so the free time isn't fragmented).

    Returns (placed {key: start}, wont_fit [{key, need, free, at}]) where
    free/at are the longest gap still open in that target's window."""
    if order == "sets":
        sort_key = lambda b: (b["we"], b["ws"], b["idx"])
    elif order == "plan":
        sort_key = lambda b: b["idx"]
    else:
        sort_key = lambda b: (b["transit"] if b.get("transit") is not None
                              else (b["ws"] + b["we"]) / 2.0, b["idx"])
    busy, placed, wont = [], {}, []
    for b in sorted(blocks, key=sort_key):
        slot = next((a for a, z in _free_gaps(busy, b["ws"], b["we"])
                     if z - a >= b["dur"] - 1e-6), None)
        if slot is None:
            wont.append(b)
            continue
        placed[b["key"]] = slot
        busy.append((slot, slot + b["dur"]))
    by_key = {b["key"]: b for b in blocks}
    if not wont:
        # Sweep back and forth: a block hemmed in by its neighbor can move
        # once that neighbor has, so repeat until nothing shifts.
        seq = sorted(placed, key=placed.get)
        for sweep in range(12):
            moved = False
            order_i = range(len(seq) - 1, -1, -1) if sweep % 2 == 0 else range(len(seq))
            for i in order_i:
                k, b = seq[i], by_key[seq[i]]
                if b.get("transit") is None:
                    continue
                lo = b["ws"]
                if i > 0:
                    lo = max(lo, placed[seq[i - 1]] + by_key[seq[i - 1]]["dur"])
                hi = b["we"] - b["dur"]
                if i + 1 < len(seq):
                    hi = min(hi, placed[seq[i + 1]] - b["dur"])
                if lo <= hi + 1e-9:
                    new = min(max(b["transit"] - b["dur"] / 2.0, lo), hi)
                    if abs(new - placed[k]) > 1e-9:
                        placed[k], moved = new, True
            if not moved:
                break
    out = []
    for b in wont:
        gaps = _free_gaps(busy, b["ws"], b["we"])
        best = max(gaps, key=lambda g: g[1] - g[0], default=None)
        out.append({"key": b["key"], "need": b["dur"],
                    "free": (best[1] - best[0]) if best else 0.0,
                    "at": best[0] if best else None})
    return placed, out


def _round_rect_points(x1, y1, x2, y2, r):
    """Points for a rounded rectangle — draw with create_polygon(smooth=True)."""
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y1 + r, x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2,
            x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r,
            x1, y1 + r, x1, y1]


def ellipse_points(cx, cy, major_px, minor_px, pos_ang, n=48):
    """Polygon points for a target outline on a North-up / East-left canvas,
    major axis at catalog position angle ``pos_ang`` (degrees from North
    through East). Tk ovals can't rotate, so draw this with
    create_polygon(..., smooth=True). No angle → major axis level (E–W)."""
    pa = math.radians(90.0 if pos_ang is None else float(pos_ang))
    ux, uy = -math.sin(pa), -math.cos(pa)          # along the major axis
    vx, vy = math.cos(pa), -math.sin(pa)           # along the minor axis
    a, b = major_px / 2.0, minor_px / 2.0
    pts = []
    for k in range(n):
        t = 2 * math.pi * k / n
        ca, sb = a * math.cos(t), b * math.sin(t)
        pts += [cx + ca * ux + sb * vx, cy + ca * uy + sb * vy]
    return pts


def match_sensor_pa(target_pa, sensor_w, sensor_h):
    """Sensor PA (NINA convention, 0–180) that lines the sensor's LONG side
    up with an object's major axis at catalog position angle ``target_pa``.
    At sensor PA 0 the long side of a landscape sensor runs East–West
    (direction PA 90), so the long side follows the axis at PA − 90."""
    if target_pa is None:
        return None
    if (sensor_w or 0) >= (sensor_h or 0):
        return (float(target_pa) + 90.0) % 180.0
    return float(target_pa) % 180.0


class PaTape(tk.Frame):
    """Rotator tape: a degree scale that slides under a fixed pointer (like
    a camera rotator's scale), an editable PA field, and preset chips.

    ``on_change(pa)`` is called with the new sky PA (0–360, NINA
    convention) whenever the user changes it; ``set_value`` updates the
    display without calling back. ``is_night()`` picks the palette.
    """
    PX_PER_DEG = 6.0
    DAY = {"bg": "#0d1826", "tape": "#13202f", "tick": "#2e4a63", "major": "#7eb8d4",
           "text": "#8ea3b8", "ptr": "#38bdf8", "field_bg": "#0a131f", "field_fg": "#e6edf5",
           "chip_bg": "#132235", "chip_fg": "#cbd5e1", "match": "#fbbf24"}
    NIGHT = {"bg": "#0b0000", "tape": "#1a0000", "tick": "#4a0f0a", "major": "#992211",
             "text": "#882222", "ptr": "#cc2200", "field_bg": "#1a0000", "field_fg": "#cc0000",
             "chip_bg": "#200000", "chip_fg": "#993300", "match": "#aa4400"}

    def __init__(self, parent, on_change, is_night=lambda: False, value=0.0):
        super().__init__(parent)
        self._on_change = on_change
        self._is_night = is_night
        self._value = float(value) % 360.0
        self._match = None            # (sensor_pa, label) or None
        self._drag_x = None

        top = tk.Frame(self)
        top.pack(fill="x")
        self._cv = tk.Canvas(top, height=40, highlightthickness=1, cursor="sb_h_double_arrow",
                             takefocus=1)
        self._cv.pack(side="left", fill="x", expand=True)
        self._var = tk.StringVar(value=f"{self._value:.1f}")
        self._lbl = tk.Label(top, text="PA", font=("Helvetica", 9))
        self._lbl.pack(side="left", padx=(8, 3))
        self._entry = tk.Entry(top, textvariable=self._var, width=6, justify="right",
                               font=("Courier", 12, "bold"), relief="flat", highlightthickness=1)
        self._entry.pack(side="left")
        self._deg = tk.Label(top, text="°", font=("Helvetica", 11))
        self._deg.pack(side="left", padx=(1, 0))

        self._chips = tk.Frame(self)
        self._chips.pack(fill="x", pady=(6, 0))

        self._cv.bind("<Configure>", lambda e: self.redraw())
        self._cv.bind("<ButtonPress-1>", self._press)
        self._cv.bind("<B1-Motion>", self._drag)
        self._cv.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag_x", None))
        self._cv.bind("<MouseWheel>", self._wheel)
        self._cv.bind("<Button-4>", lambda e: self._nudge(-1 if not (e.state & 1) else -0.1))
        self._cv.bind("<Button-5>", lambda e: self._nudge(1 if not (e.state & 1) else 0.1))
        for w in (self._cv, self._entry):
            w.bind("<Left>",  lambda e: (self._nudge(-0.1 if e.state & 1 else -1), "break")[1])
            w.bind("<Right>", lambda e: (self._nudge(0.1 if e.state & 1 else 1), "break")[1])
        self._entry.bind("<Return>", self._typed)
        self._entry.bind("<FocusOut>", self._typed)
        self._build_chips()
        self.redraw()

    # ── public ───────────────────────────────────────────────────────
    def set_value(self, pa):
        self._value = float(pa) % 360.0
        if self.focus_get() is not self._entry:
            self._var.set(f"{self._value:.1f}")
        self.redraw()

    def value(self):
        return self._value

    def set_match(self, sensor_pa, label, note=None):
        """Show the "Match <label>" chip, or with ``sensor_pa=None`` hide it
        and show ``note`` (why there's nothing to match) in its place."""
        self._match = None if sensor_pa is None else (float(sensor_pa) % 360.0, label)
        self._match_note = None if sensor_pa is not None else note
        self._build_chips()
        self.redraw()

    # ── internals ────────────────────────────────────────────────────
    def _set(self, pa):
        self.set_value(pa)
        self._var.set(f"{self._value:.1f}")
        self._on_change(self._value)

    def _nudge(self, d):
        self._set(self._value + d)

    def _press(self, e):
        self._cv.focus_set()
        self._drag_x = e.x

    def _drag(self, e):
        if self._drag_x is None:
            return
        dx = e.x - self._drag_x
        self._drag_x = e.x
        fine = 0.1 if (e.state & 1) else 1.0          # Shift = fine
        self._set(self._value - dx / self.PX_PER_DEG * fine)

    def _wheel(self, e):
        step = 0.1 if (e.state & 1) else 1.0
        self._nudge(-step if e.delta > 0 else step)

    def _typed(self, _e=None):
        try:
            self._set(float(self._var.get().replace("°", "").strip()))
        except ValueError:
            self._var.set(f"{self._value:.1f}")

    def _build_chips(self):
        for w in self._chips.winfo_children():
            w.destroy()
        p = self.NIGHT if self._is_night() else self.DAY
        items = []
        if self._match:
            items.append((f"Match {self._match[1]} · {self._match[0]:.0f}°", self._match[0], True))
        elif getattr(self, "_match_note", None):
            tk.Label(self._chips, text=self._match_note, font=("Helvetica", 9, "italic"),
                     bg=p["chip_bg"], fg=p["text"], padx=9, pady=3).pack(side="left", padx=(0, 6))
        items += [("0°", 0.0, False), ("90°", 90.0, False), ("Flip 180°", None, False)]
        for text, val, accent in items:
            lbl = tk.Label(self._chips, text=text, font=("Helvetica", 9, "bold" if accent else "normal"),
                           bg=p["chip_bg"], fg=p["match"] if accent else p["chip_fg"],
                           padx=9, pady=3, cursor="hand2")
            lbl.pack(side="left", padx=(0, 6))
            lbl.bind("<Button-1>", lambda e, v=val: self._set(self._value + 180.0 if v is None else v))
        self._chip_hint = tk.Label(self._chips, text="drag or scroll the tape · Shift = fine",
                                   font=("Helvetica", 8), fg=p["text"], bg=p["bg"])
        self._chip_hint.pack(side="left", padx=(4, 0))

    def redraw(self):
        p = self.NIGHT if self._is_night() else self.DAY
        for w in (self, self._chips, self._cv.master):
            w.configure(bg=p["bg"])
        for w in (self._lbl, self._deg):
            w.configure(bg=p["bg"], fg=p["text"])
        self._entry.configure(bg=p["field_bg"], fg=p["field_fg"], insertbackground=p["field_fg"],
                              highlightbackground=p["ptr"], highlightcolor=p["ptr"])
        if getattr(self, "_chip_hint", None) is not None:
            self._chip_hint.configure(bg=p["bg"], fg=p["text"])
        cv = self._cv
        cv.configure(bg=p["tape"], highlightbackground=p["tick"])
        cv.delete("all")
        w = max(cv.winfo_width(), 60)
        mid = w / 2.0
        half_span = w / self.PX_PER_DEG / 2.0 + 1
        a = math.floor(self._value - half_span)
        while a <= self._value + half_span:
            x = mid + (a - self._value) * self.PX_PER_DEG
            aa = a % 360
            if aa % 15 == 0:
                cv.create_line(x, 0, x, 18, fill=p["major"])
                cv.create_text(x, 30, text=str(int(aa)), fill=p["text"], font=("Courier", 9))
            elif aa % 5 == 0:
                cv.create_line(x, 0, x, 10, fill=p["tick"])
            else:
                cv.create_line(x, 0, x, 5, fill=p["tick"])
            a += 1
        if self._match:
            m = self._match[0]
            for cand in (m - 360, m, m + 360, m + 180 - 360, m + 180, m + 180 + 360):
                x = mid + (cand - self._value) * self.PX_PER_DEG
                if 0 <= x <= w:
                    cv.create_oval(x - 3.5, 2.5, x + 3.5, 9.5, fill=p["match"], outline="")
        cv.create_polygon(mid - 7, 0, mid + 7, 0, mid, 10, fill=p["ptr"], outline="")
        cv.create_line(mid, 0, mid, 40, fill=p["ptr"], width=2)


# ═══════════════════════════════════════════════════════════════════════
# THEME PALETTE
# ═══════════════════════════════════════════════════════════════════════
# Centralizing every color literal here makes palette tweaks a one-line
# change.  DAY_* values match the dark-navy startup theme; NIGHT_* values
# are the red preserve-dark-adaptation overlay.  ACCENT_* colors are
# shared across both themes (they're only used in backgrounds/borders
# that night-mode overrides anyway).
#
# Any new UI code should pull its colors from here rather than hard-code
# hex strings inline.

# Tooltip palette (ToolTip).
DAY_TAB_BG        = "#1e2d3e"   # tab/header dark navy
DAY_FG            = "#ffffff"   # primary foreground text

# Filter color map — (background, foreground) per filter name. The one
# palette for filters everywhere: plan-card badges and the Filter Library's
# member rows. Look names up with filter_colors(), which also handles case,
# bandwidth suffixes ("Ha 7nm") and long names ("Hydrogen Red").
FILTER_BADGE_COLORS = {
    # Narrowband
    "Ha":               ("#3a2040", "#ce93d8"),
    "H-alpha":          ("#3a2040", "#ce93d8"),
    "Halpha":           ("#3a2040", "#ce93d8"),
    "H-a":              ("#3a2040", "#ce93d8"),
    "O3":               ("#1e2a3a", "#64b5f6"),
    "OIII":             ("#1e2a3a", "#64b5f6"),
    "O-III":            ("#1e2a3a", "#64b5f6"),
    "S2":               ("#2a3520", "#8bc34a"),
    "SII":              ("#2a3520", "#8bc34a"),
    "S-II":             ("#2a3520", "#8bc34a"),
    "Hb":               ("#1e2a3a", "#81d4fa"),
    "H-beta":           ("#1e2a3a", "#81d4fa"),
    "Hbeta":            ("#1e2a3a", "#81d4fa"),
    "H-b":              ("#1e2a3a", "#81d4fa"),
    # LRGB — short and long names
    "L":                ("#222830", "#aabbcc"),
    "Lum":              ("#222830", "#aabbcc"),
    "Luminance":        ("#222830", "#aabbcc"),
    "R":                ("#301818", "#ff6b6b"),
    "Red":              ("#301818", "#ff6b6b"),
    "G":                ("#183018", "#66d966"),
    "Green":            ("#183018", "#66d966"),
    "Grn":              ("#183018", "#66d966"),
    "B":                ("#181830", "#6b9bff"),
    "Blue":             ("#181830", "#6b9bff"),
    "Blu":              ("#181830", "#6b9bff"),
    # Filter-mode strings (single-filter entries)
    "Mono Lum":         ("#222830", "#aabbcc"),
    "LRGB":             ("#222830", "#aabbcc"),
}
_FILTER_COLORS_LOWER = {k.lower(): v for k, v in FILTER_BADGE_COLORS.items()}
_FILTER_COLOR_DEFAULT = ("#222830", "#aabbcc")
_FILTER_COLOR_NARROWBAND = ("#3a2040", "#ce93d8")


def filter_colors(name, ftype=None):
    """Return the (background, foreground) color pair for a filter name,
    or (None, None) for an empty/placeholder name.

    Exact and case-insensitive matches come first, then a narrowband
    keyword inside a longer name ("Ha 7nm"), then color words, then a
    generic tint — narrowband-violet when ``ftype == "narrowband"``,
    otherwise gray."""
    if not name or name == "—":
        return None, None
    hit = FILTER_BADGE_COLORS.get(name) or _FILTER_COLORS_LOWER.get(name.strip().lower())
    if hit:
        return hit
    low = name.strip().lower()
    for key in ("Ha", "O3", "S2", "Hb"):
        if key.lower() in low:
            return FILTER_BADGE_COLORS[key]
    if "red" in low:
        return FILTER_BADGE_COLORS["R"]
    if "green" in low or "grn" in low:
        return FILTER_BADGE_COLORS["G"]
    if "blue" in low or "blu" in low:
        return FILTER_BADGE_COLORS["B"]
    if "lum" in low:
        return FILTER_BADGE_COLORS["L"]
    if "narrow" in low or ftype == "narrowband":
        return _FILTER_COLOR_NARROWBAND
    return _FILTER_COLOR_DEFAULT


# ═══════════════════════════════════════════════════════════════════════
# CONSTANTS & DATA
# ═══════════════════════════════════════════════════════════════════════
C_VALUE = 10
NGC_URL = "https://raw.githubusercontent.com/mattiaverga/OpenNGC/master/database_files/NGC.csv"
ADDENDUM_URL = "https://raw.githubusercontent.com/mattiaverga/OpenNGC/master/database_files/addendum.csv"
MESSIER_XREF_URL = "http://www.messier.seds.org/m-cross.html"

# Filename of the bundled Sharpless catalog (313 H II regions, derived from
# VizieR VII/20 with B1900→J2000 precession applied).  Shipped as a data
# file next to AstroPlanner.py and loaded at startup via _resource_path().
SHARPLESS_CATALOG_FILE = "sharpless_catalog.csv"

# Caldwell cross-reference table — maps each Caldwell number to its NGC/IC
# designation as published by Patrick Moore in Sky & Telescope, Dec 1995.
# The 4 Caldwell objects that are NOT in NGC/IC (C9 Cave/Sh2-155, C14 Double
# Cluster, C41 Hyades, C99 Coalsack) are omitted here — they're supplied by
# OpenNGC's addendum.csv where they live as Name="C009", "C014", "C041", "C099".
# At load time we inject "Cnn" into the Common names field of the matching
# NGC/IC row, so the existing alias system picks up Caldwell-number searches
# the same way it handles Messier numbers.
CALDWELL_TABLE = [
    (  1, "NGC 188"),   (  2, "NGC 40"),    (  3, "NGC 4236"), (  4, "NGC 7023"),
    (  5, "IC 342"),    (  6, "NGC 6543"),  (  7, "NGC 2403"), (  8, "NGC 559"),
    ( 10, "NGC 663"),   ( 11, "NGC 7635"),  ( 12, "NGC 6946"), ( 13, "NGC 457"),
    ( 15, "NGC 6826"),  ( 16, "NGC 7243"),  ( 17, "NGC 147"),  ( 18, "NGC 185"),
    ( 19, "IC 5146"),   ( 20, "NGC 7000"),  ( 21, "NGC 4449"), ( 22, "NGC 7662"),
    ( 23, "NGC 891"),   ( 24, "NGC 1275"),  ( 25, "NGC 2419"), ( 26, "NGC 4244"),
    ( 27, "NGC 6888"),  ( 28, "NGC 752"),   ( 29, "NGC 5005"), ( 30, "NGC 7331"),
    ( 31, "IC 405"),    ( 32, "NGC 4631"),  ( 33, "NGC 6992"), ( 34, "NGC 6960"),
    ( 35, "NGC 4889"),  ( 36, "NGC 4559"),  ( 37, "NGC 6885"), ( 38, "NGC 4565"),
    ( 39, "NGC 2392"),  ( 40, "NGC 3626"),  ( 42, "NGC 7006"), ( 43, "NGC 7814"),
    ( 44, "NGC 7479"),  ( 45, "NGC 5248"),  ( 46, "NGC 2261"), ( 47, "NGC 6934"),
    ( 48, "NGC 2775"),  ( 49, "NGC 2237"),  ( 50, "NGC 2244"), ( 51, "IC 1613"),
    ( 52, "NGC 4697"),  ( 53, "NGC 3115"),  ( 54, "NGC 2506"), ( 55, "NGC 7009"),
    ( 56, "NGC 246"),   ( 57, "NGC 6822"),  ( 58, "NGC 2360"), ( 59, "NGC 3242"),
    ( 60, "NGC 4038"),  ( 61, "NGC 4039"),  ( 62, "NGC 247"),  ( 63, "NGC 7293"),
    ( 64, "NGC 2362"),  ( 65, "NGC 253"),   ( 66, "NGC 5694"), ( 67, "NGC 1097"),
    ( 68, "NGC 6729"),  ( 69, "NGC 6302"),  ( 70, "NGC 300"),  ( 71, "NGC 2477"),
    ( 72, "NGC 55"),    ( 73, "NGC 1851"),  ( 74, "NGC 3132"), ( 75, "NGC 6124"),
    ( 76, "NGC 6231"),  ( 77, "NGC 5128"),  ( 78, "NGC 6541"), ( 79, "NGC 3201"),
    ( 80, "NGC 5139"),  ( 81, "NGC 6352"),  ( 82, "NGC 6193"), ( 83, "NGC 4945"),
    ( 84, "NGC 5286"),  ( 85, "IC 2391"),   ( 86, "NGC 6397"), ( 87, "NGC 1261"),
    ( 88, "NGC 5823"),  ( 89, "NGC 6087"),  ( 90, "NGC 2867"), ( 91, "NGC 3532"),
    ( 92, "NGC 3372"),  ( 93, "NGC 6752"),  ( 94, "NGC 4755"), ( 95, "NGC 6025"),
    ( 96, "NGC 2516"),  ( 97, "NGC 3766"),  ( 98, "NGC 4609"), (100, "IC 2944"),
    (101, "NGC 6744"),  (102, "IC 2602"),   (103, "NGC 2070"), (104, "NGC 362"),
    (105, "NGC 4833"),  (106, "NGC 104"),   (107, "NGC 6101"), (108, "NGC 4372"),
    (109, "NGC 3195"),
]

BORTLE_FACTORS = {
    "1 (Excellent)": {"mono": 1.0, "color": 0.33},
    "2 (Typical Truly Dark)": {"mono": 1.5, "color": 0.5},
    "3 (Rural)": {"mono": 2.5, "color": 0.8},
    "4 (Rural/Suburban)": {"mono": 4.5, "color": 1.5},
    "5 (Suburban)": {"mono": 8.0, "color": 2.7},
    "6 (Bright Suburban)": {"mono": 15.0, "color": 5.0},
    "7 (Suburban/Urban)": {"mono": 25.0, "color": 8.3},
    "8 (City)": {"mono": 45.0, "color": 15.0},
    "9 (Inner-City)": {"mono": 80.0, "color": 26.0}
}

# Seasonal recommendations mapping
SEASONAL_TARGETS = {
    "Winter": ["M42", "M45", "NGC 2244", "M1", "IC 434", "NGC 2024", "M35", "NGC 2264", "M78", "NGC 1499",
               # Caldwell + Sharpless additions
               "C41", "C46", "Sh2-240", "Sh2-264", "Sh2-308"],
    "Spring": ["M81", "M82", "M51", "M101", "M63", "M104", "M64", "NGC 4565", "M87", "NGC 4631",
               # Caldwell + Sharpless additions (Sharpless is sparse in spring — Milky Way out of frame)
               "C53", "C77", "C7"],
    "Summer": ["M8", "M20", "M16", "M17", "M27", "M57", "NGC 6960", "NGC 7000", "IC 1396", "M31",
               # Caldwell + Sharpless additions
               "C27", "C33", "Sh2-101", "Sh2-129"],
    "Autumn": ["M31", "M33", "NGC 7293", "NGC 253", "M52", "NGC 7331", "NGC 891", "M74", "NGC 7635", "NGC 281",
               # Caldwell + Sharpless additions
               "C22", "C9", "Sh2-155", "Sh2-157"]
}

# NGC type → human-readable category
NGC_TYPE_CATEGORIES = {
    "G":   "Galaxy", "GG": "Galaxy", "IG": "Galaxy", "S0": "Galaxy",
    "Sa":  "Galaxy", "Sb": "Galaxy", "Sc": "Galaxy", "Sd": "Galaxy",
    "SBa": "Galaxy", "SBb": "Galaxy", "SBc": "Galaxy", "SBd": "Galaxy",
    "E":   "Galaxy", "E-S0": "Galaxy", "S": "Galaxy",
    "GPair": "Galaxy", "GTrpl": "Galaxy", "GGroup": "Galaxy",
    "OC":  "Open Cluster", "OCl": "Open Cluster",
    "GC":  "Globular Cluster", "GCl": "Globular Cluster",
    "EN":  "Nebula", "RN": "Nebula", "RfN": "Nebula", "PN": "Planetary Nebula",
    "SNR": "Nebula", "HII": "Nebula", "EmN": "Nebula", "EN+RN": "Nebula",
    "DrkN": "Nebula", "Neb": "Nebula",
    # "Cl+N" and "C+N" mean "Star cluster + Nebula" in OpenNGC.
    # These are nebula complexes with embedded clusters (e.g. Orion Nebula/M42,
    # Eagle Nebula/M16, Lagoon Nebula/M8). Map to Nebula, not Open Cluster.
    "Cl+N": "Nebula", "C+N": "Nebula",
    "Ast": "Asterism", "Star": "Star", "D*": "Star",
    # OpenNGC entries that turned out to be stars, not deep-sky objects.
    "*": "Star", "**": "Star", "Nova": "Star", "*Ass": "Asterism",
}

# Focal reducer / Barlow factors offered everywhere a rig is edited.
REDUCTION_CHOICES = ["0.63×", "0.67×", "0.70×", "0.75×", "0.80×",
                     "1.0×", "1.5×", "2.0×", "2.5×", "3.0×"]

OBJECT_TYPE_FILTERS = ["All Types", "Galaxy", "Nebula", "Planetary Nebula", "Open Cluster", "Globular Cluster"]

# Hard cap on how many target cards the Plan tab's browsing grid ever builds
# in one pass. Each card does real per-target work (altitude sparkline,
# imaging-window calc, moon separation) plus several Tk widgets, so building
# thousands of them synchronously on the main thread (e.g. "🔭 All" mode with
# no Type/Magnitude filter, ~13,000 catalog candidates) is what actually
# freezes the UI — the scan itself is already backgrounded and isn't the
# bottleneck. Results are pre-sorted by tonight's altitude descending, so the
# cap keeps the best-placed/most relevant subset; search still reaches any
# target regardless of the cap.
GRID_CARD_CAP = 150

# Fixed palette used to color-code Tonight's Plan cards by rig (scope+camera
# pairing). Assigned on first sight of each distinct pairing, in order, and
# kept stable for the rest of the session (see AstroApp._get_rig_accent_color)
# rather than recomputed fresh on every refresh, so a rig's color doesn't
# shift around as targets are added/removed from the plan.
RIG_ACCENT_COLORS = [
    "#38bdf8",  # blue
    "#c084fc",  # purple
    "#34d399",  # green
    "#f59e0b",  # amber
    "#f472b6",  # pink
    "#2dd4bf",  # teal
    "#fb7185",  # rose
    "#a3e635",  # lime
]

# Built-in Messier catalog used as offline fallback when NGC download fails.
# Columns: (name, type, RA h:m:s, Dec ±d:m:s, majax', minax', Vmag, SurfBr, common_names)
# Types must match NGC_TYPE_CATEGORIES keys: E, Sa/Sb/Sc, S0, IG, OC, GC, EN, RN, PN, SNR, D*, Ast
# Position angles (degrees, N through E) of the elongated Messier objects,
# from OpenNGC's PosAng column. Fills in the angle when the catalog file has
# none — the built-in fallback list, or a file from an older version — so the
# rotator tape's "Match" chip still works for these targets.
MESSIER_POSANG = {
    24: 90, 31: 35, 32: 170, 33: 23, 49: 156, 51: 163, 58: 90, 59: 165, 60: 105,
    61: 20, 63: 103, 64: 114, 65: 173, 66: 168, 74: 87, 77: 12, 81: 157, 82: 66,
    83: 45, 84: 133, 85: 12, 86: 128, 87: 153, 88: 138, 89: 150, 90: 22, 91: 150,
    94: 105, 95: 11, 96: 5, 98: 152, 99: 23, 100: 108, 101: 28, 104: 90, 105: 71,
    106: 150, 108: 79, 109: 78, 110: 170,
}


def _messier_number(common):
    """Messier number named in a "Common names" field ("…; M31"), or None."""
    m = re.search(r'(?:^|[;,]\s*)M\s?(\d{1,3})\b', common or "")
    return int(m.group(1)) if m else None


_FALLBACK_CATALOG = [
    ("NGC 1952",  "SNR", "05:34:32", "+22:01:00",  7.0,  5.0,   8.4,  "",    "M1; Crab Nebula"),
    ("NGC 7089",  "GC",  "21:33:27", "-00:49:23",  16.0, 16.0,  6.5,  "",    "M2"),
    ("NGC 5272",  "GC",  "13:42:11", "+28:22:38",  18.0, 18.0,  6.2,  "",    "M3"),
    ("NGC 6121",  "GC",  "16:23:35", "-26:31:32",  26.0, 26.0,  5.6,  "",    "M4"),
    ("NGC 5904",  "GC",  "15:18:34", "+02:04:58",  23.0, 23.0,  5.6,  "",    "M5"),
    ("NGC 6405",  "OC",  "17:40:20", "-32:15:12",  25.0, 25.0,  4.2,  "",    "M6; Butterfly Cluster"),
    ("NGC 6475",  "OC",  "17:53:51", "-34:47:34",  80.0, 80.0,  3.3,  "",    "M7; Ptolemy Cluster"),
    ("NGC 6523",  "EN",  "18:03:37", "-24:23:12",  90.0, 40.0,  6.0,  "",    "M8; Lagoon Nebula"),
    ("NGC 6333",  "GC",  "17:19:12", "-18:30:58",  9.3,  9.3,   7.7,  "",    "M9"),
    ("NGC 6254",  "GC",  "16:57:09", "-04:05:58",  20.0, 20.0,  6.6,  "",    "M10"),
    ("NGC 6705",  "OC",  "18:51:05", "-06:16:12",  14.0, 14.0,  5.8,  "",    "M11; Wild Duck Cluster"),
    ("NGC 6218",  "GC",  "16:47:14", "-01:56:52",  16.0, 16.0,  6.7,  "",    "M12"),
    ("NGC 6205",  "GC",  "16:41:41", "+36:27:37",  20.0, 20.0,  5.8,  "",    "M13; Great Globular Cluster in Hercules"),
    ("NGC 6402",  "GC",  "17:37:36", "-03:14:45",  11.7, 11.7,  7.6,  "",    "M14"),
    ("NGC 7078",  "GC",  "21:29:58", "+12:10:01",  18.0, 18.0,  6.2,  "",    "M15"),
    ("NGC 6611",  "OC",  "18:18:48", "-13:47:00",  7.0,  7.0,   6.0,  "",    "M16; Eagle Nebula; Star Queen Nebula"),
    ("NGC 6618",  "EN",  "18:20:26", "-16:10:36",  46.0, 37.0,  6.0,  "",    "M17; Omega Nebula; Swan Nebula"),
    ("NGC 6613",  "OC",  "18:19:58", "-17:08:00",  9.0,  9.0,   6.9,  "",    "M18"),
    ("NGC 6273",  "GC",  "17:02:38", "-26:16:05",  17.0, 17.0,  6.8,  "",    "M19"),
    ("NGC 6514",  "EN",  "18:02:23", "-23:01:48",  28.0, 28.0,  6.3,  "",    "M20; Trifid Nebula"),
    ("NGC 6531",  "OC",  "18:04:13", "-22:29:24",  13.0, 13.0,  5.9,  "",    "M21"),
    ("NGC 6656",  "GC",  "18:36:24", "-23:54:17",  32.0, 32.0,  5.1,  "",    "M22; Sagittarius Cluster"),
    ("NGC 6494",  "OC",  "17:56:54", "-19:01:00",  27.0, 27.0,  5.5,  "",    "M23"),
    ("IC 4715",   "OC",  "18:16:09", "-18:29:00",  90.0, 90.0,  4.6,  "",    "M24; Sagittarius Star Cloud"),
    ("IC 4725",   "OC",  "18:31:47", "-19:15:00",  32.0, 32.0,  4.6,  "",    "M25"),
    ("NGC 6694",  "OC",  "18:45:18", "-09:23:00",  15.0, 15.0,  8.0,  "",    "M26"),
    ("NGC 6853",  "PN",  "19:59:36", "+22:43:16",  8.0,  5.7,   7.4,  "",    "M27; Dumbbell Nebula"),
    ("NGC 6626",  "GC",  "18:24:33", "-24:52:12",  11.2, 11.2,  6.8,  "",    "M28"),
    ("NGC 6913",  "OC",  "20:23:58", "+38:30:28",  7.0,  7.0,   6.6,  "",    "M29"),
    ("NGC 7099",  "GC",  "21:40:22", "-23:10:47",  11.0, 11.0,  7.2,  "",    "M30"),
    ("NGC 224",   "Sb",  "00:42:44", "+41:16:09",  178.0, 63.0, 3.4,  13.5,  "M31; Andromeda Galaxy"),
    ("NGC 221",   "E",   "00:42:42", "+40:51:55",  8.0,  6.0,   8.7,  12.4,  "M32"),
    ("NGC 598",   "Sc",  "01:33:51", "+30:39:37",  73.0, 45.0,  5.7,  14.2,  "M33; Triangulum Galaxy"),
    ("NGC 1039",  "OC",  "02:42:07", "+42:47:00",  35.0, 35.0,  5.2,  "",    "M34"),
    ("NGC 2168",  "OC",  "06:08:54", "+24:20:00",  28.0, 28.0,  5.1,  "",    "M35"),
    ("NGC 1960",  "OC",  "05:36:18", "+34:08:00",  12.0, 12.0,  6.0,  "",    "M36"),
    ("NGC 2099",  "OC",  "05:52:18", "+32:33:12",  24.0, 24.0,  5.6,  "",    "M37"),
    ("NGC 1912",  "OC",  "05:28:42", "+35:50:54",  21.0, 21.0,  6.4,  "",    "M38"),
    ("NGC 7092",  "OC",  "21:32:12", "+48:26:00",  32.0, 32.0,  4.6,  "",    "M39"),
    ("M40",       "D*",  "12:22:12", "+58:04:00",  0.8,  0.0,   9.0,  "",    "M40; Winnecke 4"),
    ("NGC 2287",  "OC",  "06:46:01", "-20:46:00",  38.0, 38.0,  4.5,  "",    "M41"),
    ("NGC 1976",  "EN",  "05:35:17", "-05:23:28",  85.0, 60.0,  4.0,  "",    "M42; Orion Nebula; Great Nebula in Orion"),
    ("NGC 1982",  "EN",  "05:35:31", "-05:16:00",  20.0, 15.0,  9.0,  "",    "M43; De Mairan's Nebula"),
    ("NGC 2632",  "OC",  "08:40:22", "+19:40:00",  95.0, 95.0,  3.1,  "",    "M44; Beehive Cluster; Praesepe"),
    ("M45",       "OC",  "03:47:24", "+24:07:00",  110.0,110.0, 1.6,  "",    "M45; Pleiades; Seven Sisters"),
    ("NGC 2437",  "OC",  "07:41:46", "-14:48:36",  27.0, 27.0,  6.1,  "",    "M46"),
    ("NGC 2422",  "OC",  "07:36:35", "-14:29:00",  30.0, 30.0,  4.4,  "",    "M47"),
    ("NGC 2548",  "OC",  "08:13:43", "-05:45:00",  54.0, 54.0,  5.8,  "",    "M48"),
    ("NGC 4472",  "E",   "12:29:47", "+07:59:59",  9.0,  7.4,   8.4,  13.0,  "M49"),
    ("NGC 2323",  "OC",  "07:02:42", "-08:22:00",  16.0, 16.0,  5.9,  "",    "M50"),
    ("NGC 5194",  "Sc",  "13:29:53", "+47:11:43",  11.0, 7.0,   8.4,  13.6,  "M51; Whirlpool Galaxy"),
    ("NGC 7654",  "OC",  "23:24:48", "+61:35:36",  13.0, 13.0,  6.9,  "",    "M52"),
    ("NGC 5024",  "GC",  "13:12:55", "+18:10:09",  13.0, 13.0,  7.6,  "",    "M53"),
    ("NGC 6715",  "GC",  "18:55:03", "-30:28:47",  12.0, 12.0,  7.6,  "",    "M54"),
    ("NGC 6809",  "GC",  "19:39:59", "-30:57:53",  19.0, 19.0,  6.3,  "",    "M55"),
    ("NGC 6779",  "GC",  "19:16:36", "+30:11:01",  7.1,  7.1,   8.3,  "",    "M56"),
    ("NGC 6720",  "PN",  "18:53:36", "+33:01:45",  2.5,  2.1,   8.8,  "",    "M57; Ring Nebula"),
    ("NGC 4579",  "Sb",  "12:37:44", "+11:49:05",  5.9,  4.7,   9.7,  "",    "M58"),
    ("NGC 4621",  "E",   "12:42:02", "+11:38:49",  5.0,  3.5,   9.6,  "",    "M59"),
    ("NGC 4649",  "E",   "12:43:40", "+11:33:09",  7.0,  6.0,   8.8,  "",    "M60"),
    ("NGC 4303",  "Sc",  "12:21:55", "+04:28:26",  6.0,  5.9,   9.7,  "",    "M61"),
    ("NGC 6266",  "GC",  "17:01:13", "-30:06:44",  15.0, 15.0,  6.5,  "",    "M62"),
    ("NGC 5055",  "Sb",  "13:15:49", "+42:01:45",  12.0, 7.6,   8.6,  13.6,  "M63; Sunflower Galaxy"),
    ("NGC 4826",  "Sb",  "12:56:44", "+21:40:58",  10.0, 5.4,   8.5,  13.0,  "M64; Black Eye Galaxy"),
    ("NGC 3623",  "Sa",  "11:18:56", "+13:05:32",  10.0, 3.3,   9.3,  "",    "M65"),
    ("NGC 3627",  "Sb",  "11:20:15", "+12:59:30",  9.1,  4.2,   8.9,  "",    "M66"),
    ("NGC 2682",  "OC",  "08:51:18", "+11:49:00",  30.0, 30.0,  6.1,  "",    "M67"),
    ("NGC 4590",  "GC",  "12:39:28", "-26:44:34",  12.0, 12.0,  7.8,  "",    "M68"),
    ("NGC 6637",  "GC",  "18:31:23", "-32:20:53",  9.8,  9.8,   7.6,  "",    "M69"),
    ("NGC 6681",  "GC",  "18:43:12", "-32:17:31",  8.0,  8.0,   7.9,  "",    "M70"),
    ("NGC 6838",  "GC",  "19:53:46", "+18:46:45",  7.2,  7.2,   8.2,  "",    "M71"),
    ("NGC 6981",  "GC",  "20:53:28", "-12:32:14",  6.6,  6.6,   9.3,  "",    "M72"),
    ("NGC 6994",  "Ast", "20:58:54", "-12:38:00",  2.8,  2.8,   9.0,  "",    "M73"),
    ("NGC 628",   "Sc",  "01:36:42", "+15:47:01",  10.5, 9.5,   9.4,  14.8,  "M74; Phantom Galaxy"),
    ("NGC 6864",  "GC",  "20:06:05", "-21:55:17",  6.8,  6.8,   8.5,  "",    "M75"),
    ("NGC 650",   "PN",  "01:42:20", "+51:34:31",  2.7,  1.8,   10.1, "",    "M76; Little Dumbbell Nebula"),
    ("NGC 1068",  "Sb",  "02:42:41", "-00:00:48",  7.0,  6.0,   8.9,  "",    "M77; Cetus A"),
    ("NGC 2068",  "RN",  "05:46:46", "+00:04:00",  8.0,  6.0,   8.3,  "",    "M78"),
    ("NGC 1904",  "GC",  "05:24:11", "-24:31:27",  9.6,  9.6,   7.7,  "",    "M79"),
    ("NGC 6093",  "GC",  "16:17:03", "-22:58:30",  10.0, 10.0,  7.3,  "",    "M80"),
    ("NGC 3031",  "Sb",  "09:55:33", "+69:03:55",  26.0, 14.0,  6.9,  13.6,  "M81; Bode's Galaxy"),
    ("NGC 3034",  "IG",  "09:55:52", "+69:40:47",  11.0, 4.3,   8.4,  13.1,  "M82; Cigar Galaxy"),
    ("NGC 5236",  "Sc",  "13:37:01", "-29:51:57",  13.0, 11.0,  7.5,  13.2,  "M83; Southern Pinwheel Galaxy"),
    ("NGC 4374",  "E",   "12:25:04", "+12:53:13",  6.5,  5.6,   9.1,  "",    "M84"),
    ("NGC 4382",  "S0",  "12:25:24", "+18:11:28",  7.1,  5.5,   9.1,  "",    "M85"),
    ("NGC 4406",  "E",   "12:26:12", "+12:56:45",  8.9,  5.8,   8.9,  "",    "M86"),
    ("NGC 4486",  "E",   "12:30:49", "+12:23:28",  8.3,  6.6,   8.6,  13.2,  "M87; Virgo A"),
    ("NGC 4501",  "Sb",  "12:31:59", "+14:25:14",  6.9,  3.7,   9.5,  "",    "M88"),
    ("NGC 4552",  "E",   "12:35:40", "+12:33:23",  5.1,  4.7,   9.8,  "",    "M89"),
    ("NGC 4569",  "Sb",  "12:36:50", "+13:09:46",  9.5,  4.4,   9.5,  "",    "M90"),
    ("NGC 4548",  "Sb",  "12:35:26", "+14:29:47",  5.4,  4.3,   10.2, "",    "M91"),
    ("NGC 6341",  "GC",  "17:17:07", "+43:08:09",  14.0, 14.0,  6.4,  "",    "M92"),
    ("NGC 2447",  "OC",  "07:44:30", "-23:51:24",  22.0, 22.0,  6.2,  "",    "M93"),
    ("NGC 4736",  "Sb",  "12:50:53", "+41:07:14",  14.0, 12.0,  8.2,  13.0,  "M94; Croc's Eye Galaxy"),
    ("NGC 3351",  "Sb",  "10:43:58", "+11:42:14",  7.4,  5.1,   9.7,  "",    "M95"),
    ("NGC 3368",  "Sa",  "10:46:46", "+11:49:12",  7.8,  5.2,   9.2,  "",    "M96"),
    ("NGC 3587",  "PN",  "11:14:48", "+55:01:09",  3.4,  3.3,   9.9,  "",    "M97; Owl Nebula"),
    ("NGC 4192",  "Sb",  "12:13:48", "+14:54:01",  9.8,  2.8,   10.1, "",    "M98"),
    ("NGC 4254",  "Sc",  "12:18:50", "+14:24:59",  5.4,  4.8,   9.9,  "",    "M99; Coma Pinwheel"),
    ("NGC 4321",  "Sc",  "12:22:55", "+15:49:21",  7.4,  6.3,   9.3,  "",    "M100"),
    ("NGC 5457",  "Sc",  "14:03:13", "+54:20:57",  28.8, 26.9,  7.9,  14.7,  "M101; Pinwheel Galaxy"),
    ("NGC 5866",  "S0",  "15:06:30", "+55:45:48",  6.5,  3.1,   9.9,  "",    "M102; Spindle Galaxy"),
    ("NGC 581",   "OC",  "01:33:23", "+60:41:36",  6.0,  6.0,   7.4,  "",    "M103"),
    ("NGC 4594",  "Sa",  "12:39:59", "-11:37:23",  8.7,  3.5,   8.0,  12.8,  "M104; Sombrero Galaxy"),
    ("NGC 3379",  "E",   "10:47:49", "+12:34:54",  5.4,  4.8,   9.3,  "",    "M105"),
    ("NGC 4258",  "Sb",  "12:18:58", "+47:18:14",  18.0, 8.0,   8.4,  13.5,  "M106"),
    ("NGC 6171",  "GC",  "16:32:32", "-13:03:13",  10.0, 10.0,  7.9,  "",    "M107"),
    ("NGC 3556",  "Sc",  "11:11:31", "+55:40:27",  8.6,  2.4,   10.0, "",    "M108; Surfboard Galaxy"),
    ("NGC 3992",  "Sb",  "11:57:36", "+53:22:28",  7.6,  4.7,   9.8,  "",    "M109"),
    ("NGC 205",   "E",   "00:40:22", "+41:41:07",  21.9, 11.0,  8.1,  13.4,  "M110"),
]


def _local_naive_to_utc_naive(dt_local):
    """Convert a naive *local* datetime to a naive *UTC* datetime, using the
    UTC offset in effect on that date (DST-aware)."""
    try:
        return dt_local.astimezone(timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return dt_local - timedelta(hours=_utc_offset_hours())


def _jd_now():
    """Julian Date for the planning reference time.
    Returns JD at noon on the active planning date, or JD for right now (UTC) if no
    planning date is set.  All nightly scan functions use this as their scan-start."""
    if _PLANNING_DATE is not None:
        # Local noon on the planning date, converted to UTC so the JD (and
        # every transit / dark-window time derived from it) is exact.
        ref = _local_naive_to_utc_naive(_planning_local_noon())
    else:
        ref = datetime.now(timezone.utc).replace(tzinfo=None)
    a   = (14 - ref.month) // 12
    y   = ref.year + 4800 - a
    m   = ref.month + 12 * a - 3
    jdn = ref.day + (153*m+2)//5 + 365*y + y//4 - y//100 + y//400 - 32045
    return jdn + (ref.hour - 12) / 24 + ref.minute / 1440 + ref.second / 86400


def _ra_dec_to_altaz(ra_deg, dec_deg, lat_deg, lon_deg, jd=None):
    """Return altitude (degrees) for given RA/Dec, observer location, and time."""
    if jd is None:
        jd = _jd_now()
    # Greenwich Mean Sidereal Time
    T = (jd - 2451545.0) / 36525.0
    gmst_deg = (280.46061837 + 360.98564736629 * (jd - 2451545.0)
                + T * T * 0.000387933 - T**3 / 38710000.0) % 360
    lst_deg = (gmst_deg + lon_deg) % 360
    ha_deg = (lst_deg - ra_deg) % 360

    ha = math.radians(ha_deg)
    dec = math.radians(dec_deg)
    lat = math.radians(lat_deg)

    sin_alt = math.sin(dec)*math.sin(lat) + math.cos(dec)*math.cos(lat)*math.cos(ha)
    alt = math.degrees(math.asin(max(-1.0, min(1.0, sin_alt))))
    return alt


def _calc_moon_phase():
    """
    Return (phase_name, illumination_pct, emoji, age_days, days_to_new, days_to_full) for today.
    Uses a simple synodic period calculation from a known New Moon epoch.
    """
    # Known New Moon: 2000-01-06 18:14 UTC  (JD 2451550.259)
    NEW_MOON_EPOCH_JD = 2451550.259
    SYNODIC_PERIOD    = 29.53058867

    jd    = _jd_now()
    age   = (jd - NEW_MOON_EPOCH_JD) % SYNODIC_PERIOD   # days since last new moon
    frac  = age / SYNODIC_PERIOD                          # 0.0 – 1.0 through cycle

    # Illumination: fraction of disc lit
    illum = (1 - math.cos(2 * math.pi * frac)) / 2
    illum_pct = round(illum * 100)

    # Phase name + emoji — mapped from the fraction through the synodic cycle.
    if frac < 0.025 or frac >= 0.975:
        name, emoji = "New Moon",        "🌑"
    elif frac < 0.25:
        name, emoji = "Waxing Crescent", "🌒"
    elif frac < 0.275:
        name, emoji = "First Quarter",   "🌓"
    elif frac < 0.50:
        name, emoji = "Waxing Gibbous",  "🌔"
    elif frac < 0.525:
        name, emoji = "Full Moon",       "🌕"
    elif frac < 0.75:
        name, emoji = "Waning Gibbous",  "🌖"
    elif frac < 0.775:
        name, emoji = "Last Quarter",    "🌗"
    else:
        name, emoji = "Waning Crescent", "🌘"

    # Days until next New Moon and Full Moon
    days_to_new  = SYNODIC_PERIOD - age
    days_to_full = (SYNODIC_PERIOD * 0.5 - age) % SYNODIC_PERIOD

    return name, illum_pct, emoji, round(age, 1), round(days_to_new, 1), round(days_to_full, 1)


def _calc_moon_separation(target_ra_deg, target_dec_deg):
    """Return the angular separation in degrees between the Moon and the target right now.

    Uses the spherical law of cosines:
        cos(d) = sin(d1)*sin(d2) + cos(d1)*cos(d2)*cos(ra1-ra2)

    Also returns (moon_ra_deg, moon_dec_deg) so callers don't need to re-query.
    """
    moon_ra, moon_dec = _calc_moon_position(_jd_now())

    ra1  = math.radians(moon_ra)
    dec1 = math.radians(moon_dec)
    ra2  = math.radians(target_ra_deg)
    dec2 = math.radians(target_dec_deg)

    cos_d = (math.sin(dec1) * math.sin(dec2)
             + math.cos(dec1) * math.cos(dec2) * math.cos(ra1 - ra2))
    # clamp to [-1, 1] to guard against tiny floating-point overruns
    sep_deg = math.degrees(math.acos(max(-1.0, min(1.0, cos_d))))
    return sep_deg, moon_ra, moon_dec


def _jd_to_local_hhmm(jd, utc_offset_h=None):
    """Local "HH:MM" for a JD, rounded to the nearest minute. The one
    formatter for dusk/dawn and imaging-window times, so the header and
    the windows can never disagree by a rounding step."""
    if utc_offset_h is None:
        utc_offset_h = _utc_offset_hours()
    lh = (((jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
    mins = int(round(lh * 60.0)) % 1440
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _refine_crossing(f, jd_in, jd_out, iters=10):
    """Bisect between ``jd_in`` (f > 0, condition true) and ``jd_out``
    (f <= 0) for the moment f crosses zero. 10 halvings of a 5-minute
    step resolve it to well under a second."""
    for _ in range(iters):
        mid = (jd_in + jd_out) / 2.0
        if f(mid) > 0:
            jd_in = mid
        else:
            jd_out = mid
    return (jd_in + jd_out) / 2.0


def _sun_alt(jd, lat_deg, lon_deg):
    """Sun altitude (degrees) at JD — the one sun model every darkness
    calculation uses."""
    sun_ra, sun_dec = _sun_ra_dec(jd)
    return _ra_dec_to_altaz(sun_ra, sun_dec, lat_deg, lon_deg, jd)


def _lst_deg(jd, lon_deg):
    """Local sidereal time (degrees) — same formula as _ra_dec_to_altaz."""
    T = (jd - 2451545.0) / 36525.0
    gmst_deg = (280.46061837 + 360.98564736629 * (jd - 2451545.0)
                + T * T * 0.000387933 - T**3 / 38710000.0) % 360
    return (gmst_deg + lon_deg) % 360


class _StepGrid:
    """Sidereal terms for a list of JDs at one site, so an object's altitude
    at every step costs a few multiply-adds instead of a GMST + trig call:

        sin(alt) = sin(dec)·sin(lat) + cos(dec)·cos(lat)·cos(LST − RA)
        cos(LST − RA) = cos(LST)·cos(RA) + sin(LST)·sin(RA)
    """
    __slots__ = ("jds", "cos_lst", "sin_lst", "sin_lat", "cos_lat")

    def __init__(self, jds, lat_deg, lon_deg):
        self.jds = jds
        lst = [math.radians(_lst_deg(jd, lon_deg)) for jd in jds]
        self.cos_lst = [math.cos(x) for x in lst]
        self.sin_lst = [math.sin(x) for x in lst]
        lat = math.radians(lat_deg)
        self.sin_lat, self.cos_lat = math.sin(lat), math.cos(lat)

    def sin_alts(self, ra_deg, dec_deg):
        """sin(altitude) of the object at every step (compare against
        sin(threshold) to avoid an asin per step)."""
        ra, dec = math.radians(ra_deg), math.radians(dec_deg)
        a = math.sin(dec) * self.sin_lat
        b = math.cos(dec) * self.cos_lat
        cr, sr = math.cos(ra), math.sin(ra)
        return [a + b * (c * cr + s_ * sr) for c, s_ in zip(self.cos_lst, self.sin_lst)]

    def alts(self, ra_deg, dec_deg):
        """Altitude (degrees) of the object at every step."""
        return [math.degrees(math.asin(max(-1.0, min(1.0, v))))
                for v in self.sin_alts(ra_deg, dec_deg)]


# Small memo for per-night astronomy that doesn't change between calls:
# keyed by the night's scan start (rounded) and the site.
_NIGHT_MEMO = {}


def _night_memo(kind, lat_deg, lon_deg, extra, build):
    key = (kind, round(_jd_local_noon(), 5), round(lat_deg, 6), round(lon_deg, 6), extra)
    hit = _NIGHT_MEMO.get(key)
    if hit is None:
        if len(_NIGHT_MEMO) > 64:
            _NIGHT_MEMO.clear()
        hit = _NIGHT_MEMO[key] = build()
    return hit


def _night_grid(lat_deg, lon_deg):
    """Tonight's 30-hour, 5-minute step grid from local noon (361 steps)
    with each step's sun altitude, memoized per night and site."""
    def _build():
        jd0 = _jd_local_noon()
        jds = [jd0 + i * (5.0 / 1440.0) for i in range(361)]
        g = _StepGrid(jds, lat_deg, lon_deg)
        g_sun = [_sun_alt(jd, lat_deg, lon_deg) for jd in jds]
        return g, g_sun
    return _night_memo("grid", lat_deg, lon_deg, None, _build)


def _sun_crossings(lat_deg, lon_deg, altitude_deg):
    """Memoized wrapper — see _sun_crossings_uncached."""
    return _night_memo("sun", lat_deg, lon_deg, altitude_deg,
                       lambda: _sun_crossings_uncached(lat_deg, lon_deg, altitude_deg))


def _sun_crossings_uncached(lat_deg, lon_deg, altitude_deg):
    """Tonight's period with the sun below ``altitude_deg``.

    Scans 30 h from local noon in 5-minute steps, then bisects the exact
    crossings. Returns ``(start_jd, end_jd, crossed)``: start/end are None
    when the sun never gets that low; ``crossed`` is False when the sun
    stays below it for the whole scan (no real dusk/dawn, e.g. polar night).
    """
    jd0 = _jd_local_noon()
    step = 5.0 / 1440.0
    below = lambda jd: altitude_deg - _sun_alt(jd, lat_deg, lon_deg)   # > 0 when below
    first = last = None
    i_first = None
    for i in range(361):
        jd = jd0 + i * step
        if below(jd) > 0:
            if first is None:
                first, i_first = jd, i
            last = jd
        elif first is not None:
            break
    if first is None:
        return None, None, False
    crossed = True
    if i_first > 0:
        first = _refine_crossing(below, first, first - step)
    else:
        crossed = False
    if last < jd0 + 360 * step:
        last = _refine_crossing(below, last, last + step)
    else:
        crossed = False
    return first, last, crossed


def _calc_twilight(lat_deg, lon_deg, altitude_deg=-18.0):
    """
    Return (dusk_str, dawn_str) local-time strings for the moment the sun
    crosses `altitude_deg` on the active planning night.
    Default -18° = astronomical twilight. Uses the same sun model and
    crossing search as every imaging window (see _sun_crossings).
    Returns (None, None) if the sun never crosses that altitude (polar day/night).
    """
    dusk, dawn, crossed = _sun_crossings(lat_deg, lon_deg, altitude_deg)
    if dusk is None or not crossed:
        return None, None
    off = _utc_offset_hours()
    return _jd_to_local_hhmm(dusk, off), _jd_to_local_hhmm(dawn, off)


def _sun_ra_dec(jd):
    """Approximate solar RA (degrees) and Dec (degrees) at given JD."""
    n   = jd - 2451545.0
    L   = (280.460 + 0.9856474 * n) % 360
    g   = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = math.radians(L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    eps = math.radians(23.439 - 0.0000004 * n)
    ra  = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) % 360
    dec = math.degrees(math.asin(math.sin(eps) * math.sin(lam)))
    return ra, dec


def _calc_best_imaging_window(ra_deg, dec_deg, lat_deg, lon_deg, min_alt=20.0):
    """
    Return (start_str, end_str, window_hrs, peak_str, peak_alt, diag_str) for tonight.

    Scans a 30-hour window in 5-minute steps starting from local noon today.
    At each step checks: sun altitude < DARK_SUN_ALT (−18°, astronomical darkness)
    AND target >= min_alt.
    All times are returned as local HH:MM strings.
    """
    utc_offset_h = _utc_offset_hours()

    plan_local = _planning_local_noon()
    jd_scan_start = _jd_local_noon()

    step_jd = 5.0 / 1440.0
    n_steps = 360

    start_jd = end_jd = peak_jd = None
    peak_alt_found = -90.0
    been_dark = False
    diag_samples = []

    grid, grid_sun = _night_grid(lat_deg, lon_deg)
    target_alts = grid.alts(ra_deg, dec_deg)

    for i in range(n_steps + 1):
        jd = grid.jds[i]
        sun_alt = grid_sun[i]
        target_alt = target_alts[i]

        # Capture a sample every 2 hours (24 steps) for diagnostics
        if i % 24 == 0:
            loc_h = (((jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
            diag_samples.append(f"{int(loc_h):02d}:{int((loc_h%1)*60):02d} ☀{sun_alt:.0f}° 🎯{target_alt:.0f}°")

        if sun_alt >= DARK_SUN_ALT:
            if been_dark:
                break
            continue

        been_dark = True

        if target_alt >= min_alt:
            if start_jd is None:
                start_jd = jd
            end_jd = jd
        if target_alt > peak_alt_found:
            peak_alt_found = target_alt
            peak_jd = jd

    # Pin the window edges to the exact minute: the window is open while
    # BOTH the sky is dark and the target is above min_alt, so bisect where
    # the smaller of those two margins crosses zero. A window that starts
    # at dusk therefore starts at exactly the header's Dusk time.
    def _open(jd):
        return min(DARK_SUN_ALT - _sun_alt(jd, lat_deg, lon_deg),
                   _ra_dec_to_altaz(ra_deg, dec_deg, lat_deg, lon_deg, jd) - min_alt)

    if start_jd is not None and start_jd > jd_scan_start:
        start_jd = _refine_crossing(_open, start_jd, start_jd - step_jd)
    if end_jd is not None:
        end_jd = _refine_crossing(_open, end_jd, end_jd + step_jd)

    start_str  = _jd_to_local_hhmm(start_jd, utc_offset_h) if start_jd else None
    end_str    = _jd_to_local_hhmm(end_jd, utc_offset_h)   if end_jd   else None
    peak_str   = _jd_to_local_hhmm(peak_jd, utc_offset_h)  if peak_jd  else None
    window_hrs = round((end_jd - start_jd) * 24.0, 1) if (start_jd and end_jd) else 0.0

    scan_local_h = (((jd_scan_start + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
    diag = (f"now={plan_local.strftime('%H:%M')} utcOff={utc_offset_h:+.0f}h "
            f"scanFrom={int(scan_local_h):02d}:{int((scan_local_h%1)*60):02d} "
            f"dark={been_dark} peak={peak_alt_found:.0f}° || " + "  ".join(diag_samples))

    return start_str, end_str, window_hrs, peak_str, round(peak_alt_found, 1), diag


def _name_key(name):
    """Comparison key for user-entered names: case-insensitive, with runs of
    spaces collapsed, so "ZWO ASI2600MM" and "zwo  asi2600mm" match."""
    return " ".join(str(name or "").split()).casefold()


def _find_name_key(mapping, name):
    """Return the existing key of ``mapping`` that matches ``name`` ignoring
    case and extra spaces (exact match preferred), or None."""
    if name in mapping:
        return name
    want = _name_key(name)
    for k in mapping:
        if _name_key(k) == want:
            return k
    return None


def _recommended_sub_exposure(camera, f_ratio, rf, bortle_data):
    """Recommended sub-exposure for a camera at an effective focal ratio.

    ``rf`` is the filter's sky-background reduction factor (1.0 for a
    color camera or Mono Lum — see AstroApp._rf_for_filter_mode) and
    ``bortle_data`` a BORTLE_FACTORS entry. Returns
    ``(exp_s, sky_flux, read_noise)``: exposure = C_VALUE × RN² / sky flux,
    the classic "swamp the read noise" rule.
    """
    is_color = camera.get("is_color", True)
    ps = float(camera.get("pixel_size", 1))
    qe = float(camera.get("qe", 0.5))
    read_noise = float(camera.get("read_noise", 1))
    sky = (bortle_data or {}).get("color" if is_color else "mono", 1.0)
    sky_flux = (sky * qe * ps ** 2) / max(f_ratio ** 2, 1e-6) / max(rf, 1.0)
    exp_s = (C_VALUE * read_noise ** 2) / (sky_flux + 1e-5)
    return exp_s, sky_flux, read_noise


def _dss_survey_size_deg(fov_w_deg, fov_h_deg):
    """Sky patch size (degrees, square) to fetch for a DSS thumbnail wide
    enough to show a sensor of the given FOV with comfortable padding."""
    return max(fov_w_deg, fov_h_deg, 0.1) * 1.6


def _dss_fetch_plan(survey_size_deg):
    """Build fetch_thumbnail's two-lane DSS fetch plan: a 'fast lane'
    (size_deg, timeout_s) list, capped small enough to render promptly,
    plus an optional 'slow lane' (size_deg, timeout_s) pair for the
    FULL size the FOV actually needs, when that's bigger than the fast
    lane covers.

    An earlier version of this tried the real FOV size FIRST and only
    fell back to something smaller if that timed out. Measured against
    a live 9.81deg request, that single attempt genuinely timed out at
    45s (DSS2 cutouts are assembled server-side from scanned
    photographic plates, and SkyView itself notes optical fields of
    several degrees "can take a long time" to build) — so the user sat
    through a 45s stall and STILL only ended up with the small fallback
    image, i.e. strictly worse than before: same clipped frame, slower.

    Running the two lanes CONCURRENTLY fixes that: the fast lane (same
    small size as before) gives the user a picture almost immediately,
    while the slow lane requests the real size in the background with a
    much longer timeout and — if/when it actually lands — silently
    upgrades the preview to the full, unclipped frame. If it never
    lands, the user still has the fast lane's (possibly clipped)
    picture instead of nothing.
    """
    fast_cap = 5.0
    fast_size = min(survey_size_deg, fast_cap)
    fast_lane = [(fast_size, 30)]
    if fast_size > 3.0:
        fast_lane.append((3.0, 20))
    else:
        # FOV was already small — retry once more at the same size
        # rather than dropping further (3deg would be no faster).
        fast_lane.append((fast_size, 20))
    slow_lane = (survey_size_deg, 90) if survey_size_deg > fast_size else None
    return fast_lane, slow_lane


ZOOM_MIN, ZOOM_MAX = 0.25, 16.0     # sky-preview zoom range (Frame dialog, Explore)


def _clamp_zoom(z):
    """Clamp a sky-preview zoom to ZOOM_MIN–ZOOM_MAX."""
    return max(ZOOM_MIN, min(ZOOM_MAX, z))


def _zoom_text(z):
    """Zoom readout: two decimals below 1× (0.64×), one above (2.4×)."""
    return f"{z:.2f}×" if z < 0.995 else f"{z:.1f}×"


def _zoom_compose(src, zoom, w, h, backdrop=(6, 9, 15)):
    """The picture a w×h sky preview shows at ``zoom``.

    zoom ≥ 1: center-crop 1/zoom of the image and resize it to fill.
    zoom < 1: the whole image, shrunk by ``zoom`` and centered on a dark
    backdrop. Returns (image, (x0, y0, x1, y1)) — the image's own edge in
    preview pixels (the whole preview when zoom ≥ 1)."""
    if zoom >= 1.0:
        if zoom > 1.0:
            ow, oh = src.size
            cw_, ch_ = ow / zoom, oh / zoom
            l, t = (ow - cw_) / 2, (oh - ch_) / 2
            src = src.crop((l, t, l + cw_, t + ch_))
        return src.resize((w, h), Image.Resampling.LANCZOS), (0, 0, w, h)
    iw, ih = max(1, round(w * zoom)), max(1, round(h * zoom))
    x0, y0 = (w - iw) // 2, (h - ih) // 2
    out = Image.new("RGB", (w, h), backdrop)
    out.paste(src.convert("RGB").resize((iw, ih), Image.Resampling.LANCZOS), (x0, y0))
    return out, (x0, y0, x0 + iw, y0 + ih)


def _zoom_compose_box(zoom, w, h):
    """Where _zoom_compose puts the image's edge, without composing it."""
    if zoom >= 1.0:
        return (0, 0, w, h)
    iw, ih = max(1, round(w * zoom)), max(1, round(h * zoom))
    x0, y0 = (w - iw) // 2, (h - ih) // 2
    return (x0, y0, x0 + iw, y0 + ih)


def _fit_zoom(points, cx, cy, zoom, half_w, half_h, margin=16):
    """Zoom that just fits ``points`` (preview pixels at the current
    ``zoom``, measured from the zoom center cx, cy) inside the preview with
    ``margin`` px to spare. Everything — frame size and pan — scales with
    zoom about that center, so one ratio does it."""
    ex = max([abs(x - cx) for x, _ in points] + [1e-6])
    ey = max([abs(y - cy) for _, y in points] + [1e-6])
    k = min((half_w - margin) / ex, (half_h - margin) / ey)
    return _clamp_zoom(zoom * k)


def _points_off_view(points, w, h, slack=2):
    """True when any point (preview pixels) lies outside the w×h view."""
    return any(x < -slack or x > w + slack or y < -slack or y > h + slack
               for x, y in points)


def _widen_span(points, cx, cy, half_view_px, ppd):
    """Sky span (deg, square) an image needs to just cover the current view
    and every point (preview pixels from center cx, cy)."""
    ext = max([abs(x - cx) for x, _ in points] + [abs(y - cy) for _, y in points]
              + [half_view_px])
    return 2.0 * ext / ppd


WIDEN_PAD, WIDEN_CAP = 1.08, 15.0   # a wider fetch adds 8% room, never past 15°


class _DssWait:
    """State for one canvas's wide-field DSS wait screen — the Frame dialog
    and the Explore tab each own one. ``token`` is bumped on every new fetch
    so stale lanes, spinner ticks and callbacks can tell they've been
    superseded and leave the canvas alone."""
    __slots__ = ("token", "after_id", "fast_ready", "canceled",
                 "target_id", "survey_deg", "start_ts", "angle")

    def __init__(self):
        self.token = 0            # bumped per fetch
        self.after_id = None      # scheduled .after() id of the spinner tick
        self.fast_ready = None    # (img, fetched_deg) once the fast lane lands
        self.canceled = False    # user chose "Show 5° field instead"
        self.target_id = None
        self.survey_deg = None
        self.start_ts = None
        self.angle = 0


def _dark_window_altitudes(ra_deg, dec_deg, lat_deg, lon_deg):
    """Altitudes (degrees) every 5 minutes across tonight's dark window
    ±30 min — the grid rows' sparkline. Uses the memoized night grid."""
    dusk, dawn, _ = _dark_jd_range(lat_deg, lon_deg)
    if dusk is None:
        return []
    grid, _ = _night_grid(lat_deg, lon_deg)
    pad = 30.0 / 1440.0
    lo, hi = dusk - pad, dawn + pad
    idx = [i for i, jd in enumerate(grid.jds) if lo <= jd <= hi]
    if not idx:
        return []
    sub = _StepGrid.__new__(_StepGrid)
    sub.jds = [grid.jds[i] for i in idx]
    sub.cos_lst = [grid.cos_lst[i] for i in idx]
    sub.sin_lst = [grid.sin_lst[i] for i in idx]
    sub.sin_lat, sub.cos_lat = grid.sin_lat, grid.cos_lat
    return sub.alts(ra_deg, dec_deg)


def _alt_rise_tonight(ra_deg, dec_deg, lat_deg, lon_deg, min_alt, dark_range):
    """Return (max_alt, rise_label) for tonight's astronomical-darkness window.

    *max_alt* is the highest altitude (deg) reached while dark.  *rise_label*
    is the observable rise — the moment the object becomes usable:
      • local "HH:MM" when it first climbs above *min_alt* during darkness,
      • "up" when it is already above *min_alt* at the start of darkness
        (rose before dusk, or circumpolar), or
      • None when it never clears *min_alt* while dark.

    Computed in the same single dark-window scan as the altitude, reusing the
    pre-computed *dark_range* from :func:`_dark_jd_range`, so the Plan
    tab's catalog-wide scan stays fast.
    """
    if not dark_range:
        return -90.0, None
    jd_dusk, jd_dawn, _ = dark_range
    if jd_dusk is None or jd_dawn is None:
        return -90.0, None   # no darkness tonight (polar day)

    step_jd      = 5.0 / 1440.0  # 5-minute resolution
    utc_offset_h = _utc_offset_hours()

    # Every 5 minutes from dusk to dawn — the step grid is built once per
    # night and site, then each object costs a few multiply-adds per step.
    def _build():
        n = int((jd_dawn - jd_dusk) / step_jd + 1e-9) + 1
        return _StepGrid([jd_dusk + k * step_jd for k in range(n)], lat_deg, lon_deg)
    steps = _night_memo("dark", lat_deg, lon_deg, (round(jd_dusk, 9), round(jd_dawn, 9)), _build)

    sin_alts   = steps.sin_alts(ra_deg, dec_deg)
    sin_min    = math.sin(math.radians(min_alt))
    max_alt    = math.degrees(math.asin(max(-1.0, min(1.0, max(sin_alts)))))
    rise_jd    = None
    already_up = sin_alts[0] >= sin_min      # above the line before dark began
    if not already_up:
        for jd, v in zip(steps.jds, sin_alts):
            if v >= sin_min:
                rise_jd = jd               # first upward crossing while dark
                break

    if already_up:
        rise_label = "up"
    elif rise_jd is not None:
        lh = (((rise_jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
        rise_label = f"{int(lh):02d}:{int((lh % 1) * 60):02d}"
    else:
        rise_label = None
    return max_alt, rise_label


def _moon_illum_at(jd):
    """Moon illuminated fraction (0–1) at ``jd`` — same synodic model as
    _calc_moon_phase, but for any moment (the scored night, not now)."""
    frac = ((jd - 2451550.259) % 29.53058867) / 29.53058867
    return (1 - math.cos(2 * math.pi * frac)) / 2


def _night_moon(lat_deg, lon_deg, steps):
    """Per-step Moon (up?, ra, dec) on tonight's dark step grid, plus its
    illumination at mid-dark. Built once per night and site."""
    def _build():
        ups, pos = [], []
        for jd in steps.jds:
            m_ra, m_dec = _calc_moon_position(jd)
            ups.append(_ra_dec_to_altaz(m_ra, m_dec, lat_deg, lon_deg, jd) > 0.0)
            pos.append((m_ra, m_dec))
        mid = steps.jds[len(steps.jds) // 2] if steps.jds else 0.0
        return ups, pos, _moon_illum_at(mid)
    key = (round(steps.jds[0], 9), round(steps.jds[-1], 9)) if steps.jds else (0, 0)
    return _night_memo("moon", lat_deg, lon_deg, key, _build)


def _tonight_inputs(ra_deg, dec_deg, lat_deg, lon_deg, min_alt, dark_range):
    """What the tonight score needs from the sky, for one target: hours
    above ``min_alt`` in astronomical dark, how many of them are moon-free,
    the Moon's separation (at the middle of that time) and illumination,
    and the peak altitude and when it happens while dark. None when there's
    no darkness tonight."""
    if not dark_range or dark_range[0] is None or dark_range[1] is None:
        return None
    jd_dusk, jd_dawn, _ = dark_range
    step_jd = 5.0 / 1440.0

    def _build():
        n = int((jd_dawn - jd_dusk) / step_jd + 1e-9) + 1
        return _StepGrid([jd_dusk + k * step_jd for k in range(n)], lat_deg, lon_deg)
    steps = _night_memo("dark", lat_deg, lon_deg, (round(jd_dusk, 9), round(jd_dawn, 9)), _build)
    if not steps.jds:
        return None
    moon_up, moon_pos, illum = _night_moon(lat_deg, lon_deg, steps)
    sin_alts = steps.sin_alts(ra_deg, dec_deg)
    sin_min = math.sin(math.radians(min_alt))
    up_idx = [i for i, v in enumerate(sin_alts) if v >= sin_min]
    k_peak = max(range(len(sin_alts)), key=sin_alts.__getitem__)
    peak = math.degrees(math.asin(max(-1.0, min(1.0, sin_alts[k_peak]))))
    h = step_jd * 24.0
    dark_h = len(up_idx) * h
    free_h = sum(1 for i in up_idx if not moon_up[i]) * h
    k_mid = up_idx[len(up_idx) // 2] if up_idx else k_peak
    m_ra, m_dec = moon_pos[k_mid]
    r1, d1, r2, d2 = map(math.radians, (m_ra, m_dec, ra_deg, dec_deg))
    cos_d = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    sep = math.degrees(math.acos(max(-1.0, min(1.0, cos_d))))
    win_jd = ((steps.jds[up_idx[0]], steps.jds[up_idx[-1]] + step_jd) if up_idx else None)
    return {"dark_h": dark_h, "moonfree_h": free_h, "sep": sep, "illum": illum,
            "peak": peak, "peak_jd": steps.jds[k_peak], "win_jd": win_jd}


TONIGHT_WEIGHTS = {"dark": 0.35, "moon": 0.25, "alt": 0.20, "fit": 0.20}


def tonight_score(inp, span_pct=None, fits=True, nb_frac=0.0):
    """0–100 tonight score and its parts (each 0–1).

    dark  — hours above min altitude in astronomical dark; full at 4 h.
    moon  — moon-free share of that time, plus the moon-up share weighted by
            how far and how bright the Moon is (a near-new Moon costs
            nothing; narrowband filters, ``nb_frac`` 0–1, soften it).
    alt   — peak altitude: 30° scores 0, 70° and up full marks.
    fit   — span on the active rig: 35–85% ideal, tiny targets low, too big
            0. ``span_pct`` None (no rig) leaves it out and re-weights.
    """
    if not inp or inp["dark_h"] <= 0:
        parts = {"dark": 0.0, "moon": 0.0, "alt": 0.0, "fit": None if span_pct is None else 0.0}
        return 0, parts
    clamp = lambda v: max(0.0, min(1.0, v))
    dark = clamp(inp["dark_h"] / 4.0)
    free = clamp(inp["moonfree_h"] / inp["dark_h"])
    if inp["illum"] <= 0.10:
        q = 1.0
    else:
        q = clamp((inp["sep"] - 10.0) / 60.0) * (1.0 - 0.6 * inp["illum"])
    q = 1.0 - (1.0 - q) * (1.0 - 0.55 * clamp(nb_frac))
    moon = free + (1.0 - free) * q
    alt = clamp((inp["peak"] - 30.0) / 40.0)
    if span_pct is None:
        fit = None
    elif not fits:
        fit = 0.0
    elif span_pct < 10:
        fit = 0.3 * span_pct / 10.0
    elif span_pct < 35:
        fit = 0.3 + 0.7 * (span_pct - 10.0) / 25.0
    elif span_pct <= 85:
        fit = 1.0
    else:
        fit = max(0.6, 1.0 - 0.4 * (span_pct - 85.0) / 15.0)
    parts = {"dark": dark, "moon": moon, "alt": alt, "fit": fit}
    w = dict(TONIGHT_WEIGHTS)
    if fit is None:
        w.pop("fit")
    total = sum(w.values())
    score = sum(parts[k] * w[k] for k in w) / total
    return int(round(100.0 * score)), parts


def _dark_jd_range(lat_deg, lon_deg):
    """Pre-compute the JD bounds of astronomical darkness for tonight.

    Returns ``(jd_dusk, jd_dawn, jd_scan_start)`` where *jd_dusk* and
    *jd_dawn* bracket the period when the sun is below DARK_SUN_ALT (−18°),
    to the exact minute (same calculation as the header's Dusk/Dawn).

    If the sun never drops below DARK_SUN_ALT (polar day / midnight sun) both
    *jd_dusk* and *jd_dawn* are ``None``.

    The returned tuple is passed to :func:`_alt_rise_tonight` so a
    catalog-wide scan does the sun scan once instead of once per object.
    """
    jd_dusk, jd_dawn, _ = _sun_crossings(lat_deg, lon_deg, DARK_SUN_ALT)
    return jd_dusk, jd_dawn, _jd_local_noon()


def _calc_moon_position(jd):
    """
    Return approximate (ra_deg, dec_deg) for the Moon.
    Uses truncated ELP2000 series — accuracy ~1°, sufficient for rise/set.
    """
    T  = (jd - 2451545.0) / 36525.0
    L  = (218.3164477 + 481267.88123421 * T) % 360   # mean longitude
    D  = (297.8501921 + 445267.1114034  * T) % 360   # mean elongation
    M  = (357.5291092 +  35999.0502909  * T) % 360   # Sun's mean anomaly
    Mm = (134.9633964 + 477198.8675055  * T) % 360   # Moon's mean anomaly
    F  = ( 93.2720950 + 483202.0175233  * T) % 360   # argument of latitude

    Dr, Mr, Mmr, Fr = [math.radians(x) for x in [D, M, Mm, F]]

    dLon = (6.288774 * math.sin(Mmr)
          + 1.274027 * math.sin(2*Dr - Mmr)
          + 0.658314 * math.sin(2*Dr)
          + 0.213618 * math.sin(2*Mmr)
          - 0.185116 * math.sin(Mr)
          - 0.114332 * math.sin(2*Fr)
          + 0.058793 * math.sin(2*Dr - 2*Mmr)
          + 0.053322 * math.sin(2*Dr + Mmr)
          + 0.045758 * math.sin(2*Dr - Mr))

    dLat = (5.128122 * math.sin(Fr)
          + 0.280602 * math.sin(Mmr + Fr)
          + 0.277693 * math.sin(Mmr - Fr)
          + 0.173237 * math.sin(2*Dr - Fr)
          + 0.055413 * math.sin(2*Dr - Mmr + Fr)
          + 0.046272 * math.sin(2*Dr - Mmr - Fr))

    lam  = math.radians((L + dLon) % 360)
    beta = math.radians(dLat)
    eps  = math.radians(23.439291 - 0.013004 * T)

    ra  = math.degrees(math.atan2(
              math.sin(lam) * math.cos(eps) - math.tan(beta) * math.sin(eps),
              math.cos(lam))) % 360
    dec = math.degrees(math.asin(
              math.sin(beta) * math.cos(eps) + math.cos(beta) * math.sin(eps) * math.sin(lam)))
    return ra, dec


def _calc_moon_riseset(lat_deg, lon_deg):
    """
    Scan a 30-hour window starting from local noon today in 5-minute steps
    to find the next moonrise and moonset events.
    Returns (rise_str, set_str) as local HH:MM strings, or (None, None) if not found.
    """
    utc_offset_h = _utc_offset_hours()

    # Start scanning from local noon on the planning date
    jd_noon  = _jd_local_noon()
    n_steps  = 360                  # 30 hours at 5-minute resolution
    step_jd  = 5.0 / 1440.0

    rise_jd = set_jd = None
    prev_alt = None

    for i in range(n_steps + 1):
        jd      = jd_noon + i * step_jd
        ra, dec = _calc_moon_position(jd)
        alt     = _ra_dec_to_altaz(ra, dec, lat_deg, lon_deg, jd)

        if prev_alt is not None:
            if prev_alt < 0 <= alt and rise_jd is None:
                frac    = -prev_alt / (alt - prev_alt + 1e-9)
                rise_jd = jd - (1.0 - frac) * step_jd
            elif prev_alt >= 0 > alt and set_jd is None:
                frac   = prev_alt / (prev_alt - alt + 1e-9)
                set_jd = jd - (1.0 - frac) * step_jd
        prev_alt = alt

    def _to_local(j):
        h = ((j + 0.5) % 1.0) * 24.0 + utc_offset_h
        h %= 24.0
        return f"{int(h):02d}:{int((h % 1) * 60):02d}"

    return (_to_local(rise_jd) if rise_jd else None,
            _to_local(set_jd)  if set_jd  else None)


def _calc_transit_time(ra_deg, lon_deg):
    """Return local HH:MM string for the next meridian transit of ra_deg."""
    plan_local = _planning_local_noon()
    jd       = _jd_now()
    T        = (jd - 2451545.0) / 36525.0
    gmst_deg = (280.46061837 + 360.98564736629 * (jd - 2451545.0)
                + T*T*0.000387933 - T**3/38710000.0) % 360
    lst_deg  = (gmst_deg + lon_deg) % 360
    ha_deg   = (lst_deg - ra_deg) % 360       # current hour angle
    # Hours until HA wraps back to 0 (next transit)
    hours_to = ((360.0 - ha_deg) % 360.0) / 15.0
    now_h    = plan_local.hour + plan_local.minute / 60.0 + plan_local.second / 3600.0
    t_h      = (now_h + hours_to) % 24.0
    return f"{int(t_h):02d}:{int((t_h % 1) * 60):02d}"


def _write_fallback_catalog(path):
    """Write the built-in 110-object Messier catalog to path as a semicolon-delimited CSV.

    The file uses the same column structure as the downloaded NGC catalog so
    load_target_catalog() can read both formats without any changes.
    Called automatically when the NGC download fails on first run.
    """
    headers = ["Name", "Type", "RA", "Dec", "MajAx", "MinAx", "PosAng", "V-Mag", "SurfBr",
               "Common names"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers, delimiter=";", extrasaction="ignore")
        writer.writeheader()
        for name, typ, ra, dec, majax, minax, vmag, surfbr, common in _FALLBACK_CATALOG:
            writer.writerow({
                "Name":         name,
                "Type":         typ,
                "RA":           ra,
                "Dec":          dec,
                "MajAx":        majax,
                "MinAx":        minax,
                "PosAng":       MESSIER_POSANG.get(_messier_number(common), ""),
                "V-Mag":        vmag   if vmag   != "" else "",
                "SurfBr":       surfbr if surfbr != "" else "",
                "Common names": common,
            })


class AstroApp:
    """Main Tk application — Lightbucket Astro Planner.

    Desktop planner for deep-sky astrophotography sessions.  Holds all
    UI state, equipment inventory, catalog, and the shared Tk root.
    Instantiated once at startup from ``__main__``.

    Tabs (in display order via sidebar)
        Explore          — compare rigs side by side over one target
        Tonight's Plan   — browsing grid + tonight's committed plan,
                            with a collapsible Gantt schedule strip
                            (drag-to-reschedule, reorder tools) + exports;
                            targets are framed in the modal Frame dialog
        Manage Equipment — cameras, telescopes, reducers
        Settings         — observer location, preferences, catalog, NINA
    """

    # ═══════════════════════════════════════════════════════════════════
    # CONSTRUCTION
    # ═══════════════════════════════════════════════════════════════════

    def __init__(self, root):
        """Initialize the app: load data, build UI, schedule deferred startup tasks."""
        self.root = root
        self.root.title(f"Lightbucket Astro Planner · v{__version__}")
        # Windows renders the header bar widgets slightly wider than macOS (the
        # default ttk Windows theme has more generous padding around buttons
        # and the date picker), so the planning-date adjuster gets clipped at
        # 1210px.  Nudge the startup width up on Windows to give it room.
        #
        # The Plan tab's browsing grid (left, one column of target rows) plus
        # its fixed-380px Tonight's Plan rail (right) together need more than
        # either of the widths above — measured at ~1360px of natural content
        # width with realistic scope/camera names, vs. only 1210-1320px of
        # actual window width, so the rail (packed second, after the
        # expanding grid) was getting compressed below its own 380px and
        # clipping its cards. Widened both by the same ~180px the Windows
        # branch already added over the non-Windows one, plus headroom.
        if platform.system() == "Windows":
            self.root.geometry("1500x855")
        else:
            self.root.geometry("1400x855")

        # ── Window icon ──────────────────────────────────────────────────
        # Sets the taskbar / dock / title-bar / alt-tab icon.  Without this
        # the packaged app shows the generic Tk feather icon.  We prefer
        # platform-native formats when available (.ico on Windows, .icns on
        # macOS) and fall back to the PNG logo via iconphoto, which works
        # cross-platform.  All three lookups go through _resource_path so
        # they resolve correctly in dev and in a PyInstaller bundle.
        try:
            ico_path = _resource_path("logo.ico")
            png_path = _resource_path("logo.png")
            if platform.system() == "Windows" and ico_path.exists():
                self.root.iconbitmap(default=str(ico_path))
            elif png_path.exists():
                self._icon_img = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, self._icon_img)
        except (tk.TclError, OSError):
            # Icon assets missing or unusable — the app runs fine without.
            pass
        
        self.data_path = self.get_data_path()
        self.catalog_path = self.data_path.parent / "ngc_catalog.csv"
        self.addendum_path = self.data_path.parent / "ngc_addendum.csv"

        # ── Crash logging ────────────────────────────────────────────────
        # When packaged with --windowed (no console), uncaught exceptions
        # would otherwise disappear silently — the app just closes.  Route
        # both Python-level unhandled exceptions (sys.excepthook) AND Tk
        # widget-callback exceptions (Tk.report_callback_exception, which
        # Tk catches before they reach excepthook) to a log file in the
        # user's data folder.  Testers can share that file for debugging.
        self._install_crash_logger()

        self.first_run = not self.data_path.exists()
        self.data = self.load_data()
        self._gear_backup_done = False
        if self._data_load_warning:
            self.root.after(600, self._show_data_load_warning)

        # Restore saved settings
        global C_VALUE
        _saved_settings = self.data.get("settings", {})
        try:
            _saved_c = int(_saved_settings.get("c_value", C_VALUE))
            if _saved_c > 0:
                C_VALUE = _saved_c
        except (ValueError, TypeError):
            pass
        
        self.targets = {}
        self.common_names_map = {}
        self.searchable_names = []
        self.current_target_info = None  

        # ── Update-checker state ─────────────────────────────────────────
        # Software-update check (GitHub Releases). Its own settings key,
        # deliberately NOT the retired `auto_update` key (which used to mean
        # "re-run the analysis on equipment change"). Defaults to on; users
        # who dislike any network call can turn it off in Settings.
        self.check_updates_enabled = _saved_settings.get("check_for_updates", True)
        self._update_banner   = None   # tk.Frame when the banner is showing
        self._update_info     = None   # dict of the latest release, once fetched
        self._update_checking = False  # guard against overlapping checks

        # Catalog filter state — controls which catalogs are searched.
        # 'Other' covers addendum extras (PGC, ESO, Mel, Barnard, MWSC, HCG,
        # UGC, etc. — ~58 entries that don't carry an NGC/IC/M/C/Sh tag).
        # Persisted to disk; restored each launch.
        self.catalog_filter = _saved_settings.get("catalog_filter") or {
            "NGC": True, "IC": True, "Messier": True,
            "Caldwell": True, "Sharpless": True, "Other": True,
        }
        # Forward-compatibility normalizer: older saved settings may lack
        # newer keys (e.g. 'Other' added later). Default any missing key
        # to True so the user sees everything until they explicitly filter.
        for _cat in ("NGC", "IC", "Messier", "Caldwell", "Sharpless", "Other"):
            self.catalog_filter.setdefault(_cat, True)
        self._unified_filters_popup = None   # Plan tab's consolidated Filters popup (Option C)

        # Tonight's imaging window for the analyzed target — drawn as the
        # start/end markers on the Frame dialog's altitude chart.
        self._last_win_start = None  # imaging window start string (local HH:MM)
        self._last_win_end   = None  # imaging window end string (local HH:MM)

        # Tonight's Plan — list of dicts, one per planned target
        self._plan_entries: list = []

        self._grid_rig_refresh_after_id = None   # debounce id for _schedule_grid_rig_refresh

        # Equipment chips (scope/camera/reduction/filter) are restored from
        # the last-used rig, and Bortle from last session state (it isn't
        # part of a rig), exactly once, on the first refresh_dropdowns()
        # call at startup -- see that method for why this must not repeat.
        self._equipment_chips_restored = False

        # Option lists for the equipment pickers, owned by the app rather
        # than read back out of any one Combobox. The equipment drawer, rig
        # chips and rig-apply logic all read these; refresh_dropdowns() and
        # _refresh_rig_dropdown() keep them current.
        self._scope_names    = []
        self._camera_names   = []
        self._filter_choices = []
        self._rig_names      = []

        # The target the shared analysis path (analyze_framing → Frame
        # dialog chart/FOV, session save) works on. Set via
        # _set_active_target(); read by _analyze_framing_impl.
        self.active_target_id = ""

        # The Frame dialog's widgets, while it is open; None otherwise.
        # The framing/chart drawing code draws into these.
        # See _frame_view_open/_chart_view_open.
        self.preview_canvas = None
        self.alt_canvas     = None
        self._rot_label     = None
        self._zoom_label    = None

        # Plan Gantt drag state
        self._gantt_drag_idx      = None   # plan entry index being dragged
        self._gantt_drag_x0       = None   # mouse x at drag start
        self._gantt_drag_start_h0 = None   # entry start_h at drag start (float hours)
        self._gantt_row_info      = []     # list of (y_top, y_bot, idx, bar_x1, bar_x2, start_h_norm)
        self._gantt_drag_bounds   = {}     # per-row (lo_h, hi_h) drag limits
        self._gantt_ax_start      = None   # axis left edge (float hours)
        self._gantt_ax_range      = None   # axis span (float hours)
        self._gantt_pw            = 0      # plot width pixels
        self._gantt_preview       = None   # auto-schedule preview awaiting Apply
        self._gantt_undo          = []     # [(entries snapshot, plan signature after)]
        self._gantt_frozen_rows   = None   # lane sub-rows held still during a drag
        self._gantt_press_snap    = None   # plan before a drag, for Undo
        self._sidebar_switching   = False  # True while sidebar is initiating a tab switch

        self.setup_header()

        # ── Outer layout: sidebar + content area ──────────────────────────
        self._main_frame = tk.Frame(root, bg="#0e1a28")
        self._main_frame.pack(expand=1, fill="both")

        # Sidebar — narrow icon bar on the left
        self._sidebar = tk.Frame(self._main_frame, bg="#131f2e", width=62)
        self._sidebar.pack(side="left", fill="y")
        self._sidebar.pack_propagate(False)

        # Notebook — hide built-in tab bar, controlled from sidebar
        self.tab_control = ttk.Notebook(self._main_frame)
        self.tab_equip = ttk.Frame(self.tab_control)
        self.tab_plan    = ttk.Frame(self.tab_control)
        self.tab_explore = ttk.Frame(self.tab_control)
        self.tab_settings = ttk.Frame(self.tab_control)

        self.tab_control.add(self.tab_explore, text='Explore')
        self.tab_control.add(self.tab_plan,    text="Tonight's Plan")
        self.tab_control.add(self.tab_equip,   text='Manage Equipment')
        self.tab_control.add(self.tab_settings, text='Settings')
        self.tab_control.pack(expand=1, fill="both")
        self.tab_control.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._build_sidebar()

        self.setup_input_tab()
        self._init_frame_and_equipment_state()
        self.setup_plan_tab()
        self.setup_explore_tab()
        self.setup_settings_tab()
        self._setup_day_styles()   # paint dark bg + white text on tabs before snapshot
        
        self.refresh_inventory_tables()
        self.refresh_dropdowns()
        
        self.root.after(100, self.ensure_catalog_exists)
        self.root.after(200, self.refresh_twilight_header)
        self.root.after(250, self.refresh_moon_header)
        # Snapshot widget colors AND ttk styles AFTER dynamic labels have updated
        self._orig_colors: dict = {}
        self._orig_styles: dict = {}
        self.root.after(350, self._snapshot_original_colors)
        self.root.after(360, self._snapshot_original_styles)
        # Route to Equip tab if inventory is empty — sidesteps a macOS Cocoa
        # Tk paint stall on an empty-state tab at first launch, and lands
        # the user exactly where they need to be to add equipment.
        # Scheduled before show_welcome_message so the dialog appears on
        # top of the Equip tab.
        self.root.after(450, self._route_to_equip_if_empty)
        if self.first_run:
            self.root.after(500, self.show_welcome_message)
        # Kick off background IP-geolocation on launch if no location has
        # been set yet.  Runs off-thread so the UI stays responsive — the
        # main-thread save + header refresh is scheduled back via after().
        self.root.after(600, self._auto_detect_location_if_unset)
        # Update check runs last and off-thread — startup, catalog load, and
        # first paint all finish well before this fires, so a slow or absent
        # network never delays the app becoming usable.
        self.root.after(2500, self._maybe_check_for_updates)

        # macOS Cocoa Tk resets ttk styles when a modal dialog (messagebox)
        # returns focus to the main window.  Bind <FocusIn> on root so we
        # re-apply night mode whenever the app regains focus.
        self._night_reapply_id = None
        self.root.bind("<FocusIn>", self._on_focus_in, add="+")

        # Intercept window close so we can prompt to save the session.
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _route_to_equip_if_empty(self):
        """Switch to the Equip tab if the user has no scopes or cameras.

        Runs early in startup to sidestep a macOS Cocoa Tk paint stall on
        an empty-state tab, and to land the user on the tab they need
        anyway: you can't plan a session without equipment. Only reroutes
        if the inventory is genuinely empty — users with saved gear start
        on Explore (the sidebar's first entry) as usual.
        """
        scopes  = self.data.get("scopes", {})
        cameras = self.data.get("cameras", {})
        if not scopes or not cameras:
            try:
                # Find the Equip entry in the sidebar tab list.  Using
                # _sidebar_select (not tab_control.select directly) so the
                # sidebar highlight tracks the active tab correctly.
                for i, (_, tab, _) in enumerate(self._sidebar_tabs):
                    if tab is self.tab_equip:
                        self._sidebar_select(i)
                        break
            except Exception:
                pass

    def _auto_detect_location_if_unset(self):
        """Fire off a background IP-geolocation lookup if no location is saved.

        Runs on a daemon thread so the 5-second-per-provider timeout in
        ``_autodetect_location`` can't block the UI.  On success, schedules
        the save + header refresh back on the main thread via ``after(0)``.
        On failure, silently leaves the location unset — the user can set
        it manually in Settings whenever they need it.
        """
        lat, lon = self._get_saved_location()
        if lat is not None and lon is not None:
            return   # Already set — respect the user's existing value
        self._detect_location_async(
            lambda la, lo: self._save_detected_location(la, lo) if la is not None else None)

    def _detect_location_async(self, on_done):
        """Run the IP-geolocation lookup on a background thread and call
        ``on_done(lat, lon)`` back on the UI thread ((None, None) on failure).
        Only one lookup runs at a time; a second request while one is in
        flight is added to its callbacks."""
        waiting = self.__dict__.setdefault("_detect_callbacks", [])
        waiting.append(on_done)
        if len(waiting) > 1:
            return   # a lookup is already running — it will call us too

        def _bg():
            lat, lon = self._autodetect_location()

            def _deliver():
                callbacks = list(self._detect_callbacks)
                self._detect_callbacks.clear()
                for cb in callbacks:
                    cb(lat, lon)
            self.root.after(0, _deliver)

        threading.Thread(target=_bg, daemon=True).start()

    def _save_detected_location(self, lat, lon):
        """Save an IP-detected location as the observer location — unless the
        user has entered one meanwhile — and refresh everything that uses it.
        Returns True if it was saved."""
        existing_lat, _ = self._get_saved_location()
        if existing_lat is not None:
            return False
        self.data["location"] = {"lat": lat, "lon": lon}
        self._persist_data()
        self.refresh_twilight_header()
        self.refresh_moon_header()
        self._refresh_visible_grid()
        # If the Settings tab was already built, update its fields too.
        try:
            if hasattr(self, "_settings_lat_var"):
                self._settings_lat_var.set(f"{lat:.4f}")
                self._settings_lon_var.set(f"{lon:.4f}")
            if hasattr(self, "_settings_loc_status"):
                self._settings_loc_status.config(
                    text="✅ Estimated from IP — verify in Settings",
                    foreground="#f59e0b")
        except Exception:
            pass
        return True

    def show_welcome_message(self):
        """Pop up the first-run welcome message directing the user to Manage Equipment."""
        messagebox.showinfo("Welcome!", 
            "Welcome to Lightbucket Astro Planner!\n\n"
            "Your inventory is currently empty. Add at least one camera and "
            "one telescope on this tab to get started, then switch to the "
            "Explore or Tonight's Plan tab to begin planning a session.\n\n"
            "Your observer location is being estimated from your IP address "
            "in the background — you can verify or change it on the Settings "
            "tab.\n\n"
            "Tip: if the entry fields below appear blank, click once in this "
            "tab to activate them.")
        # Kick the currently-visible tab's widgets after the dialog closes.
        # This paints Canvas/Text widgets reliably; Entry/Treeview widgets
        # on Cocoa Tk occasionally still require a click (see docstring
        # in _kick_paint) — the welcome hint above covers that case.
        try:
            current = self.tab_control.select()
            if current == str(self.tab_equip):
                self.root.after(100, self._kick_equip_paint)
            elif current == str(self.tab_explore):
                self.root.after(100, self._kick_explore_paint)
        except Exception:
            pass

    def _plan_target_count(self, entries=None):
        """Targets in the plan — one target on one rig counts once, however
        many filter rows it has."""
        return len(self._group_plan_entries(self._plan_entries if entries is None else entries))

    def _on_close(self):
        """Handle the window-close event — prompt to save the session if plan has entries."""
        if self._plan_entries:
            resp = messagebox.askyesnocancel(
                "Save Session?",
                f"Tonight's plan has {self._plan_target_count()} target(s).\n\n"
                "Would you like to save the session before closing?")
            if resp is None:
                # Cancel — don't close
                return
            if resp:
                # Yes — save; abort close if user cancels the file picker or save fails
                if not self._save_session_as():
                    return
        self._close_skymap()
        self.root.destroy()

    def _close_skymap(self):
        """Close the sky-map viewer window when the planner exits.

        The local static server runs in a daemon thread and stops with the
        process, but the viewer is an independent child process, so it must be
        terminated explicitly or it would outlive the planner.
        """
        proc = getattr(self, "_skymap_proc", None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._skymap_proc = None

    # ═══════════════════════════════════════════════════════════════════
    # SIDEBAR NAVIGATION
    # ═══════════════════════════════════════════════════════════════════

    def _build_sidebar(self):
        """Build the vertical icon sidebar that replaces horizontal notebook tabs."""
        SB_BG = "#131f2e"

        self._sidebar_btns = []
        self._sidebar_active_idx = 0

        # Tab mapping: (label, tab_frame, icon_name)
        # Explore is first — and therefore the tab selected at startup by
        # the _sidebar_select(0) call below.
        self._sidebar_tabs = [
            ("Explore",  self.tab_explore, "compass"),
            ("Tonight's\nPlan",  self.tab_plan,    "moon"),
            ("Equip",    self.tab_equip,   "telescope"),
        ]
        self._sidebar_settings_tab = ("Settings", self.tab_settings, "gear")

        top_frame = tk.Frame(self._sidebar, bg=SB_BG)
        top_frame.pack(side="top", fill="x", pady=(10, 0))

        for i, (label, tab, icon) in enumerate(self._sidebar_tabs):
            btn_frame = tk.Frame(top_frame, bg=SB_BG, cursor="hand2")
            btn_frame.pack(pady=2, padx=6)

            icon_cv = tk.Canvas(btn_frame, width=50, height=50,
                                bg=SB_BG, highlightthickness=0, cursor="hand2")
            icon_cv.pack()

            # Store references
            self._sidebar_btns.append((icon_cv, btn_frame, label, icon, tab, i))

            # Bind click
            for w in (icon_cv, btn_frame):
                w.bind("<Button-1>", lambda e, idx=i: self._sidebar_select(idx))

        # Settings button at bottom
        bot_frame = tk.Frame(self._sidebar, bg=SB_BG)
        bot_frame.pack(side="bottom", fill="x", pady=(0, 10))
        settings_frame = tk.Frame(bot_frame, bg=SB_BG, cursor="hand2")
        settings_frame.pack(pady=2, padx=6)
        settings_cv = tk.Canvas(settings_frame, width=50, height=50,
                                bg=SB_BG, highlightthickness=0, cursor="hand2")
        settings_cv.pack()
        settings_idx = len(self._sidebar_tabs)
        self._sidebar_btns.append((settings_cv, settings_frame,
                                   self._sidebar_settings_tab[0],
                                   self._sidebar_settings_tab[1],
                                   self._sidebar_settings_tab[2],
                                   settings_idx))
        for w in (settings_cv, settings_frame):
            w.bind("<Button-1>", lambda e, idx=settings_idx: self._sidebar_select(idx))

        self._sidebar_draw_all()
        # Select first tab
        self._sidebar_select(0)

    def _sidebar_draw_btn(self, i):
        """Redraw a single sidebar button by index."""
        nm = getattr(self, "night_mode", False)
        SB_BG = "#1a0000" if nm else "#131f2e"
        SB_ACTIVE = "#cc0000" if nm else "#38bdf8"
        SB_ICON_FG = "#882222" if nm else "#7eb8d4"
        R = 8

        btn_data = self._sidebar_btns[i]
        cv = btn_data[0]
        if i < len(self._sidebar_tabs):
            label, tab, icon = self._sidebar_tabs[i]
        else:
            label, tab, icon = self._sidebar_settings_tab
        is_active = (i == self._sidebar_active_idx)

        cv.delete("all")
        cv.configure(bg=SB_BG)
        W, H = 50, 50

        if is_active:
            cv.create_oval(0, 0, 2*R, 2*R, fill=SB_ACTIVE, outline="")
            cv.create_oval(W-2*R, 0, W, 2*R, fill=SB_ACTIVE, outline="")
            cv.create_oval(0, H-2*R, 2*R, H, fill=SB_ACTIVE, outline="")
            cv.create_oval(W-2*R, H-2*R, W, H, fill=SB_ACTIVE, outline="")
            cv.create_rectangle(R, 0, W-R, H, fill=SB_ACTIVE, outline="")
            cv.create_rectangle(0, R, W, H-R, fill=SB_ACTIVE, outline="")
            icon_color = "#0e1a28" if not nm else "#1a0000"
            label_color = icon_color
            bg_fill = SB_ACTIVE
        else:
            icon_color = SB_ICON_FG
            label_color = SB_ICON_FG
            bg_fill = SB_BG

        # Draw line-art icon
        cx, cy_icon = W // 2, H // 2 - 6
        self._sidebar_draw_icon(cv, icon, icon_color, cx, cy_icon, bg_fill)

        # Label below icon — shift up slightly for multi-line labels so
        # the second line doesn't bleed past the canvas into the next button.
        _label_y = H // 2 + (13 if "\n" in label else 17)
        cv.create_text(W // 2, _label_y, text=label,
                       fill=label_color, font=("Helvetica", 8), justify="center")

    def _sidebar_draw_icon(self, cv, icon_name, color, cx, cy, bg_fill):
        """Draw a line-art icon centered at (cx, cy) on the given canvas."""
        if icon_name == "moon":
            # Crescent moon with stars
            cv.create_oval(cx-9, cy-9, cx+5, cy+9, outline=color, width=1.5)
            # Overlay to carve crescent
            cv.create_oval(cx-3, cy-10, cx+11, cy+10, fill=bg_fill, outline=bg_fill)
            # Stars
            cv.create_oval(cx+6, cy-7, cx+8, cy-5, fill=color, outline="")
            cv.create_oval(cx+3, cy-11, cx+5, cy-9, fill=color, outline="")

        elif icon_name == "telescope":
            # Telescope on mount — lens, tube, tripod legs, crossbar
            cv.create_oval(cx-4, cy-11, cx+4, cy-4, outline=color, width=1.5)
            cv.create_line(cx, cy-4, cx, cy+2, fill=color, width=1.5)
            cv.create_line(cx, cy+2, cx-7, cy+11, fill=color, width=1.5)
            cv.create_line(cx, cy+2, cx+7, cy+11, fill=color, width=1.5)
            cv.create_line(cx-4, cy+7, cx+4, cy+7, fill=color, width=1.5)

        elif icon_name == "compass":
            # Compass — outer ring, cardinal ticks, needle (two opposed
            # triangles) angled NE/SW to suggest exploration.
            cv.create_oval(cx-9, cy-9, cx+9, cy+9, outline=color, width=1.5)
            for angle_deg in (0, 90, 180, 270):
                rad = math.radians(angle_deg)
                x1 = cx + 9 * math.cos(rad)
                y1 = cy + 9 * math.sin(rad)
                x2 = cx + 12 * math.cos(rad)
                y2 = cy + 12 * math.sin(rad)
                cv.create_line(x1, y1, x2, y2, fill=color, width=1.5)
            # Needle: NE half filled, SW half outline
            cv.create_polygon(cx+5, cy-5, cx-1, cy+2, cx-2, cy-2,
                              fill=color, outline=color)
            cv.create_polygon(cx-5, cy+5, cx+1, cy-2, cx+2, cy+2,
                              fill="", outline=color)

        elif icon_name == "gear":
            # Gear cog — inner circle + radiating teeth
            cv.create_oval(cx-4, cy-4, cx+4, cy+4, outline=color, width=1.5)
            for angle_deg in range(0, 360, 45):
                rad = math.radians(angle_deg)
                x1 = cx + 6 * math.cos(rad)
                y1 = cy + 6 * math.sin(rad)
                x2 = cx + 10 * math.cos(rad)
                y2 = cy + 10 * math.sin(rad)
                cv.create_line(x1, y1, x2, y2, fill=color, width=2.5,
                               capstyle="round")

    def _sidebar_draw_all(self):
        """Redraw all sidebar buttons with current active state."""
        for i in range(len(self._sidebar_btns)):
            self._sidebar_draw_btn(i)

    def _sidebar_select(self, idx):
        """Select a sidebar tab by index, updating the Notebook and sidebar visuals."""
        old_idx = self._sidebar_active_idx
        if idx == old_idx:
            return  # already active — no-op
        self._sidebar_active_idx = idx

        # Only redraw the two changed buttons, not the whole sidebar
        self._sidebar_draw_btn(old_idx)
        self._sidebar_draw_btn(idx)

        # Flag so _on_tab_changed doesn't redundantly redraw sidebar
        self._sidebar_switching = True
        if idx < len(self._sidebar_tabs):
            _, tab, _ = self._sidebar_tabs[idx]
        else:
            _, tab, _ = self._sidebar_settings_tab
        self.tab_control.select(tab)
        self._sidebar_switching = False

    # ═══════════════════════════════════════════════════════════════════
    # DATA STORAGE (JSON gear file + NGC catalog)
    # ═══════════════════════════════════════════════════════════════════

    def get_data_path(self):
        """Return the path to astro_gear.json, creating the parent folder if needed."""
        base_dir = Path(os.getenv('LOCALAPPDATA')) / "LightbucketAstroPlanner" if platform.system() == "Windows" else Path.home() / "LightbucketAstroPlanner"
        base_dir.mkdir(parents=True, exist_ok=True)
        return base_dir / "astro_gear.json"

    def _install_crash_logger(self):
        """Route uncaught exceptions to ``<data_dir>/crash.log``.

        Two hooks are installed because they catch different failure modes:

          * ``sys.excepthook`` — catches exceptions that bubble out of the
            main thread's call stack (e.g. a crash during startup, or in
            code invoked from mainloop but not wrapped in a Tk callback).

          * ``threading.excepthook`` — exceptions in background threads
            (add-to-plan calculations, sky-image downloads, catalog scans),
            which otherwise only reach a console the packaged app hasn't got.

          * ``tk.Tk.report_callback_exception`` — Tk catches exceptions
            raised by widget callbacks (button ``command=``, ``bind``
            handlers, ``after`` callbacks) internally and prints them to
            stderr, so they never reach ``sys.excepthook``.  Overriding
            this on the root instance redirects them to our log instead.

        Errors from the logger itself are swallowed — we don't want a
        write failure in the crash handler to mask the original crash.
        """
        log_path = self.data_path.parent / "crash.log"
        self._crash_log_path = log_path
        self._crash_toast_shown = False

        def _write(exc_type, exc_value, tb, source):
            try:
                # keep it small: roll over to crash.log.1 past 512 KB
                if log_path.exists() and log_path.stat().st_size > 512 * 1024:
                    os.replace(log_path, log_path.with_name("crash.log.1"))
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write("=" * 72 + "\n")
                    f.write(f"{datetime.now().isoformat(timespec='seconds')}  "
                            f"[{source}]  {platform.system()} "
                            f"Python {sys.version.split()[0]}  "
                            f"Lightbucket Astro Planner v{__version__}\n")
                    traceback.print_exception(exc_type, exc_value, tb, file=f)
                    f.write("\n")
            except Exception:
                pass
            # Say so once per session, so a tester knows there's a file to send
            if not self._crash_toast_shown:
                self._crash_toast_shown = True
                try:
                    self.root.after(0, lambda: self._show_toast(
                        "Something went wrong — details saved to crash.log "
                        "(⋯ → Open Data Folder)"))
                except Exception:
                    pass

        def _sys_hook(exc_type, exc_value, tb):
            _write(exc_type, exc_value, tb, "sys.excepthook")
            # Preserve the default behavior in dev so tracebacks still
            # appear on the console when running from a terminal.
            sys.__excepthook__(exc_type, exc_value, tb)

        def _tk_hook(exc_type, exc_value, tb):
            _write(exc_type, exc_value, tb, "tk.callback")

        def _thread_hook(args):
            # background jobs: add-to-plan maths, sky-image downloads, scans
            if args.exc_type is SystemExit:
                return
            _write(args.exc_type, args.exc_value, args.exc_traceback,
                   f"thread {getattr(args.thread, 'name', '?')}")
            sys.__stderr__ and traceback.print_exception(
                args.exc_type, args.exc_value, args.exc_traceback, file=sys.__stderr__)

        sys.excepthook = _sys_hook
        self.root.report_callback_exception = _tk_hook
        threading.excepthook = _thread_hook

    @staticmethod
    def _download_file(url, dest, timeout):
        """Download ``url`` to ``dest`` via a temp file, with a network
        timeout. A failed or partial download never leaves ``dest`` behind."""
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".part")
        try:
            with _urlopen(url, timeout, insecure_fallback=True) as resp, open(tmp, "wb") as out:
                shutil.copyfileobj(resp, out)
            os.replace(tmp, dest)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def ensure_catalog_exists(self, on_done=None):
        """Download the NGC catalog if missing, else fall back to the built-in Messier list.

        Also downloads the OpenNGC addendum (small file containing notable
        objects outside NGC/IC — supplies C9/C14/C41/C99 plus M40 and the
        Pleiades).  During the same one-time download pass, Messier AND
        Caldwell cross-references are written into the main NGC.csv's
        Common-names column so the existing alias system surfaces them
        automatically on every subsequent load.

        Network work runs on a background thread with timeouts, so a slow
        or dead connection never freezes the window; the catalog is loaded
        (and ``on_done`` called) back on the UI thread.
        """
        need_main = not self.catalog_path.exists()
        need_addendum = not self.addendum_path.exists()
        if not need_main and not need_addendum:
            self.load_target_catalog()
            if on_done:
                on_done()
            return
        if getattr(self, "_catalog_download_running", False):
            return
        self._catalog_download_running = True
        if need_main and hasattr(self, "_grid_hint_var"):
            self._grid_hint_var.set("Downloading the NGC/IC catalog (first run only)…")

        def _work():
            status, err = ("ok", None)
            if need_main:
                status, err = self._download_main_catalog()
            if need_addendum:
                # Failure is non-fatal: only 64 objects involved, and the only
                # observably-missing Caldwell entries without it are C9/C14/C41/C99.
                try:
                    self._download_file(ADDENDUM_URL, self.addendum_path, timeout=30)
                except Exception:   # noqa: BLE001 — catalog still works without it
                    pass
            self.root.after(0, lambda: self._finish_catalog_download(status, err, on_done))

        threading.Thread(target=_work, daemon=True).start()

    def _finish_catalog_download(self, status, err, on_done):
        """UI-thread half of ensure_catalog_exists: report, then load."""
        self._catalog_download_running = False
        if status == "error":
            messagebox.showerror("Catalog Error", f"Could not load catalog:\n{err}")
            return
        if status == "fallback":
            messagebox.showwarning(
                "Offline — Limited Catalog",
                "The full NGC catalog could not be downloaded.\n\n"
                "A built-in catalog of all 110 Messier objects has been "
                "loaded so you can still plan sessions.\n\n"
                "Connect to the internet and restart the app to download "
                "the full 13,000-object NGC/IC catalog.")
        self.load_target_catalog()
        # The grid may have scanned an empty catalog while this downloaded.
        self._refresh_visible_grid()
        if on_done:
            on_done()

    def _download_main_catalog(self):
        """Background-thread body: fetch NGC.csv and inject Messier/Caldwell
        names. Returns (status, error) — "ok", "fallback" or "error"."""
        try:
            self._download_file(NGC_URL, self.catalog_path, timeout=60)

            # Messier numbers come from OpenNGC's own "M" column. The SEDS
            # cross-reference page is only a supplement now, so the catalog
            # no longer depends on that site being up.
            messier_map = {}
            try:
                with _urlopen(MESSIER_XREF_URL, 20, insecure_fallback=True) as response:
                    html = response.read().decode('utf-8', errors='ignore')
                xref_matches = re.findall(r'M\s*(\d+).*?(NGC|IC)\s*(\d+)', html, re.DOTALL | re.IGNORECASE)
                messier_map = {f"{c.upper()}{int(n)}": f"M{m}" for m, c, n in xref_matches}
            except Exception:   # noqa: BLE001 — OpenNGC's M column covers it
                pass

            # Caldwell xref map: same lookup-key shape as messier_map.
            # Keys look like "NGC188" or "IC342", values like "C1".
            caldwell_map = {}
            for c_num, ref in CALDWELL_TABLE:
                m = re.match(r'([A-Z]+)\s*(\d+)', ref.upper())
                if m:
                    caldwell_map[f"{m.group(1)}{int(m.group(2))}"] = f"C{c_num}"

            updated_rows = []
            with open(self.catalog_path, 'r', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f, delimiter=';')
                fieldnames = reader.fieldnames
                for row in reader:
                    match = re.match(r'([A-Z]+)\s*(\d+)', row['Name'].strip().upper())
                    if match:
                        cat_type, cat_num = match.groups()
                        lookup_key = f"{cat_type}{int(cat_num)}"
                        existing_common = row.get('Common names', '').strip()
                        existing_upper = existing_common.upper()

                        # Inject Messier designation if applicable
                        m_designation = None
                        m_col = (row.get('M') or '').strip()
                        if m_col.isdigit():
                            m_designation = f"M{int(m_col)}"
                        elif lookup_key in messier_map:
                            m_designation = messier_map[lookup_key]
                        if m_designation and m_designation.upper() not in existing_upper.split("; "):
                            existing_common = f"{existing_common}{'; ' if existing_common else ''}{m_designation}"
                            existing_upper = existing_common.upper()

                        # Inject Caldwell designation if applicable
                        if lookup_key in caldwell_map:
                            c_designation = caldwell_map[lookup_key]
                            if c_designation.upper() not in existing_upper:
                                existing_common = f"{existing_common}{'; ' if existing_common else ''}{c_designation}"

                        row['Common names'] = existing_common
                    updated_rows.append(row)

            tmp = self.catalog_path.with_name(self.catalog_path.name + ".tmp")
            with open(tmp, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=';')
                writer.writeheader()
                writer.writerows(updated_rows)
            os.replace(tmp, self.catalog_path)
            return "ok", None

        except Exception:   # noqa: BLE001
            # ── Download failed — write the built-in Messier fallback ─────
            # Delete any partial download so we don't leave a corrupt file.
            try:
                self.catalog_path.unlink(missing_ok=True)
            except Exception:
                pass
            try:
                _write_fallback_catalog(self.catalog_path)
            except Exception as e:  # noqa: BLE001
                return "error", e
            return "fallback", None

    # Current gear-file schema version.  Bump this and add a new migration
    # step in _migrate_data whenever the shape of astro_gear.json changes.
    _DATA_SCHEMA = 8

    def _gear_backup_path(self):
        """Path of the backup copy of the gear file (astro_gear.json.bak)."""
        return self.data_path.with_name(self.data_path.name + ".bak")

    def _read_gear_file(self, path):
        """Read + migrate one gear file. Raises on any parse/shape problem."""
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("gear file is not a JSON object")
        return self._migrate_data(data)

    def load_data(self):
        """Load the gear JSON file, applying schema migrations.

        A file that can't be read is never silently replaced by an empty
        default (the next save would then overwrite the user's equipment):
          1. the unreadable file is copied aside as astro_gear.corrupt-<time>.json,
          2. the backup (astro_gear.json.bak) is tried,
          3. only if that also fails does the app start empty.
        Either way ``self._data_load_warning`` is set and shown to the user
        once the window is up (see _show_data_load_warning).
        """
        self._data_load_warning = None
        if not self.data_path.exists():
            return self._empty_data()
        try:
            return self._read_gear_file(self.data_path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError,
                KeyError, TypeError, ValueError, AttributeError) as err:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            aside = self.data_path.with_name(f"astro_gear.corrupt-{stamp}.json")
            try:
                shutil.copy2(self.data_path, aside)
            except OSError:
                aside = None
            kept = f"\n\nThe unreadable file was kept as:\n{aside}" if aside else ""
            bak = self._gear_backup_path()
            if bak.exists():
                try:
                    data = self._read_gear_file(bak)
                    self._data_load_warning = (
                        "Your equipment file could not be read, so the backup "
                        f"copy was loaded instead.\n\nDetail: {err}{kept}")
                    return data
                except (OSError, UnicodeDecodeError, json.JSONDecodeError,
                        KeyError, TypeError, ValueError, AttributeError):
                    pass
            self._data_load_warning = (
                "Your equipment file could not be read and no usable backup "
                "was found, so the app started with empty equipment.\n\n"
                f"Detail: {err}{kept}")
            return self._empty_data()

    def _show_data_load_warning(self):
        """Tell the user (once, after the window appears) that the gear
        file had to be recovered — see load_data."""
        msg = getattr(self, "_data_load_warning", None)
        if msg:
            self._data_load_warning = None
            messagebox.showwarning("Equipment file problem", msg)

    @staticmethod
    def _empty_data():
        """Return the canonical empty gear-file structure with current schema version."""
        return {
            "schema":       AstroApp._DATA_SCHEMA,
            "cameras":      {},
            "scopes":       {},
            "location":     {"lat": None, "lon": None},
            "locations":    [],
            "active_location": "",
            "session":      {},
            "nina_filters": {},
            "filter_sets":  {},
            "settings":     {"rigs": [], "active_rig": ""},
        }

    @staticmethod
    def _migrate_data(data):
        """Apply forward migrations so older gear files work with the current app.

        Each migration is guarded by a version check, runs in order, and bumps
        the schema number so the same migration is never applied twice.

        Migration history
        -----------------
        schema 0 → 1  (Beta1)
            • Rename ``eff_fl`` → ``native_fl`` in scope records
            • Ensure ``location``, ``session``, ``nina_filters``, ``settings``
              top-level keys exist
            • Stamp ``schema: 1``
        schema 1 → 2  (Beta4_5)
            • Add ``settings["rigs"]`` (list) and ``settings["active_rig"]`` (str)
              for named rig presets
            • Stamp ``schema: 2``
        schema 2 → 3  (Beta4_5)
            • Rewrite filter_mode strings from ``"Narrowband (Xnm)"`` to
              ``"NB (Xnm)"`` in the saved session and all rig snapshots
              (UI dropdown was abbreviated to free up row space)
            • Stamp ``schema: 3``
        schema 3 → 4  (Beta4_5)
            • Rewrite filter_mode strings from ``"None (Luminance)"`` to
              ``"Mono Lum"`` in the saved session and all rig snapshots
              (UI dropdown was further abbreviated to fit one row on macOS)
            • Stamp ``schema: 4``
        schema 4 → 5  (Beta4_5)
            • Blank the ``filter`` field on rig snapshots whose camera is a
              color sensor — the filter dropdown is hidden for color cameras
              so any non-empty value stored there is a stale leftover from
              the StringVar before the camera was switched.
            • Stamp ``schema: 5``
        schema 5 → 6  (named locations)
            • Add top-level ``locations`` (list) and ``active_location`` (str)
              for named location profiles; fold the existing single
              ``location`` into a default "Home" profile.
            • Stamp ``schema: 6``
        schema 6 → 7  (Filter Manager)
            • Add top-level ``filters`` dict — {name: {"type": "narrowband"|
              "lrgb", "bandwidth_nm": float}} — replacing the old model
              where every narrowband filter shared one global
              ``nina_filters["bandwidth_nm"]``. Seeded from whatever
              ``nina_filters`` already had (same bandwidth applied to each
              imported narrowband name — the best available starting point;
              refine per-filter afterward in the new manager), or from
              Ha/OIII/SII @ 7nm + L/R/G/B if nothing was ever imported, so
              no existing install loses its narrowband/LRGB options.
            • Stamp ``schema: 7``
        schema 7 → 8  (Filter Sets)
            • Replace the flat ``filters`` dict (one bandwidth per
              individual narrowband filter) with top-level ``filter_sets``
              dict — {name: {"bandwidth_nm": float|None, "members":
              [{"name": str, "type": "narrowband"|"lrgb"}, ...]}}. A rig now
              points at a whole Filter Set (its filter wheel's contents,
              which may mix narrowband and LRGB channels) instead of one
              filter at a time, so "Add to Tonight" adds every filter the
              set contains in one click. Every filter that existed under
              schema 7 is folded into one set, "My Filters", using the
              bandwidth of its first narrowband entry as that set's shared
              bandwidth (schema 7 rarely had per-filter bandwidths differ in
              practice, so this loses little); any rig that pointed at a
              specific filter or the old generic "LRGB" is repointed at
              "My Filters" (Mono Lum / no-filter rigs are untouched).
            • Stamp ``schema: 8``
        """
        v = data.get("schema", 0)

        if v < 1:
            # ── 0 → 1: rename legacy scope key, ensure top-level sections ──
            if "scopes" in data:
                for scope in data["scopes"].values():
                    if "eff_fl" in scope and "native_fl" not in scope:
                        scope["native_fl"] = scope["eff_fl"]
            data.setdefault("location",     {"lat": None, "lon": None})
            data.setdefault("session",      {})
            data.setdefault("nina_filters", {})
            data.setdefault("settings",     {})
            data["schema"] = 1
            v = 1

        if v < 2:
            # ── 1 → 2: add rig-preset storage ──
            settings = data.setdefault("settings", {})
            settings.setdefault("rigs", [])
            settings.setdefault("active_rig", "")
            data["schema"] = 2
            v = 2

        if v < 3:
            # ── 2 → 3: abbreviate "Narrowband (Xnm)" → "NB (Xnm)" ──
            def _abbrev(fm):
                if isinstance(fm, str) and fm.startswith("Narrowband "):
                    return "NB " + fm[len("Narrowband "):]
                return fm
            sess = data.get("session", {})
            if "filter_mode" in sess:
                sess["filter_mode"] = _abbrev(sess["filter_mode"])
            for rig in data.get("settings", {}).get("rigs", []):
                if "filter" in rig:
                    rig["filter"] = _abbrev(rig["filter"])
            data["schema"] = 3
            v = 3

        if v < 4:
            # ── 3 → 4: abbreviate "None (Luminance)" → "Mono Lum" ──
            sess = data.get("session", {})
            if sess.get("filter_mode") == "None (Luminance)":
                sess["filter_mode"] = "Mono Lum"
            for rig in data.get("settings", {}).get("rigs", []):
                if rig.get("filter") == "None (Luminance)":
                    rig["filter"] = "Mono Lum"
            data["schema"] = 4
            v = 4

        if v < 5:
            # ── 4 → 5: blank filter field on rigs with color cameras ──
            cameras = data.get("cameras", {})
            for rig in data.get("settings", {}).get("rigs", []):
                cam = cameras.get(rig.get("camera", ""), {})
                if cam.get("is_color", True):   # color sensor (or camera missing)
                    rig["filter"] = ""
            data["schema"] = 5
            v = 5

        if v < 6:
            # ── 5 → 6: introduce named location profiles ──
            # Fold any existing single observer location into a default
            # "Home" profile so dark-site travelers can save more sites.
            data.setdefault("locations", [])
            data.setdefault("active_location", "")
            loc = data.get("location", {}) or {}
            if (not data["locations"]
                    and loc.get("lat") is not None and loc.get("lon") is not None):
                data["locations"].append(
                    {"name": "Home", "lat": loc["lat"], "lon": loc["lon"]})
                data["active_location"] = "Home"
            data["schema"] = 6
            v = 6

        if v < 7:
            # ── 6 → 7: introduce a real Filter Manager (data["filters"]) ──
            filters = {}
            nf = data.get("nina_filters", {}) or {}
            nf_bw = nf.get("bandwidth_nm")
            for name in (nf.get("narrowband") or []):
                filters[name] = {"type": "narrowband",
                                  "bandwidth_nm": float(nf_bw) if nf_bw else 7.0}
            for name in (nf.get("lrgb") or []):
                filters[name] = {"type": "lrgb"}
            if not filters:
                filters = {
                    "Ha":   {"type": "narrowband", "bandwidth_nm": 7.0},
                    "OIII": {"type": "narrowband", "bandwidth_nm": 7.0},
                    "SII":  {"type": "narrowband", "bandwidth_nm": 7.0},
                    "L": {"type": "lrgb"}, "R": {"type": "lrgb"},
                    "G": {"type": "lrgb"}, "B": {"type": "lrgb"},
                }
            data["filters"] = filters
            data["schema"] = 7
            v = 7

        if v < 8:
            # ── 7 → 8: replace the flat per-filter dict with Filter Sets ──
            old_filters = data.get("filters", {}) or {}
            filter_sets = {}
            if old_filters:
                members = []
                nb_bw = None
                for fname, finfo in old_filters.items():
                    ftype = finfo.get("type", "lrgb")
                    members.append({"name": fname, "type": ftype})
                    if ftype == "narrowband" and nb_bw is None and finfo.get("bandwidth_nm"):
                        nb_bw = float(finfo["bandwidth_nm"])
                filter_sets["My Filters"] = {"bandwidth_nm": nb_bw, "members": members}
            data["filter_sets"] = filter_sets
            data.pop("filters", None)
            # A rig used to point at one filter (or the old generic "LRGB")
            # — repoint it at the new consolidated set. "Mono Lum"/no-filter
            # rigs need no change.
            default_set_name = "My Filters" if filter_sets else ""
            for rig in data.get("settings", {}).get("rigs", []):
                old_val = rig.get("filter", "")
                if old_val and old_val != "Mono Lum":
                    rig["filter"] = default_set_name
            data["schema"] = 8
            v = 8

        # Future migrations go here:
        # if v < 9:
        #     ...
        #     data["schema"] = 9
        #     v = 9

        return data

    def _persist_data(self):
        """Write self.data to disk with schema stamp — no UI refresh.

        Use this instead of :meth:`save_data` when the caller will handle
        its own UI updates (or when triggering ``refresh_dropdowns`` would
        cause re-entrancy through parameter-change traces).
        """
        self.data["schema"] = self._DATA_SCHEMA
        # Back up the file as it was at launch, once per session, so a bad
        # edit (or a bad write) can always be rolled back by hand.
        if not getattr(self, "_gear_backup_done", False) and self.data_path.exists():
            try:
                shutil.copy2(self.data_path, self._gear_backup_path())
                self._gear_backup_done = True
            except OSError:
                pass
        # Atomic write: a crash mid-write leaves the old file intact
        # instead of a truncated one.
        tmp = self.data_path.with_name(self.data_path.name + ".tmp")
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.data, f, indent=4)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, self.data_path)

    def save_data(self):
        """Persist the gear JSON file, then refresh inventory tables and dropdowns."""
        self._persist_data()
        self.refresh_inventory_tables()
        self.refresh_dropdowns()

    # ═══════════════════════════════════════════════════════════════════
    # HEADER BAR (logo, title, twilight, moon, planning-date picker)
    # ═══════════════════════════════════════════════════════════════════

    def setup_header(self):
        """Build the slim one-line header (Night Strip layout): logo, site and
        sky (Bortle), planning-date stepper, Dusk/Dawn, Moon, Night mode and a
        ⋯ menu. Civil/nautical times and the Moon's age/imaging hint are in
        tooltips. Every widget other code updates (twi_label, twi_date_label,
        bortle_choice/bortle_dropdown, moon_* labels, the date entry, the
        Today button, night_btn) keeps its name."""
        HDR_BG  = "#1e2d3e"   # dark navy
        SEP_COL = "#2e4a63"   # separator / accent-line color
        ACC_FG  = "#7eb8d4"   # light steel-blue for small captions

        wrapper = tk.Frame(self.root, bg=HDR_BG)
        wrapper.pack(fill="x", padx=0, pady=0)
        tk.Frame(wrapper, bg=SEP_COL, height=1).pack(side="bottom", fill="x")

        header = tk.Frame(wrapper, bg=HDR_BG)
        header.pack(fill="x")

        def _sep():
            tk.Frame(header, bg=SEP_COL, width=1).pack(side="left", fill="y", padx=12, pady=10)

        # ── Logo + name ──
        try:
            _logo_path = _resource_path("logo.png")
            if _logo_path.exists():
                img = Image.open(_logo_path).resize((34, 34), Image.Resampling.LANCZOS)
                self.logo_img = ImageTk.PhotoImage(img)
                tk.Label(header, image=self.logo_img, bg=HDR_BG).pack(side="left", padx=(12, 6), pady=6)
        except (OSError, tk.TclError, AttributeError):
            pass
        tk.Label(header, text="LIGHTBUCKET\nASTRO PLANNER", font=("Helvetica", 9, "bold"),
                 justify="left", bg=HDR_BG, fg="#ffffff").pack(side="left", padx=(0, 2))

        # ── Right side (packed first so it anchors right): Night + ⋯ ──
        right_frame = tk.Frame(header, bg=HDR_BG)
        right_frame.pack(side="right", padx=(8, 12))
        self.night_mode = False
        more_btn = tk.Label(right_frame, text="⋯", bg="#2a3f55", fg="#ffffff",
                            font=("Helvetica", 14, "bold"), padx=10, pady=0, cursor="hand2")
        more_btn.pack(side="right", padx=(6, 0))
        more_btn.bind("<Button-1>", lambda e: self._show_header_menu(more_btn))
        self._hdr_menu = None
        self.root.bind("<Button-1>", self._header_menu_outside_click, add="+")
        self.root.bind("<Escape>", self._close_header_menu, add="+")
        self.root.bind("<Configure>", self._header_menu_on_resize, add="+")
        self._more_tip = ToolTip(more_btn, "Open Data Folder · Clear Outside forecast")
        # No tooltip over ⋯ while its menu is open (it would sit on the menu)
        self._more_tip.suppress = lambda: self._hdr_menu is not None
        self.night_btn = ttk.Button(right_frame, text="🔴 Night Mode",
                                    command=self.toggle_night_mode, style="Night.TButton")
        self.night_btn.pack(side="right")
        ToolTip(self.night_btn, "Toggle red night-vision mode to preserve\nyour dark adaptation while observing")

        # ── Site + sky (Bortle) ──
        _sep()
        site_box = tk.Frame(header, bg=HDR_BG)
        site_box.pack(side="left")
        self._hdr_site_lbl = tk.Label(site_box, text="", font=("Helvetica", 10, "bold"),
                                      bg=HDR_BG, fg="#ffffff", anchor="w", cursor="hand2")
        self._hdr_site_lbl.pack(anchor="w")
        self._hdr_site_lbl.bind("<Button-1>", lambda e: self._show_site_menu(self._hdr_site_lbl))
        ToolTip(self._hdr_site_lbl, "Switch observing site —\neach site remembers its sky (Bortle)")
        sky_row = tk.Frame(site_box, bg=HDR_BG)
        sky_row.pack(anchor="w")
        tk.Label(sky_row, text="SKY", font=("Helvetica", 8, "bold"),
                 bg=HDR_BG, fg=ACC_FG).pack(side="left", padx=(0, 4))
        self.bortle_choice = tk.StringVar(value=self.data.get("settings", {}).get(
            "default_bortle", "4 (Rural/Suburban)"))
        self.bortle_dropdown = ttk.Combobox(sky_row, textvariable=self.bortle_choice,
                                             values=list(BORTLE_FACTORS.keys()),
                                             state="readonly", width=18)
        self.bortle_dropdown.pack(side="left")
        ToolTip(self.bortle_dropdown,
                "Sky darkness (Bortle scale) at your site —\n"
                "feeds the exposure recommendation everywhere\n"
                "it's used (Frame dialog, plan, NINA export).")

        # ── Planning date stepper ──
        _sep()
        date_frame = tk.Frame(header, bg=HDR_BG)
        date_frame.pack(side="left")

        def _make_arrow(parent, text, cmd):
            lbl = tk.Label(parent, text=text, bg="#2a3f55", fg="#ffffff",
                           font=("Helvetica", 9, "bold"), padx=6, pady=3, cursor="hand2")
            lbl.bind("<Button-1>",        lambda e: cmd())
            lbl.bind("<Enter>",           lambda e: lbl.configure(bg="#3a5a7a"))
            lbl.bind("<Leave>",           lambda e: lbl.configure(
                                              bg="#2a0000" if self.night_mode else "#2a3f55"))
            lbl.bind("<ButtonRelease-1>", lambda e: lbl.configure(
                                              bg="#2a0000" if self.night_mode else "#2a3f55"))
            return lbl

        self._date_prev_btn = _make_arrow(date_frame, "◀", lambda: self._shift_planning_date(-1))
        self._date_prev_btn.pack(side="left")
        self._date_entry_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        date_entry = tk.Entry(date_frame, textvariable=self._date_entry_var,
                              width=10, font=("Helvetica", 11),
                              bg="#1a2b3c", fg="#ffffff", insertbackground="#ffffff",
                              relief="flat", justify="center")
        date_entry.pack(side="left", padx=3, ipady=3)
        date_entry.bind("<Return>",   lambda e: self._apply_planning_date())
        date_entry.bind("<FocusOut>", lambda e: self._apply_planning_date())
        ToolTip(date_entry, "Planning date — enter YYYY-MM-DD and press Enter\nto plan for another night")
        self._date_next_btn = _make_arrow(date_frame, "▶", lambda: self._shift_planning_date(+1))
        self._date_next_btn.pack(side="left")
        self._today_btn = ttk.Button(date_frame, text="↩ Today",
                   command=self._reset_planning_date,
                   style="NavToday.TButton", cursor="hand2")
        self._today_btn.pack(side="left", padx=(6, 0))
        ToolTip(self._today_btn, "Return to tonight's date")

        # ── Astronomical dark: Dusk / Dawn (civil + nautical in the tooltip) ──
        _sep()
        twi_frame = tk.Frame(header, bg=HDR_BG)
        twi_frame.pack(side="left")
        self.twi_label = tk.Label(twi_frame, text="⏳ Calculating…",
                                  font=("Helvetica", 11, "bold"), bg=HDR_BG, fg="#ffffff", anchor="w")
        self.twi_label.pack(anchor="w")
        self.twi_date_label = tk.Label(twi_frame, text="", font=("Helvetica", 8),
                                       bg=HDR_BG, fg="#a0b8cc", anchor="w")
        self.twi_date_label.pack(anchor="w")
        self._twi_tips = [ToolTip(w, "Astronomical darkness (sun −18°)")
                          for w in (self.twi_label, self.twi_date_label)]

        # ── Moon ──
        _sep()
        moon_frame = tk.Frame(header, bg=HDR_BG)
        moon_frame.pack(side="left")
        self.moon_emoji_label = tk.Label(moon_frame, text="🌑", font=("Helvetica", 18),
                                         bg=HDR_BG, fg="#ffffff")
        self.moon_emoji_label.pack(side="left", padx=(0, 6))
        moon_text = tk.Frame(moon_frame, bg=HDR_BG)
        moon_text.pack(side="left")
        self.moon_name_label = tk.Label(moon_text, text="", font=("Helvetica", 10, "bold"),
                                        bg=HDR_BG, fg="#ffffff", anchor="w")
        self.moon_name_label.pack(anchor="w")
        self.moon_riseset_label = tk.Label(moon_text, text="", font=("Helvetica", 8),
                                           bg=HDR_BG, fg="#aaddff", anchor="w")
        self.moon_riseset_label.pack(anchor="w")
        # Age / "Full in N d" / imaging hint: kept for refresh_moon_header,
        # shown as the moon block's tooltip rather than a third line.
        self.moon_detail_label = tk.Label(moon_text, text="", bg=HDR_BG)
        self._moon_tips = [ToolTip(w, "") for w in (self.moon_emoji_label,
                                                    self.moon_name_label,
                                                    self.moon_riseset_label)]

    def _show_header_menu(self, anchor):
        """⋯ in the header: the less-used header actions, in a small
        app-drawn panel (macOS draws tk.Menu natively and ignores its
        colors, so a real menu stayed light in night mode). The panel lives
        inside the main window rather than in a window of its own — on
        macOS a separate window got buried behind the main one the moment
        ⋯'s tooltip closed. Clicking ⋯ again, clicking elsewhere in the
        window, resizing it, or Esc closes it."""
        if self._close_header_menu():
            return                                   # ⋯ toggles it shut
        nm = self.night_mode
        bg, fg, hov, edge = (("#1a0000", "#cc0000", "#3a0000", "#4a1010") if nm
                             else ("#1a2b3c", "#ffffff", "#3a5a7a", "#2e4a63"))
        if getattr(self, "_more_tip", None):
            self._more_tip._hide()
        pop = tk.Frame(self.root, bg=edge)
        inner = tk.Frame(pop, bg=bg)
        inner.pack(padx=1, pady=1)
        for text, cmd in (("📁  Open Data Folder", self.open_data_folder),
                          ("🌤  Clear Outside forecast", self.open_clearoutside)):
            item = tk.Label(inner, text=text, bg=bg, fg=fg, anchor="w", cursor="hand2",
                            font=("Helvetica", 10), padx=14, pady=7)
            item.pack(fill="x")
            item.bind("<Enter>", lambda e, w=item: w.config(bg=hov))
            item.bind("<Leave>", lambda e, w=item: w.config(bg=bg))
            item.bind("<Button-1>", lambda e, c=cmd: (self._close_header_menu(), c()))
        pop.update_idletasks()
        # Right-aligned under ⋯, in the main window's own coordinates
        x = (anchor.winfo_rootx() - self.root.winfo_rootx()
             + anchor.winfo_width() - pop.winfo_reqwidth())
        y = anchor.winfo_rooty() - self.root.winfo_rooty() + anchor.winfo_height() + 2
        pop.place(x=max(0, x), y=y)
        pop.lift()                                   # above the tabs it floats over
        self._hdr_menu = pop
        self._hdr_menu_anchor = anchor
        self._hdr_menu_size = (self.root.winfo_width(), self.root.winfo_height())

    def _show_site_menu(self, anchor):
        """⌖ site in the header: switch saved sites (each with its Bortle),
        or open Manage sites. Same popup look and closing rules as ⋯."""
        if self._close_header_menu():
            return
        names = self._location_names()
        nm = self.night_mode
        bg, fg, hov, edge, dim, on = (("#1a0000", "#cc0000", "#3a0000", "#4a1010", "#882222", "#2a0000")
                                      if nm else ("#1a2b3c", "#ffffff", "#3a5a7a", "#2e4a63",
                                                  "#8ea3b8", "#2c4a66"))
        pop = tk.Frame(self.root, bg=edge)
        inner = tk.Frame(pop, bg=bg)
        inner.pack(padx=1, pady=1)
        active = self.data.get("active_location", "")

        def item(text, sub, cmd, cur=False, color=None):
            row = tk.Frame(inner, bg=on if cur else bg, cursor="hand2")
            row.pack(fill="x")
            a = tk.Label(row, text=text, bg=row["bg"], fg=color or fg, anchor="w",
                         font=("Helvetica", 10, "bold" if sub else "normal"), padx=12, pady=6)
            a.pack(side="left")
            b = None
            if sub:
                b = tk.Label(row, text=sub, bg=row["bg"], fg=dim, font=("Helvetica", 9), padx=12)
                b.pack(side="right")
            base = row["bg"]
            for w in [row, a] + ([b] if b else []):
                w.bind("<Enter>", lambda e, ws=(row, a, b): [x.config(bg=hov) for x in ws if x])
                w.bind("<Leave>", lambda e, ws=(row, a, b), c=base: [x.config(bg=c) for x in ws if x])
                w.bind("<Button-1>", lambda e, c=cmd: (self._close_header_menu(), c()))

        for n in names:
            p = self._find_location(n) or {}
            bk = (p.get("bortle") or self.data.get("settings", {}).get("default_bortle", "4")).split()[0]
            try:
                where = f"{float(p.get('lat')):.2f}, {float(p.get('lon')):.2f}"
            except (TypeError, ValueError):
                where = ""
            item(("✓ " if n == active else "   ") + n, f"Bortle {bk}" + (f" · {where}" if where else ""),
                 lambda n=n: self._switch_site(n), cur=(n == active))
        if not names:
            item("No saved sites yet — save one in Settings", "", lambda: self._sidebar_select(3),
                 color=dim)
        tk.Frame(inner, bg=edge, height=1).pack(fill="x")
        item("⚙ Manage sites…", "", self._open_manage_locations_dialog,
             color="#cc0000" if nm else "#7eb8d4")
        pop.update_idletasks()
        x = anchor.winfo_rootx() - self.root.winfo_rootx()
        y = anchor.winfo_rooty() - self.root.winfo_rooty() + anchor.winfo_height() + 4
        pop.place(x=max(0, x - 4), y=y)
        pop.lift()
        self._hdr_menu = pop
        self._hdr_menu_anchor = anchor
        self._hdr_menu_size = (self.root.winfo_width(), self.root.winfo_height())

    def _switch_site(self, name):
        """Header site switcher picked a site: make it active (its Bortle
        comes with it) and refresh what depends on where you are."""
        lat, lon = self._apply_location(name)
        if lat is None:
            return
        if hasattr(self, "_settings_loc_status"):
            try:
                self._settings_loc_status.config(text=f"✅ Active location: {name}",
                                                 foreground="#4caf50")
            except tk.TclError:
                pass
        self._refresh_visible_grid()
        self._refresh_plan_tree()
        self._show_toast(f"Site: {name} · Bortle {self.bortle_choice.get().split()[0]}")

    def _close_header_menu(self, event=None):
        """Close the ⋯ popup if it's open; True if it was."""
        pop = getattr(self, "_hdr_menu", None)
        self._hdr_menu = None
        if pop is None:
            return False
        try:
            pop.destroy()
        except tk.TclError:
            return False
        return True

    def _header_menu_outside_click(self, event):
        """A click anywhere in the main window outside ⋯ and its menu
        closes the menu."""
        pop = getattr(self, "_hdr_menu", None)
        if pop is None or event.widget is getattr(self, "_hdr_menu_anchor", None):
            return
        if str(event.widget).startswith(str(pop)):
            return                                   # a click on the menu itself
        self._close_header_menu()

    def _header_menu_on_resize(self, event):
        """⋯ moves with the window's right edge, so a resize closes its menu."""
        if event.widget is self.root and getattr(self, "_hdr_menu", None) is not None:
            if (event.width, event.height) != getattr(self, "_hdr_menu_size", None):
                self._close_header_menu()

    def _apply_planning_date(self):
        """Parse the date entry and set the global planning date, then refresh everything.
        Only triggers a refresh if the date actually changed — prevents the FocusOut
        binding from running a full analyze_framing on every tab switch."""
        global _PLANNING_DATE
        old_effective = _PLANNING_DATE or datetime.now().date()
        raw = self._date_entry_var.get().strip()
        try:
            parsed = date.fromisoformat(raw)
            _PLANNING_DATE = parsed
            self._date_entry_var.set(parsed.strftime("%Y-%m-%d"))
        except ValueError:
            active = _PLANNING_DATE or datetime.now().date()
            self._date_entry_var.set(active.strftime("%Y-%m-%d"))
        new_effective = _PLANNING_DATE or datetime.now().date()
        if new_effective != old_effective:
            self._on_planning_date_changed()

    def _shift_planning_date(self, delta_days):
        """Move the planning date forward or backward by delta_days."""
        global _PLANNING_DATE
        base = _PLANNING_DATE or datetime.now().date()
        _PLANNING_DATE = base + timedelta(days=delta_days)
        self._date_entry_var.set(_PLANNING_DATE.strftime("%Y-%m-%d"))
        self._on_planning_date_changed()

    def _reset_planning_date(self):
        """Reset to today (live mode)."""
        global _PLANNING_DATE
        _PLANNING_DATE = None
        self._date_entry_var.set(datetime.now().strftime("%Y-%m-%d"))
        self._on_planning_date_changed()

    def _on_planning_date_changed(self):
        """Refresh all date-sensitive displays after a planning date change.

        The browsing grid ("search results" on the Plan tab) is its own
        case: each card's peak-altitude and imaging-window figures come
        from a scan done the last time _refresh_visible_grid() ran, not
        recomputed live on render — same category of gap as the Bortle
        setting previously not reaching Tonight's Plan. The scan
        functions themselves are already planning-date-aware (they key
        off the shared _planning_local_noon()/_jd_local_noon() globals),
        so nothing about the astronomy math needs to change here — the
        grid just needs to be told to re-scan, exactly like it already
        is after an equipment or filter change.
        """
        self.refresh_twilight_header()
        self.refresh_moon_header()
        self._refresh_visible_grid()
        # The Night Strip (sky band, CLOUD row) and the Inspector's Moon line
        # are about one night too — redraw them for the new one.
        self._refresh_plan_tree()

    def refresh_twilight_header(self):
        """Recompute and display astronomical twilight times for tonight."""
        lat, lon = self._get_saved_location()
        today_str = _planning_local_noon().strftime("%a %d %b %Y")
        self.twi_date_label.config(text=today_str)
        if getattr(self, "_hdr_site_lbl", None) is not None:
            site = (self.data.get("active_location") or "").strip()
            arrow = " ▾" if self._location_names() else ""
            self._hdr_site_lbl.config(text=(f"⌖ {site}" if site else
                                            ("⌖ Saved location" if lat is not None
                                             else "⌖ No location")) + arrow)

        if lat is None or lon is None:
            self.twi_label.config(text="📍 No location saved",
                                  fg="#cc4400" if self.night_mode else "#ffcc66")
            return

        dusk, dawn = _calc_twilight(lat, lon, altitude_deg=DARK_SUN_ALT)

        if dusk is None:
            # Check for polar night vs midnight sun
            _, check = _calc_twilight(lat, lon, altitude_deg=0.0)
            if check is None and lat > 0:
                msg = "☀️ Midnight sun — no dark"
            else:
                msg = "🌑 Polar night — always dark"
            self.twi_label.config(text=msg,
                                  fg="#cc4400" if self.night_mode else "#ffcc66")
        else:
            self.twi_label.config(
                text=f"🌆 Dusk {dusk}  ·  🌅 Dawn {dawn}",
                fg="#ff6633" if self.night_mode else "#ffffff"
            )

        # Civil & nautical shown for context only — all planning uses
        # astronomical darkness (DARK_SUN_ALT).
        c_dusk, c_dawn = _calc_twilight(lat, lon, altitude_deg=-6.0)
        n_dusk, n_dawn = _calc_twilight(lat, lon, altitude_deg=-12.0)
        parts = []
        if c_dusk:
            parts.append(f"Civil {c_dusk}–{c_dawn}")
        if n_dusk:
            parts.append(f"Nautical {n_dusk}–{n_dawn}")
        tip = "Astronomical darkness (sun −18°) — used for every window and chart"
        if parts:
            tip += "\n" + "\n".join(parts)
        for t in getattr(self, "_twi_tips", []):
            t.text = tip

    def refresh_moon_header(self):
        """Recompute and display current moon phase + rise/set in the header."""
        name, illum_pct, emoji, age_days, days_to_new, days_to_full = _calc_moon_phase()
        self.moon_emoji_label.config(text=emoji)
        self.moon_name_label.config(text=f"{name}  ({illum_pct}%)")

        # Waxing (age < half a lunation) → next event is Full; waning → New.
        if age_days < 29.53058867 / 2:
            detail = f"Age {age_days}d  ·  Full in {days_to_full:.0f}d"
        else:
            detail = f"Age {age_days}d  ·  New in {days_to_new:.0f}d"

        # Imaging impact hint
        if illum_pct <= 25:
            hint = "🟢 Good for imaging"
        elif illum_pct <= 60:
            hint = "🟡 Moderate interference"
        else:
            hint = "🔴 High interference"

        self.moon_detail_label.config(text=f"{detail}\n{hint}")
        for t in getattr(self, "_moon_tips", []):
            t.text = f"{name} · {illum_pct}% lit\n{detail}\n{hint}"

        # Moon rise / set times
        lat, lon = self._get_saved_location()
        if lat is not None:
            def _fetch_riseset():
                """Compute moon rise/set (off the UI thread) and push result back via after()."""
                rise, mset = _calc_moon_riseset(lat, lon)
                parts = []
                if rise:
                    parts.append(f"🌕 Rise {rise}")
                if mset:
                    parts.append(f"🌑 Set  {mset}")
                text = "  ·  ".join(parts) if parts else "Above horizon all night" if rise is None and mset is None else "—"
                self.root.after(0, lambda: self.moon_riseset_label.config(text=text))
            threading.Thread(target=_fetch_riseset, daemon=True).start()
        else:
            self.moon_riseset_label.config(text="📍 No location — rise/set unavailable")

    # ═══════════════════════════════════════════════════════════════════
    # DAY / NIGHT THEMING
    # ═══════════════════════════════════════════════════════════════════
    # The app supports a red night-mode overlay for dark-adapted observing.
    # Day-mode is captured in a startup snapshot (_snapshot_original_colors
    # and _snapshot_original_styles) so that toggling back to day doesn't
    # disturb layout — only colors are changed, never geometry.

    def _setup_day_styles(self):
        """Configure ttk styles and plain-tk tab widgets for the dark day-mode palette.
        Called once at startup so the snapshot captures exactly these values."""
        TAB_BG    = "#1e2d3e"   # dark navy — matches the header
        FIELD_BG  = "#263545"   # slightly lighter for entry/combobox fields
        FG        = "#ffffff"   # white text throughout
        SEL_BG    = "#3a5a7a"   # medium blue for selections

        style = ttk.Style()

        # Windows uses the "vista"/"winnative" theme by default, which renders
        # Entry, Combobox and Button widgets using native Win32 controls that
        # completely ignore ttk style color overrides (fieldbackground, fg, etc.).
        # Switching to "clam" gives us a pure-Python renderer that respects every
        # style option we set — appearance and layout are unchanged; only the
        # color plumbing now works correctly on Windows.
        #
        # macOS has the same class of problem, but only in light mode: the
        # native aqua theme adapts Entry/Combobox field colors to the OS
        # appearance setting, so our white foreground sits unreadably on a
        # white field. We detect that case at startup via
        # _macos_should_force_clam() and switch to clam only when needed —
        # macOS users in dark mode keep the native aqua look they're used to.
        if platform.system() == "Windows" or _macos_should_force_clam():
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass  # fall back silently if clam is somehow unavailable
        style.configure(".",                 background=TAB_BG,   foreground=FG)
        style.configure("TFrame",            background=TAB_BG)
        style.configure("TLabel",            background=TAB_BG,   foreground=FG)
        style.configure("TLabelframe",       background=TAB_BG,   foreground=FG)
        style.configure("TLabelframe.Label", background=TAB_BG,   foreground=FG)
        style.configure("TButton",           background=FIELD_BG, foreground=FG)
        style.map("TButton",                 background=[("active", SEL_BG)])

        # Named styles for the custom-colored header buttons — keeping them
        # inside the ttk style system prevents the Tk option-database from
        # resetting their colors on redraws.
        style.configure("Night.TButton",    background="#222222", foreground="#cc0000",
                                            relief="raised", borderwidth=2)
        style.map("Night.TButton",          background=[("active", "#330000")],
                                            foreground=[("active", "#ff0000")])
        style.configure("NavToday.TButton", background="#2a3f55", foreground="#aaddff",
                                            relief="flat", borderwidth=0,
                                            font=("Helvetica", 9), padding=1)
        style.map("NavToday.TButton",       background=[("active", "#3a5a7a")])
        style.configure("TCheckbutton",      background=TAB_BG,   foreground=FG)
        style.configure("TNotebook",         background=TAB_BG)
        # Hide the built-in tab bar — navigation is handled by the sidebar.
        # Belt-and-suspenders: remove tab element from layout AND zero out tab geometry.
        style.layout("TNotebook", [("TNotebook.client", {"sticky": "nswe"})])
        style.configure("TNotebook.Tab", padding=0)
        style.layout("TNotebook.Tab", [])
        style.configure("TNotebook.Tab",     background=FIELD_BG, foreground=FG)
        style.map("TNotebook.Tab",           background=[("selected", SEL_BG)])
        style.configure("TScrollbar",        background=FIELD_BG, troughcolor=TAB_BG)

        # Explore tab's rotate slider — dark trough + orange thumb to match
        # the tab's own navy/orange palette (the tab draws its own colors
        # directly rather than using TAB_BG, since it's always dark
        # regardless of night mode). Only rendered on the "clam" theme (see
        # the comment above about Windows/macOS-light forcing clam); macOS
        # dark-mode users keep native aqua sliders, which already look fine
        # on a dark background.
        style.configure("Explore.Horizontal.TScale",
                        background="#cc8833", troughcolor="#0e1a28")

        # Explore tab's floating zoom +/- pill — flat, borderless, sized to
        # sit flush inside the pill frame (same "named custom button style"
        # pattern as NavToday.TButton above).
        style.configure("ExploreZoom.TButton",
                        background="#131f2e", foreground="#e8edf2",
                        relief="flat", borderwidth=0, padding=(0, 3),
                        font=("Helvetica", 11, "bold"))
        style.map("ExploreZoom.TButton",
                  background=[("active", "#2a3f55")],
                  foreground=[("active", "#ffffff")])

        style.configure("TCombobox",
                        fieldbackground=FIELD_BG, background=FIELD_BG,
                        foreground=FG, selectbackground=SEL_BG, selectforeground=FG,
                        arrowcolor=FG)
        style.map("TCombobox",
                  fieldbackground=[("readonly", FIELD_BG), ("disabled", FIELD_BG),
                                   ("active",   FIELD_BG), ("focus",    FIELD_BG),
                                   ("",         FIELD_BG)],
                  foreground=[     ("readonly", FG), ("disabled", FG), ("", FG)],
                  selectforeground=[("readonly", FG), ("", FG)],
                  selectbackground=[("readonly", SEL_BG), ("", SEL_BG)],
                  background=[     ("readonly", FIELD_BG), ("", FIELD_BG)])

        style.configure("TEntry",
                        fieldbackground=FIELD_BG, foreground=FG,
                        insertcolor=FG, insertbackground=FG,
                        selectbackground=SEL_BG, selectforeground=FG)
        style.map("TEntry",
                  fieldbackground=[("disabled", FIELD_BG), ("active", FIELD_BG),
                                   ("focus",    FIELD_BG), ("!disabled", FIELD_BG),
                                   ("",         FIELD_BG)],
                  foreground=[     ("disabled", FG), ("focus", FG),
                                   ("!disabled", FG), ("", FG)])

        style.configure("Treeview",         background=FIELD_BG, foreground=FG,
                                            fieldbackground=FIELD_BG)
        style.configure("Treeview.Heading", background=SEL_BG,   foreground=FG)
        style.map("Treeview",               background=[("selected", SEL_BG)])

        # Combobox dropdown popup listbox
        self.root.option_add("*TCombobox*Listbox.background",       FIELD_BG)
        self.root.option_add("*TCombobox*Listbox.foreground",       FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", SEL_BG)
        self.root.option_add("*TCombobox*Listbox.selectForeground", FG)

    def _snapshot_original_colors(self):
        """Walk the full widget tree and store every tk widget's original colors.
        Called once at startup (after dynamic labels have rendered) so day-mode
        can restore the exact original appearance pixel-for-pixel."""
        _prop_map = {
            "Label":   ("bg", "fg"),
            "Button":  ("bg", "fg", "activebackground", "activeforeground"),
            "Listbox": ("bg", "fg", "selectbackground", "selectforeground"),
            "Text":    ("bg", "fg", "insertbackground"),
            "Canvas":  ("bg",),
            "Entry":   ("bg", "fg", "insertbackground"),
            "Frame":   ("bg",),
        }
        def _snap(widget):
            cls = widget.__class__.__name__
            props = _prop_map.get(cls)
            if props:
                saved = {}
                for p in props:
                    try:
                        saved[p] = widget.cget(p)
                    except Exception:
                        pass
                if saved:
                    self._orig_colors[widget] = saved
                elif cls == "Label" and isinstance(widget, ttk.Label):
                    # ttk.Label — bg/fg shorthand failed; capture the long-form
                    # option names so day-mode restore can clear night overrides.
                    ttk_saved = {}
                    for p in ("foreground", "background"):
                        try:
                            ttk_saved[p] = str(widget.cget(p))
                        except Exception:
                            pass
                    if ttk_saved:
                        self._orig_colors[widget] = ttk_saved
            for child in widget.winfo_children():
                _snap(child)
        _snap(self.root)

    def _snapshot_original_styles(self):
        """Capture every ttk style element's configure() and map() values at startup.
        Night mode overlays colors on top of these; day mode restores them exactly,
        without ever calling theme_use() — so layout, padding and geometry are never disturbed."""
        style = ttk.Style()
        elements = [
            ".", "TFrame", "TLabel", "TLabelframe", "TLabelframe.Label",
            "TButton", "TNotebook", "TNotebook.Tab",
            "Treeview", "Treeview.Heading",
            "TCheckbutton", "TScrollbar", "TCombobox", "TEntry",
            "Night.TButton", "NavToday.TButton",
        ]
        for el in elements:
            self._orig_styles[el] = {
                "configure": dict(style.configure(el) or {}),
                "map":       dict(style.map(el)       or {}),
            }

    def toggle_night_mode(self):
        """Flip between day (dark navy) and night (red) themes, redrawing the altitude chart."""
        self.night_mode = not self.night_mode
        self._apply_night_mode()
        self.root.after(30, self._redraw_pa_tapes)
        self.root.after(30, self._theme_dock_buttons)
        self.root.after(40, self._insp_draw_sky)
        self.root.after(45, self._insp_recalc)        # button/chip states over the recolor
        self.root.after(50, self._update_grid_sort_seg)
        if hasattr(self, "_grid_inner"):
            self.root.after(55, self._refresh_visible_grid)   # score rings + sparklines follow the theme
        # Redraw altitude chart with updated text colors
        if self.current_target_info is not None:
            lat, lon = self._get_saved_location()
            if lat is not None:
                self.root.after(10, lambda: self._draw_altitude_chart(
                    self.current_target_info, lat, lon))

    def _redraw_pa_tapes(self):
        """Repaint every live rotator tape in the current theme."""
        for tape in (getattr(self, "_explore_pa_tape", None), self._rot_label):
            if tape is not None and isinstance(tape, PaTape) and self._widget_alive(tape):
                tape._build_chips()
                tape.redraw()
        if getattr(self, "_fov_offline", False):
            self._redraw_fov_overlay()          # geometric view follows the theme

    def _apply_night_mode(self):
        """Apply the currently-selected theme to every ttk style and tk widget.

        Night mode overlays red colors on top of the existing theme without
        calling ``theme_use()``.  Day mode restores from the startup color and
        style snapshots so layout and geometry are preserved exactly.
        """
        style = ttk.Style()

        if self.night_mode:
            # ── NIGHT MODE ────────────────────────────────────────────────────
            bg, fg, entry_bg, select_bg = "#1a0000", "#cc0000", "#200000", "#330000"
            canvas_bg = "#0d0000"

            self.night_btn.configure(text="☀️ Day Mode")
            style.configure("Night.TButton",    background="#330000", foreground="#ff4444")
            style.map("Night.TButton",          background=[("active", "#440000")],
                                                foreground=[("active", "#ff6666")])
            style.configure("NavToday.TButton", background="#2a0000", foreground="#993300")
            style.map("NavToday.TButton",       background=[("active", "#3a0000")])

            # Apply color overrides directly on the current theme — no theme_use()
            # so layout, padding, tab alignment and geometry are completely unchanged.
            style.configure(".",                 background=bg,       foreground=fg)
            style.configure("TFrame",            background=bg)
            style.configure("TLabel",            background=bg,       foreground=fg)
            style.configure("TLabelframe",       background=bg,       foreground=fg)
            style.configure("TLabelframe.Label", background=bg,       foreground=fg)
            style.configure("TButton",           background=entry_bg, foreground=fg)
            style.map("TButton",                 background=[("active", select_bg)])
            style.configure("TNotebook",         background=bg)
            style.configure("TNotebook.Tab",     background=entry_bg, foreground=fg)
            style.map("TNotebook.Tab",           background=[("selected", select_bg)])
            style.configure("Treeview",          background=entry_bg, foreground=fg,
                                                 fieldbackground=entry_bg)
            style.configure("Treeview.Heading",  background=select_bg, foreground=fg)
            style.map("Treeview",                background=[("selected", select_bg)])
            style.configure("TCheckbutton",      background=bg,       foreground=fg)
            style.configure("TScrollbar",        background=entry_bg, troughcolor=bg)

            # Combobox: configure() alone misses "readonly" state — style.map is required
            style.configure("TCombobox",
                            fieldbackground=entry_bg, background=entry_bg,
                            foreground=fg, selectbackground=select_bg, selectforeground=fg,
                            arrowcolor=fg)
            style.map("TCombobox",
                      fieldbackground=[("readonly", entry_bg), ("disabled", entry_bg),
                                       ("active",   entry_bg), ("focus",    entry_bg),
                                       ("",         entry_bg)],
                      foreground=[     ("readonly", fg), ("disabled", fg), ("", fg)],
                      selectforeground=[("readonly", fg), ("", fg)],
                      selectbackground=[("readonly", select_bg), ("", select_bg)],
                      background=[     ("readonly", entry_bg), ("", entry_bg)])

            # Entry fields
            style.configure("TEntry", fieldbackground=entry_bg, foreground=fg,
                            insertcolor=fg, selectbackground=select_bg, selectforeground=fg,
                            insertbackground=fg)
            style.map("TEntry",
                      fieldbackground=[("disabled", entry_bg), ("active", entry_bg),
                                       ("focus",    entry_bg), ("!disabled", entry_bg),
                                       ("",         entry_bg)],
                      foreground=[     ("disabled", fg), ("focus", fg),
                                       ("!disabled", fg), ("", fg)])

            # Combobox dropdown popup listbox (created fresh on each open — needs option_add)
            self.root.option_add("*TCombobox*Listbox.background",       entry_bg)
            self.root.option_add("*TCombobox*Listbox.foreground",       fg)
            self.root.option_add("*TCombobox*Listbox.selectBackground", select_bg)
            self.root.option_add("*TCombobox*Listbox.selectForeground", fg)

            # Walk tk (non-ttk) widgets and recolor them directly
            def _recolor(widget):
                cls = widget.__class__.__name__
                try:
                    if cls in ("Frame", "Toplevel"):
                        rig_col = getattr(widget, "_lb_rig_accent", None)
                        widget.configure(bg=self._night_rig_accent(rig_col) if rig_col else bg)
                    elif cls == "Label":
                        try:
                            widget.configure(bg=bg, fg=fg)
                        except tk.TclError:
                            # ttk.Label — bg/fg shorthand not supported; set
                            # foreground as an instance-level override so it
                            # survives Cocoa Tk style resets after messageboxes.
                            try:
                                widget.configure(foreground=fg)
                            except tk.TclError:
                                pass
                        # Fine-tune specific header labels for legibility in red light
                        if widget is self.twi_label:
                            widget.configure(fg="#ff6633")
                        elif widget is self.moon_emoji_label:
                            widget.configure(fg="#cc5500")
                        elif widget is self.moon_name_label:
                            widget.configure(fg="#cc4400")
                        elif widget is self.moon_riseset_label:
                            widget.configure(fg="#993300")
                        elif widget in (self._date_prev_btn, self._date_next_btn):
                            widget.configure(bg="#2a0000", fg="#cc0000")
                    elif cls == "Button":
                        widget.configure(bg=bg, fg=fg, activebackground=select_bg)
                    elif cls == "Listbox":
                        widget.configure(bg=entry_bg, fg=fg,
                                         selectbackground=select_bg, selectforeground=fg)
                    elif cls == "Text":
                        widget.configure(bg=entry_bg, fg=fg, insertbackground=fg)
                        widget.tag_configure("optimal",   foreground="#ff4444", font=("Helvetica", 11, "bold"))
                        widget.tag_configure("warning",   foreground="#ff2200", font=("Helvetica", 11, "bold"))
                        widget.tag_configure("highlight", foreground="#ff6600", font=("Helvetica", 11, "bold"))
                        widget.tag_configure("header",    foreground="#cc0000", font=("Helvetica", 13, "bold"))
                        widget.tag_configure("sec_framing",  foreground="#cc4400", font=("Helvetica", 10, "bold"))
                        widget.tag_configure("sec_exposure", foreground="#cc3300", font=("Helvetica", 10, "bold"))
                        widget.tag_configure("sec_window",   foreground="#cc2200", font=("Helvetica", 10, "bold"))
                        widget.tag_configure("sec_moon",     foreground="#cc1100", font=("Helvetica", 10, "bold"))
                        widget.tag_configure("dim",          foreground="#882222", font=("Helvetica", 11))
                        widget.tag_configure("amber",        foreground="#cc4400", font=("Helvetica", 11, "bold"))
                    elif cls == "Canvas":
                        widget.configure(bg=canvas_bg)
                    elif cls == "Entry":
                        widget.configure(bg=entry_bg, fg=fg, insertbackground=fg)
                except tk.TclError:
                    pass  # ttk widgets raise TclError on bg/fg — handled via style above
                for child in widget.winfo_children():
                    _recolor(child)

            _recolor(self.root)

            # Sidebar night mode
            try:
                self._sidebar.configure(bg="#1a0000")
                for btn_data in self._sidebar_btns:
                    cv = btn_data[0]
                    frame = btn_data[1]
                    cv.configure(bg="#1a0000")
                    frame.configure(bg="#1a0000")
                self._sidebar_draw_all()
            except Exception:
                pass

            # Explore legend cards — dynamic widgets, rebuilt night-aware so
            # they get the deliberate red palette instead of the walker's
            # generic recolor (which flattens their bg/fg distinctions).
            try:
                self._explore_refresh_cards()
            except Exception:
                pass
            try:
                self._explore_redraw()   # sky image follows night mode
            except Exception:
                pass
            try:
                self._draw_queue_gantt()   # timeline bars follow night mode
            except Exception:
                pass
            # Explore's report panel — same situation: rebuild so its chip
            # row (hardcoded day colors) and header/section-tag text pick
            # up the red night palette too. The report body's own tags
            # ("optimal"/"sec_framing"/etc.) are already caught by the
            # generic _recolor walker above (it re-tags every tk.Text it
            # finds), so only the chip rebuild is needed here.
            try:
                self._explore_refresh_report()
            except Exception:
                pass

            # Update banner — created after the color snapshot, so rebuild it
            # rather than relying on the recolor walker.
            try:
                self._retheme_update_banner()
            except Exception:
                pass

        else:
            # ── DAY MODE — restore exactly to startup state ───────────────────
            self.night_btn.configure(text="🔴 Night Mode")
            # Named header-button styles are restored along with all other ttk styles below

            # Restore every ttk style element from the startup snapshot — no theme_use()
            # so layout is never disturbed in either direction.
            for el, saved in self._orig_styles.items():
                try:
                    if saved["configure"]:
                        style.configure(el, **saved["configure"])
                    if saved["map"]:
                        style.map(el, **saved["map"])
                except Exception:
                    pass

            # Restore Combobox dropdown popup to day colors (dark navy palette —
            # NOT system white/black, since the whole app uses the custom dark theme)
            self.root.option_add("*TCombobox*Listbox.background",       "#263545")
            self.root.option_add("*TCombobox*Listbox.foreground",       "#ffffff")
            self.root.option_add("*TCombobox*Listbox.selectBackground", "#3a5a7a")
            self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

            # Restore every tk widget's exact original color from startup snapshot
            for widget, props in self._orig_colors.items():
                try:
                    widget.configure(**props)
                except Exception:
                    pass

            # Explicitly re-pin the date arrow labels and queue button
            for btn in (self._date_prev_btn, self._date_next_btn):
                try:
                    btn.configure(bg="#2a3f55", fg="#ffffff")
                except Exception:
                    pass
            # Text-widget tag colors back to day palette — the night-mode
            # walker re-tags Explore's report generically on the way in.
            try:
                self._explore_report_txt.tag_configure("optimal",   foreground="#4caf50", font=("Helvetica", 11, "bold"))
                self._explore_report_txt.tag_configure("warning",   foreground="#ef5350", font=("Helvetica", 11, "bold"))
                self._explore_report_txt.tag_configure("highlight", foreground="#38bdf8", font=("Helvetica", 11, "bold"))
                self._explore_report_txt.tag_configure("header",    foreground="#ffffff", font=("Helvetica", 13, "bold"))
                self._explore_report_txt.tag_configure("sec_framing",  foreground="#38bdf8", font=("Helvetica", 10, "bold"))
                self._explore_report_txt.tag_configure("sec_exposure", foreground="#f59e0b", font=("Helvetica", 10, "bold"))
                self._explore_report_txt.tag_configure("sec_window",   foreground="#4caf50", font=("Helvetica", 10, "bold"))
                self._explore_report_txt.tag_configure("sec_moon",     foreground="#ef5350", font=("Helvetica", 10, "bold"))
                self._explore_report_txt.tag_configure("dim",          foreground="#778899", font=("Helvetica", 11))
                self._explore_report_txt.tag_configure("amber",        foreground="#f59e0b", font=("Helvetica", 11, "bold"))
            except Exception:
                pass

            # Sidebar day mode
            try:
                self._sidebar.configure(bg="#131f2e")
                for btn_data in self._sidebar_btns:
                    cv = btn_data[0]
                    frame = btn_data[1]
                    cv.configure(bg="#131f2e")
                    frame.configure(bg="#131f2e")
                self._sidebar_draw_all()
            except Exception:
                pass

            # Rebuild the dynamic plan-card list on Tonight's Plan tab.
            # These widgets are created after startup so they aren't in
            # _orig_colors and the day-mode restore loop above can't reach
            # them — without this, they'd stay red after a Night → Day
            # toggle. The refresh method recreates the tk.Frame / tk.Label
            # widgets with fresh day-mode colors.
            try:
                self._refresh_plan_tree()
            except Exception:
                pass
            # Rebuild the Plan tab's live browsing/search grid too — same
            # dynamic-widget situation as the plan-card list above:
            # _build_target_card's tk.Frame/Label widgets are created after
            # startup, so they're absent from _orig_colors and the restore
            # loop above can't reach them. The night-mode _recolor walker
            # painted them red on the way in (it walks every tk widget
            # under self.root); without this rebuild they'd stay red after
            # a Night -> Day toggle, which is exactly what Jerry reported.
            try:
                self._refresh_visible_grid()
            except Exception:
                pass
            # Explore legend cards — same dynamic-widget situation as the
            # queue/plan cards above: rebuild so they return to day colors.
            try:
                self._explore_refresh_cards()
            except Exception:
                pass
            try:
                self._explore_redraw()   # sky image follows night mode
            except Exception:
                pass
            try:
                self._explore_refresh_report()
            except Exception:
                pass
            # Update banner — same dynamic-widget situation as the cards above.
            try:
                self._retheme_update_banner()
            except Exception:
                pass

    def _on_focus_in(self, event):
        """Re-apply night mode when the root window regains focus.

        macOS Cocoa Tk resets ttk style overrides when a modal dialog
        (messagebox) returns focus to the main window.  This handler
        debounces repeated FocusIn events and re-applies the night theme
        once, 20 ms after the last event — enough for Cocoa to finish
        its own style reset so ours sticks.
        """
        if not self.night_mode:
            return
        if self._night_reapply_id is not None:
            self.root.after_cancel(self._night_reapply_id)
        self._night_reapply_id = self.root.after(20, self._deferred_night_reapply)

    def _deferred_night_reapply(self):
        """Callback for the debounced night-mode re-apply."""
        self._night_reapply_id = None
        if self.night_mode:
            self._apply_night_mode()

    def _theme_popup(self, popup):
        """Apply the current day/night color theme to a Toplevel popup window.

        ttk styles are global so all ttk widgets inside the popup already inherit
        the correct palette.  What this method does:
          1. Sets the Toplevel background (shows as the window border/gap color).
          2. Walks any plain-tk widgets (tk.Label, tk.Frame, etc.) and recolors them.
        Call this once, after all widgets have been added to the popup."""
        if self.night_mode:
            bg, fg = "#1a0000", "#cc0000"
        else:
            bg, fg = "#1e2d3e", "#ffffff"

        popup.configure(bg=bg)

        def _walk(widget):
            cls = widget.__class__.__name__
            try:
                if cls in ("Frame", "Toplevel"):
                    widget.configure(bg=bg)
                elif cls == "Label":
                    widget.configure(bg=bg, fg=fg)
                elif cls == "Button":
                    widget.configure(bg=bg, fg=fg)
            except tk.TclError:
                pass   # ttk widgets raise TclError on bg/fg — already handled by style
            for child in widget.winfo_children():
                _walk(child)

        _walk(popup)

    # ═══════════════════════════════════════════════════════════════════
    # EXTERNAL LAUNCHERS (open folders, web forecasts)
    # ═══════════════════════════════════════════════════════════════════

    def open_data_folder(self):
        """Open the ~/LightbucketAstroPlanner data folder in the OS file manager."""
        path = self.data_path.parent
        if platform.system() == "Windows":
            os.startfile(path)
        else:
            subprocess.Popen(["open" if platform.system() == "Darwin" else "xdg-open", str(path)])

    def open_clearoutside(self):
        """Open clearoutside.com forecast pre-filled with the observer location.

        With no location saved yet, detects it from the IP address first
        (same lookup as at startup), saves it, then opens the forecast —
        the user is only asked to set it by hand if that lookup fails."""
        lat, lon = self._get_saved_location()
        if lat is not None:
            webbrowser.open(f"https://clearoutside.com/forecast/{lat:.4f}/{lon:.4f}")
            return

        self._show_toast("Finding your location…", duration_ms=4000)

        def _done(new_lat, new_lon):
            lat, lon = self._get_saved_location()
            if lat is None and new_lat is not None:
                self._save_detected_location(new_lat, new_lon)
                lat, lon = new_lat, new_lon
            if lat is None:
                messagebox.showwarning("No Location Saved",
                    "Your location couldn't be detected automatically.\n\n"
                    "Open Settings and enter your coordinates (or try\n"
                    "Auto-detect again) to save your location.")
                return
            webbrowser.open(f"https://clearoutside.com/forecast/{lat:.4f}/{lon:.4f}")

        self._detect_location_async(_done)

    # ═══════════════════════════════════════════════════════════════════
    # TAB BUILDERS (called once from __init__ to construct each tab)
    # ═══════════════════════════════════════════════════════════════════

    def setup_input_tab(self):
        """Build the Manage Equipment tab — camera/scope entry forms + inventory trees."""
        # Scrollable container so the whole tab (Camera/Telescope/Rig Library
        # row, Equipment Inventory, Filter Library) fits shorter windows
        # instead of clipping the bottom sections — same canvas+scrollbar
        # pattern as the Settings tab (see _bind_wheel).
        _eq_bg = ttk.Style().lookup("TFrame", "background") or "#1e2d3e"
        self._equip_canvas = tk.Canvas(self.tab_equip, bg=_eq_bg, highlightthickness=0)
        _equip_sb = ttk.Scrollbar(self.tab_equip, orient="vertical",
                                  command=self._equip_canvas.yview)
        self._equip_canvas.configure(yscrollcommand=_equip_sb.set)
        _equip_sb.pack(side="right", fill="y")
        self._equip_canvas.pack(side="left", fill="both", expand=True)

        outer = ttk.Frame(self._equip_canvas)
        outer.bind("<Configure>", lambda e: self._equip_canvas.configure(
            scrollregion=self._equip_canvas.bbox("all")))
        self._equip_canvas.create_window((0, 0), window=outer, anchor="nw", tags="inner")
        self._equip_canvas.bind("<Configure>", lambda e:
            self._equip_canvas.itemconfig("inner", width=e.width))

        container = ttk.Frame(outer)
        container.pack(fill="x")
        container.columnconfigure(0, weight=1)
        container.columnconfigure(1, weight=1)
        container.columnconfigure(2, weight=1)
        cam_frame = ttk.LabelFrame(container, text="Camera Settings")
        cam_frame.grid(row=0, column=0, padx=20, pady=10, sticky="nsew")
        self.cam_entries = {}
        fields = ["Name:", "Pixel Size (μm):", "Read Noise (e-):", "QE (0-1):", "Sensor Width (mm):", "Sensor Height (mm):"]
        for i, f in enumerate(fields):
            ttk.Label(cam_frame, text=f).grid(row=i, column=0, sticky="e", padx=5)
            e = ttk.Entry(cam_frame)
            e.grid(row=i, column=1, padx=5, pady=2)
            self.cam_entries[f] = e
        self.is_color = tk.BooleanVar(value=True)
        ttk.Checkbutton(cam_frame, text="Color Sensor?", variable=self.is_color).grid(row=6, columnspan=2)
        save_cam_btn = ttk.Button(cam_frame, text="Save Camera", command=self.add_camera)
        save_cam_btn.grid(row=7, columnspan=2, pady=5)
        ToolTip(save_cam_btn, "Save this camera to your equipment profile.\nDouble-click a camera in the inventory to edit it.")

        scope_frame = ttk.LabelFrame(container, text="Telescope Settings")
        scope_frame.grid(row=0, column=1, padx=20, pady=10, sticky="nsew")
        self.scope_entries = {}
        for i, f in enumerate(["Name:", "Aperture (mm):", "Native Focal Length (mm):"]):
            ttk.Label(scope_frame, text=f).grid(row=i, column=0, sticky="e", padx=5)
            e = ttk.Entry(scope_frame)
            e.grid(row=i, column=1, padx=5, pady=2)
            self.scope_entries[f] = e
        save_scope_btn = ttk.Button(scope_frame, text="Save Scope", command=self.add_scope)
        save_scope_btn.grid(row=4, columnspan=2, pady=5)
        ToolTip(save_scope_btn, "Save this telescope to your equipment profile.\nDouble-click a scope in the inventory to edit it.")

        # ── Rig Library ─ reclaims the dead space beside Camera/Telescope
        # Settings. Same underlying rig data/functions as the equipment
        # drawer's "Manage Rigs" dialog (_find_rig, _apply_rig,
        # _refresh_rig_dropdown, _build_rig_list_and_details, and the
        # generic _rig_manager_delete helper) — this is just a second,
        # always-visible view onto the same rigs. Renaming lives inside the
        # Edit dialog's own Name field here (no separate Rename button) —
        # the standalone "Manage Rigs" modal keeps its own Rename button.
        # Mocked as "Option 1" (unified rig library) and approved.
        rig_frame = ttk.LabelFrame(container, text="Rig Library")
        rig_frame.grid(row=0, column=2, padx=20, pady=10, sticky="nsew")

        (self._equip_rig_lb, equip_rig_details, self._equip_rig_names,
         _, self._equip_rig_refresh) = \
            self._build_rig_list_and_details(rig_frame, rig_frame, list_height=6, list_width=20)
        self._equip_rig_lb.pack(fill="x", padx=2, pady=(0, 8))
        equip_rig_details.pack(fill="x", padx=2, pady=(0, 8))

        def _equip_rig_apply(event=None):
            sel = self._equip_rig_lb.curselection()
            if not sel or sel[0] >= len(self._equip_rig_names):
                return
            name = self._equip_rig_names[sel[0]]
            rig = self._find_rig(name)
            if rig is None:
                return
            self._apply_rig(rig)
            self._equip_rig_refresh(preserve_name=name)
            self._show_toast(f"Applied rig: {name}")
        self._equip_rig_lb.bind("<Double-1>", _equip_rig_apply)
        ToolTip(self._equip_rig_lb, "Click a rig to preview its details below.\nDouble-click to apply it to the current equipment chips.")

        # Icon-only buttons (not "+ New" / "Edit" / "Rename" / "Delete" text)
        # — this column is only 1/3-width now, and the tooltips below still
        # spell out exactly what each one does.
        rig_btn_row = ttk.Frame(rig_frame)
        rig_btn_row.pack(fill="x", pady=(4, 0))
        new_rig_btn = ttk.Button(
            rig_btn_row, text="+", width=3,
            command=lambda: self._open_edit_rig_dialog(None, self._equip_rig_refresh, self.root))
        new_rig_btn.pack(side="left", expand=True, fill="x", padx=(0, 3))
        ToolTip(new_rig_btn, "New rig — opens a blank editor for\nscope, reducer, camera, and filter")
        edit_rig_btn = ttk.Button(
            rig_btn_row, text="✎", width=3,
            command=lambda: self._rig_manager_edit(
                self._equip_rig_names, self._equip_rig_lb, self._equip_rig_refresh, self.root))
        edit_rig_btn.pack(side="left", expand=True, fill="x", padx=3)
        ToolTip(edit_rig_btn, "Edit — scope, reducer, camera, filter, and\n"
                              "name are all editable here (renaming no longer\n"
                              "needs a separate button) — nothing is changed\n"
                              "until you click Save.")
        delete_rig_btn = ttk.Button(
            rig_btn_row, text="✕", width=3,
            command=lambda: self._rig_manager_delete(
                self._equip_rig_names, self._equip_rig_lb, self._equip_rig_refresh, self.root))
        delete_rig_btn.pack(side="left", expand=True, fill="x", padx=(3, 0))
        ToolTip(delete_rig_btn, "Permanently delete the selected rig")

        self._equip_rig_refresh()

        # Equipment Inventory sits under Camera + Telescope Settings (2/3 of
        # the row's width) so Filter Library can take the column under Rig
        # Library instead of running full-width below everything — the two
        # "library" panels (Rig, Filter) now stack in one column together.
        inv_frame = ttk.LabelFrame(container, text="Equipment Inventory")
        inv_frame.grid(row=1, column=0, columnspan=2, padx=20, pady=10, sticky="nsew")

        self.cam_tree = ttk.Treeview(inv_frame, columns=("Name", "Pixel", "Sensor", "Res", "Type"), show='headings', height=4)
        for col in ("Name", "Pixel", "Sensor", "Res", "Type"):
            self.cam_tree.heading(col, text=col)
        self.cam_tree.pack(fill="x", padx=10, pady=5)
        self.cam_tree.bind("<Double-1>", self.on_camera_select)
        del_cam_btn = ttk.Button(inv_frame, text="Delete Selected Camera", command=lambda: self.delete_item("cameras", self.cam_tree))
        del_cam_btn.pack(padx=10, anchor="w")
        ToolTip(del_cam_btn, "Permanently delete the selected camera\nfrom your equipment profile")

        self.scope_tree = ttk.Treeview(inv_frame, columns=("Name", "Aperture", "Native FL", "Native F-Ratio"), show='headings', height=4)
        for col in ("Name", "Aperture", "Native FL", "Native F-Ratio"):
            self.scope_tree.heading(col, text=col)
        self.scope_tree.pack(fill="x", padx=10, pady=(15, 5))
        self.scope_tree.bind("<Double-1>", self.on_scope_select)
        del_scope_btn = ttk.Button(inv_frame, text="Delete Selected Scope", command=lambda: self.delete_item("scopes", self.scope_tree))
        del_scope_btn.pack(padx=10, anchor="w")
        ToolTip(del_scope_btn, "Permanently delete the selected telescope\nfrom your equipment profile")

        # ── Filter Library ─ manages Filter Sets (self.data["filter_sets"]),
        # not individual filters. Same "always-visible library" footing as
        # Equipment Inventory above and the Rig Library above it — no
        # modal, no extra click. A rig now points at a whole Filter Set
        # (its filter wheel's contents — can mix LRGB and narrowband
        # channels), built up by adding filters into the set one at a time,
        # similar to how a rig is built from named components. Sits in Rig
        # Library's column (row 1, under it) so the two "library" panels
        # stack together — recoups the horizontal space Equipment Inventory
        # no longer needs at full width.
        filter_frame = ttk.LabelFrame(container, text="Filter Library")
        filter_frame.grid(row=1, column=2, padx=20, pady=10, sticky="nsew")

        # Stacked list-then-details (not side-by-side) — matches how the Rig
        # Library above it is laid out in this same narrow column.
        (self._equip_filter_lb, equip_filter_details, self._equip_filter_names,
         _, self._equip_filter_refresh) = \
            self._build_filter_set_list_and_details(filter_frame, filter_frame,
                                                      list_height=7, list_width=20)
        self._equip_filter_lb.pack(fill="x", padx=2, pady=(0, 8))
        equip_filter_details.pack(fill="x", padx=2, pady=(0, 8))

        def _equip_filter_dblclick(event=None):
            self._filter_manager_edit(self._equip_filter_names, self._equip_filter_lb,
                                       self._equip_filter_refresh, self.root)
        self._equip_filter_lb.bind("<Double-1>", _equip_filter_dblclick)
        ToolTip(self._equip_filter_lb, "Click a filter set to preview its details below.\nDouble-click to edit it.")

        # Icon-only buttons — same reasoning as the Rig Library's button row
        # above (narrow column, tooltips carry the explanation).
        filter_btn_row = ttk.Frame(filter_frame)
        filter_btn_row.pack(fill="x", padx=2, pady=(0, 8))
        new_filter_btn = ttk.Button(
            filter_btn_row, text="+", width=3,
            command=lambda: self._open_edit_filter_dialog(None, self._equip_filter_refresh, self.root))
        new_filter_btn.pack(side="left", expand=True, fill="x", padx=(0, 3))
        ToolTip(new_filter_btn, "New filter set — build a filter wheel's\ncontents (narrowband and/or LRGB)")
        edit_filter_btn = ttk.Button(
            filter_btn_row, text="✎", width=3,
            command=lambda: self._filter_manager_edit(
                self._equip_filter_names, self._equip_filter_lb, self._equip_filter_refresh, self.root))
        edit_filter_btn.pack(side="left", expand=True, fill="x", padx=3)
        ToolTip(edit_filter_btn, "Edit the selected filter set's name\nor its member filters")
        delete_filter_btn = ttk.Button(
            filter_btn_row, text="✕", width=3,
            command=lambda: self._filter_manager_delete(
                self._equip_filter_names, self._equip_filter_lb, self._equip_filter_refresh, self.root))
        delete_filter_btn.pack(side="left", expand=True, fill="x", padx=(3, 0))
        ToolTip(delete_filter_btn, "Permanently delete the selected filter set")

        self._equip_filter_refresh()

        # Wheel-scroll the whole tab (canvas + every widget inside it).
        self._bind_wheel(self._equip_canvas, self._equip_canvas)
        self._bind_wheel(outer, self._equip_canvas, recursive=True)

    def _init_frame_and_equipment_state(self):
        """Create the app-wide equipment selection and Frame-view state.

        Creates the equipment StringVars (scope/camera/filter/reduction/rig),
        their change traces, and the framing/DSS state, with no widgets
        attached. The equipment drawer, rig chip, plan cards, Frame dialog
        and NINA export all read these.
        """
        self.scope_choice, self.camera_choice = tk.StringVar(), tk.StringVar()
        self.filter_mode = tk.StringVar(value="Mono Lum")
        self.reduction_factor = tk.StringVar(value="1.0×")
        self.rig_choice = tk.StringVar()   # active rig name, or "Custom…"

        for var in [self.scope_choice, self.camera_choice, self.filter_mode, self.reduction_factor]:
            var.trace_add('write', self.on_parameter_change)
        # Bortle (sky brightness) isn't equipment — it's an environmental
        # fact, not part of a rig — so it gets its own handler instead of
        # riding on_parameter_change's rig-comparison logic (see
        # _on_bortle_changed). bortle_choice itself lives in the header.
        self.bortle_choice.trace_add('write', self._on_bortle_changed)
        # Mono cameras show a Filter row in the equipment drawer.
        self.camera_choice.trace_add('write', self.toggle_filter_visibility)

        # Floating catalog-suggestion popup shared by the Plan and Explore
        # search boxes.
        self._suggestion_popup = None

        # FOV transform state
        self._fov_photo = None
        self._fov_params = None
        self._fov_offset_x = 0.0
        self._fov_offset_y = 0.0
        self._fov_angle    = 0.0
        self._zoom_level   = 1.0
        self._pending_frame_restore = None  # staged by _analyze_framing_impl,
                                             # applied by _apply_pending_frame_restore
                                             # once a fresh DSS fetch lands
        self._drag_mode    = None   # 'pan' | 'rotate'
        self._drag_start   = None   # (x, y) for pan
        self._rotate_start_angle = None  # angle at drag start (degrees)
        self._fov_corners  = []     # current corner positions for hit-testing
        self._cached_dss_img = None
        self._cached_dss_target = None
        self._cached_dss_survey_deg = None

        # Wide-field wait state (see fetch_thumbnail / _draw_fov_wait_frame):
        # shown instead of a picture while a DSS request big enough to need
        # the "slow lane" is still in flight, with a live elapsed timer and
        # a "Show 5° field instead" cancel pill drawn on the FOV canvas.
        self._fov_wait = _DssWait()
        self._fov_widen_wait = _DssWait()  # "⤢ Load wider field" fetches
        self._fov_widen_pill = None        # that pill (Frame dialog only)
        self._fov_result_token = None     # token that produced the currently cached/
                                           # displayed DSS image — see _show_dss_result's
                                           # size tie-break, which must only compare
                                           # results racing within the SAME fetch_thumbnail()
                                           # call, never against a stale image left over
                                           # from an earlier call for a different rig/FOV

        # Altitude-chart moon-bar hover state (Frame dialog chart)
        self._moon_bar_hits = []   # list of (x_pixel, tooltip_text)

    # Edge of the Frame dialog's square FOV canvas, px. Also the size the
    # framing math assumes when no dialog is open.
    _FRAME_FOV_PX = 340

    @staticmethod
    def _widget_alive(w):
        """True if ``w`` is a widget that still exists on screen."""
        if w is None:
            return False
        try:
            return bool(w.winfo_exists())
        except tk.TclError:
            return False

    def _frame_view_open(self):
        """True while the Frame dialog's FOV canvas exists to draw into."""
        return self._widget_alive(self.preview_canvas)

    def _chart_view_open(self):
        """True while the Frame dialog's altitude chart exists to draw into."""
        return self._widget_alive(self.alt_canvas)

    def _set_frame_label(self, which, text):
        """Update the Frame dialog's rotation ("rot") or zoom ("zoom")
        readout, if the dialog is open."""
        lbl = self._rot_label if which == "rot" else self._zoom_label
        if not self._widget_alive(lbl):
            return
        if which == "rot":
            # The rotation readout is the rotator tape; text is "<PA>°".
            try:
                lbl.set_value(float(str(text).rstrip("°")))
            except ValueError:
                pass
        else:
            lbl.config(text=text)

    def _frame_pa_changed(self, sky_pa):
        """Rotator tape in the Frame dialog moved — rotate the sensor box."""
        self._fov_angle = self._screen_to_sky_pa(sky_pa)   # (its own inverse)
        self._redraw_fov_overlay()

    @staticmethod
    def _night_sky_image(img, brightness=0.45):
        """Return ``img`` as a dim, red-only picture for night mode.

        A DSS cutout is mostly near-black sky, but stars, nebulae and the
        bright cores of galaxies come through as near-white — enough to
        spoil dark adaptation on a dark-site laptop. Converting to
        luminance, scaling it down, and putting it all in the red channel
        keeps the structure readable for framing while emitting only dim
        red light, matching the rest of the night palette."""
        lum = img.convert("L").point(lambda v: int(v * brightness))
        zero = Image.new("L", lum.size, 0)
        return Image.merge("RGB", (lum, zero, zero))

    def _set_active_target(self, target_id):
        """Make ``target_id`` the target the shared analysis path works on
        (see self.active_target_id). Accepts a catalog id, an alias like
        "M52", or a common name — resolution happens in
        _analyze_framing_impl, same as when this came from a search box."""
        self.active_target_id = (target_id or "").strip()

    # ═══════════════════════════════════════════════════════════════════
    # TARGET CARD — new browsing-grid card (pill / sparkline / moon line /
    # status tag / actions), and the live grid that renders a row of them.
    # ═══════════════════════════════════════════════════════════════════

    _CARD_PANEL  = "#131f2e"
    _CARD_LINE   = "#1e2d3e"
    _CARD_TEXT   = "#ffffff"
    _CARD_MUTED  = "#aaaaaa"
    _CARD_FAINT  = "#556677"
    _CARD_BLUE   = "#38bdf8"
    _CARD_GREEN  = "#4caf50"
    _CARD_AMBER  = "#f59e0b"
    _CARD_RED    = "#ef5350"

    # Object-type chip (approved "Option C" condensed row design) — its own
    # muted color channel, deliberately not reusing green/amber/red (those
    # already mean imaging condition elsewhere on the row) or blue (the
    # primary-action color). Covers every category _identify_catalogs /
    # NGC_TYPE_CATEGORIES can produce, not just the 5 in OBJECT_TYPE_FILTERS
    # — Asterism/Star/unknown still need a chip, just not a Type-dropdown
    # entry of their own.
    _TYPE_CHIP = {
        "Galaxy":           ("GAL",  "#a78bfa"),
        "Nebula":           ("NEB",  "#2dd4bf"),
        "Planetary Nebula": ("PN",   "#f472b6"),
        "Open Cluster":     ("OC",   "#a3e635"),
        "Globular Cluster": ("GC",   "#818cf8"),
        "Asterism":         ("AST",  "#94a3b8"),
        "Star":             ("STAR", "#94a3b8"),
        "Field":            ("FLD",  "#f2c14e"),   # custom sky point from the sky map
    }
    _TYPE_CHIP_DEFAULT = ("OTH", "#667788")

    def _build_target_card(self, parent, t, max_alt, rise_label, score=None):
        """Build one browsing-grid row for target ``t`` — a dense,
        single-line "list row" (approved "Option C" design, replacing the
        earlier two-column card).

        ``max_alt``/``rise_label`` come straight from a
        ``_scan_visible_targets`` result tuple — ``rise_label`` is "up"
        (already above min-altitude), an "HH:MM" rise time, or ``None``.

        Left to right: accent bar, id + common name, a color-coded
        object-type chip, a flexible middle cluster (altitude sparkline +
        moon-condition icon + a length-capped "peak ##° · HH:MM–HH:MM"
        readout), a visibility pill, and icon-only Frame / Add-to-Tonight
        actions.

        Why this replaces the old stacked card: that layout's sparkline+
        readout row alone needed ~280px, which at a 2-column grid forced
        the whole grid wider than its pane once the toolbar above it grew
        too (the search-box widening that triggered the cropping bug
        report). A single row per target needs roughly half that, and —
        just as importantly — there's only one column left to compete for
        width, so it can't repeat that failure mode. The middle cluster's
        peak/window text is capped to a fixed max length rather than truly
        reflowing with the window (Tk labels have no CSS-style
        text-overflow: ellipsis), which is a deliberately simple,
        deterministic way to guarantee the sparkline/moon-icon/action
        buttons are never the thing that gives up space.

        Every side="right" widget below is packed BEFORE the flexible
        middle cluster (in rightmost-to-leftmost order) precisely so it
        can't happen again: packing an expand=True sibling before a
        fixed-size one lets it greedily claim the fixed one's space too
        (see _open_equip_drawer's docstring for the original lesson this
        mirrors).
        """
        P, LN, TX, MU, FA = (self._CARD_PANEL, self._CARD_LINE, self._CARD_TEXT,
                              self._CARD_MUTED, self._CARD_FAINT)
        BL, GR = self._CARD_BLUE, self._CARD_GREEN

        # "In plan" has to mean "already has an entry under the CURRENTLY
        # selected rig + filter mode" -- the exact same key
        # _add_target_to_plan_direct's duplicate check uses -- not just
        # "this target is on the plan under *some* rig". Otherwise
        # switching rigs leaves every previously-added target showing a
        # stale ✓, even though clicking ✚ for the new rig would actually
        # succeed (it's a different scope/camera, not a duplicate). This
        # also means the icon self-corrects when you switch back to a rig
        # a target really is planned under -- no separate state to track.
        # ...and the reducer: switching 0.80× → 0.75× is a different rig.
        in_plan = self._planned_on_chips(t["id"])
        accent  = GR if in_plan else "#3a4a5c"

        row = tk.Frame(parent, bg=P, highlightthickness=1,
                        highlightbackground=LN, highlightcolor=LN)
        tk.Frame(row, bg=accent, width=3).pack(side="left", fill="y")
        body = tk.Frame(row, bg=P)
        body.pack(side="left", fill="both", expand=True, padx=10, pady=7)

        # ── Right cluster (packed first — see docstring) ────────────────
        if in_plan:
            add_text, add_bg, add_fg = "✓", "#142a1a", GR
        else:
            add_text, add_bg, add_fg = "＋", "#0d1826", MU
        add_btn = tk.Label(body, text=add_text, bg=add_bg, fg=add_fg,
                            font=("Helvetica", 11, "bold"), width=2, cursor="hand2")
        add_btn.pack(side="right")
        add_btn.bind("<Button-1>", lambda e, tid=t["id"]: self._add_target_to_tonight(tid))
        ToolTip(add_btn, "Already in tonight's plan" if in_plan else "Add to Tonight's Plan")

        frame_btn = tk.Label(body, text="🖼", bg=BL, fg="#0a1a26",
                              font=("Helvetica", 11), width=2, cursor="hand2")
        frame_btn.pack(side="right", padx=(4, 6))
        frame_btn.bind("<Button-1>", lambda e, tid=t["id"]: self._frame_from_card(tid))
        ToolTip(frame_btn, "Open the Frame dialog for this target.")

        if rise_label == "up":
            pill_text, pill_fg, pill_bg = "up now", GR, "#142a1a"
        elif rise_label:
            pill_text, pill_fg, pill_bg = f"rises {rise_label}", BL, "#0f2233"
        else:
            pill_text, pill_fg, pill_bg = "—", FA, P
        tk.Label(body, text=pill_text, bg=pill_bg, fg=pill_fg,
                 font=("Helvetica", 9), padx=7, pady=2).pack(side="right", padx=(6, 6))

        # ── Left cluster: tonight-score ring, name, common name, type chip
        if score is not None:
            ring = self._draw_score_ring(body, P, score[0])
            ring.pack(side="left", padx=(0, 8))
            ScoreTip(ring, lambda tt=t, sc=score: (
                f"{tt['id']} · {sc[0]} on {self._insp_chip_rig_label() or 'no rig'}",
                self._score_tip_lines(tt, sc)), is_night=lambda: self.night_mode)
        name_wrap = tk.Frame(body, bg=P)
        name_wrap.pack(side="left")
        tk.Label(name_wrap, text=t["id"], bg=P, fg=TX,
                 font=("Helvetica", 12, "bold")).pack(side="left")
        common = t.get("common", "").split(";")[0].strip()
        if common:
            if len(common) > 20:
                common = common[:19] + "…"
            tk.Label(name_wrap, text="  " + common, bg=P, fg=BL,
                     font=("Helvetica", 9)).pack(side="left")

        abbrev, chip_col = self._TYPE_CHIP.get(t.get("obj_type", ""), self._TYPE_CHIP_DEFAULT)
        chip_wrap = tk.Frame(body, bg="#18232f")
        chip_wrap.pack(side="left", padx=(8, 0))
        tk.Frame(chip_wrap, bg=chip_col, width=3).pack(side="left", fill="y")
        tk.Label(chip_wrap, text=abbrev, bg="#18232f", fg="#cbd5e1",
                 font=("Helvetica", 8, "bold"), padx=5, pady=2).pack(side="left")
        ToolTip(chip_wrap, t.get("obj_type") or "Other")

        # ── Flexible middle cluster: sparkline + moon icon + peak/window ─
        # Packed LAST — the one thing in this row allowed to give up space.
        mid = tk.Frame(body, bg=P)
        mid.pack(side="left", fill="both", expand=True, padx=(10, 6))

        lat, lon = self._get_saved_location()
        spark = tk.Canvas(mid, width=46, height=18, bg=P, highlightthickness=0)
        spark.pack(side="left")
        if lat is not None and lon is not None:
            alts = _dark_window_altitudes(t["ra_deg"], t["dec_deg"], lat, lon)
            if alts:
                lo, hi = min(alts), max(alts)
                rng = (hi - lo) or 1.0
                n = len(alts)
                pts = []
                for i, a in enumerate(alts):
                    x = 1 + (i / (n - 1)) * 44
                    y = 16 - ((a - lo) / rng) * 13
                    pts.extend([x, y])
                line_col = GR if rise_label == "up" else (BL if rise_label else FA)
                if self.night_mode:
                    line_col = "#aa2222" if rise_label else "#551111"
                if len(pts) >= 4:
                    spark.create_line(*pts, fill=line_col, width=1.6, smooth=True)

        stat_bits = [f"peak {max_alt:.0f}°"]
        if lat is not None and lon is not None:
            _tag, icon, note, _impact, _illum, _sep = self._moon_condition(t["ra_deg"], t["dec_deg"])
            moon_lbl = tk.Label(mid, text=icon, bg=P, font=("Helvetica", 10))
            moon_lbl.pack(side="left", padx=(6, 6))
            ToolTip(moon_lbl, note)
            try:
                _min_alt = self._min_alt()
                win_start, win_end, win_hrs, _peak_t, _peak_a, _diag = \
                    _calc_best_imaging_window(t["ra_deg"], t["dec_deg"], lat, lon,
                                               min_alt=_min_alt)
            except Exception:
                win_start = win_end = None
                win_hrs = 0.0
            if win_hrs and win_start and win_end:
                stat_bits.append(f"{win_start}–{win_end}")

        stat_text = " · ".join(stat_bits)
        if len(stat_text) > 24:
            stat_text = stat_text[:23] + "…"
        tk.Label(mid, text=stat_text, bg=P, fg=MU, font=("Helvetica", 9)).pack(side="left")

        # Drag the row onto a Night Strip lane to schedule it there (2d)
        self._bind_row_drag(row, t, skip=(add_btn, frame_btn))
        return row

    def _frame_from_card(self, target_id):
        """Open the modal Frame dialog for a card's target (chart above the
        FOV framing box, per the approved layout).

        This does not reimplement any astronomy/geometry math — it reuses
        ``analyze_framing``/``_analyze_framing_impl``, ``_draw_altitude_chart``,
        ``_draw_fov_overlay``, and the ``_fov_mouse_*``/``_apply_zoom``/
        ``_reset_fov_framing`` handlers completely unchanged. Those methods
        all read/write shared instance attributes (``self.preview_canvas``,
        ``self.alt_canvas``, ``self._rot_label``, ``self._zoom_label``)
        rather than taking widgets as parameters, so this dialog points
        those attributes at its own widgets for as long as it's open and
        clears them (None) when it closes. With nothing to draw into, the
        drawing code skips — see _frame_view_open/_chart_view_open.
        """
        key = target_id.replace(" ", "").upper()
        t = self.targets.get(key) or self.common_names_map.get(key)
        if not t:
            messagebox.showwarning("Target Not Found",
                f"Could not find '{target_id}' in the catalog.")
            return
        # Pin it to the top of the Plan tab's browsing grid — see
        # _mark_grid_touched — so re-finding it later never requires a
        # fresh search.
        self._mark_grid_touched(t["id"])
        if not self.scope_choice.get() or not self.camera_choice.get():
            messagebox.showwarning("Equipment Needed",
                "Choose a scope and camera (via the rig chip) before framing a target.")
            return

        self._set_active_target(target_id)

        dlg = tk.Toplevel(self.root)
        dlg.title(f"Frame — {t['id']}")
        dlg.configure(bg="#0d1620")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        header = tk.Frame(dlg, bg="#0d1620")
        header.pack(fill="x", padx=16, pady=(14, 4))
        common = t.get("common", "").split(";")[0].strip()
        title_txt = t["id"] + (f"   ·   {common}" if common else "")
        tk.Label(header, text=title_txt, bg="#0d1620", fg="#e8eef4",
                 font=("Helvetica", 14, "bold")).pack(side="left")

        # ── Altitude / moon chart — reuses _draw_altitude_chart verbatim ──
        chart_canvas = tk.Canvas(dlg, width=400, height=190, bg="#050810",
                                  highlightthickness=1, highlightbackground="#2e4a63")
        chart_canvas.pack(padx=16, pady=(8, 14))
        # Hover: crosshair + time/altitude readout (and moon rise/set times
        # near those markers) — see _alt_canvas_motion.
        chart_canvas.bind("<Motion>", self._alt_canvas_motion)
        chart_canvas.bind("<Leave>",  self._alt_canvas_leave)

        # ── FOV framing box — reuses _draw_fov_overlay / pan-rotate-zoom verbatim ──
        fov_canvas = tk.Canvas(dlg, width=self._FRAME_FOV_PX, height=self._FRAME_FOV_PX, bg="black",
                                highlightthickness=1, highlightbackground="#2e4a63")
        fov_canvas.pack()
        fov_canvas.create_text(170, 170, text="Loading…", fill="gray", font=("Helvetica", 9))
        tk.Label(dlg, text="drag to pan · drag a corner or the tape to rotate · scroll to zoom",
                 bg="#0d1620", fg="#9fb3c8", font=("Helvetica", 10)).pack(pady=(4, 0))

        # Rotator tape — sets the sensor's sky PA (NINA convention).
        rot_label = PaTape(dlg, on_change=self._frame_pa_changed,
                           is_night=lambda: self.night_mode,
                           value=self._screen_to_sky_pa(self._fov_angle))
        rot_label.pack(fill="x", padx=16, pady=(8, 0))
        cam = self.data["cameras"].get(self.camera_choice.get(), {})
        note = self._pa_match_note(t)
        rot_label.set_match(
            None if note else match_sensor_pa(t.get("pos_ang"), cam.get("sensor_w"), cam.get("sensor_h")),
            t["id"], note)

        ctrl_row = tk.Frame(dlg, bg="#0d1620")
        ctrl_row.pack(pady=(6, 4))
        reset_btn = ttk.Button(ctrl_row, text="⌖ Reset", width=7, command=lambda: self._reset_fov_framing())
        reset_btn.pack(side="left", padx=2)
        tk.Label(ctrl_row, text="|", bg="#0d1620", fg="#2e4a63").pack(side="left", padx=6)
        tk.Label(ctrl_row, text="Zoom:", bg="#0d1620", fg="#778899",
                 font=("Helvetica", 9)).pack(side="left", padx=(0, 2))
        ttk.Button(ctrl_row, text="−", width=2,
                   command=lambda: self._apply_zoom(1 / 1.25)).pack(side="left", padx=1)
        zoom_label = tk.Label(ctrl_row, text="1.0×", bg="#0d1620", fg="#ffffff",
                               font=("Helvetica", 9), width=5)     # fits "0.64×"
        zoom_label.pack(side="left")
        ttk.Button(ctrl_row, text="+", width=2,
                   command=lambda: self._apply_zoom(1.25)).pack(side="left", padx=1)
        fit_btn = ttk.Button(ctrl_row, text="⊡ Fit", width=5, command=self._fov_fit)
        fit_btn.pack(side="left", padx=(6, 1))
        ToolTip(fit_btn, "Zoom so the whole frame is visible")

        # "⤢ Load N° field" — floats on the preview's top-right corner and
        # only shows when the frame or the view runs past the image.
        widen_pill = tk.Label(fov_canvas, text="", font=("Helvetica", 9), padx=10, pady=3,
                              cursor="hand2", highlightthickness=1)
        widen_pill.bind("<Button-1>", lambda e: self._fov_pill_click())

        fov_canvas.bind("<ButtonPress-1>",   self._fov_mouse_down)
        fov_canvas.bind("<B1-Motion>",       self._fov_mouse_drag)
        fov_canvas.bind("<ButtonRelease-1>", self._fov_mouse_up)
        fov_canvas.bind("<Motion>",          self._fov_mouse_hover)
        fov_canvas.bind("<MouseWheel>",      self._fov_mousewheel)
        fov_canvas.bind("<Button-4>",        self._fov_mousewheel)
        fov_canvas.bind("<Button-5>",        self._fov_mousewheel)

        # ── Point the shared FOV/chart attributes at this dialog's widgets ──
        self.preview_canvas  = fov_canvas
        self.alt_canvas      = chart_canvas
        self._rot_label      = rot_label
        self._zoom_label     = zoom_label
        self._fov_widen_pill = widen_pill

        def _restore_originals():
            # Release the dialog's widgets: with no Frame view open, the
            # shared drawing code has nothing to draw into and skips.
            self._dss_wait_stop(self._fov_wait)
            self.preview_canvas = None
            self.alt_canvas     = None
            self._rot_label     = None
            self._zoom_label    = None
            self._fov_widen_pill = None
            self._fov_widen_wait.token += 1      # drop any wider-field fetch in flight

        def _on_cancel():
            _restore_originals()
            dlg.destroy()

        def _on_confirm():
            # Capture framing (pan + rotation) while self.preview_canvas/
            # self._fov_angle still point at THIS dialog's widgets/state —
            # _framed_center converts the accumulated pixel pan using the
            # canvas's current width, so it must run before the originals
            # (a different-sized canvas) are restored.
            framed_ra, framed_dec = self._framed_center(t["ra_deg"], t["dec_deg"])
            rotation_angle = self._screen_to_sky_pa(getattr(self, "_fov_angle", 0.0) or 0.0)
            _restore_originals()
            dlg.destroy()
            try:
                reduction = float(self.reduction_factor.get().rstrip("×x"))
            except ValueError:
                reduction = 1.0
            self._add_target_to_plan_direct(
                t, self.scope_choice.get(), self.camera_choice.get(),
                self.bortle_choice.get(), self.filter_mode.get(), reduction,
                rotation_angle=rotation_angle,
                framed_ra_deg=framed_ra, framed_dec_deg=framed_dec,
                report_text="", allow_update_framing=True)
            # _add_target_to_plan_direct's own async completion callback now
            # triggers the grid rescan itself, once the plan entry has
            # actually landed -- calling it again here, immediately, used
            # to race that background computation and could repopulate the
            # grid from _plan_entries before the new entry was in it,
            # leaving the card's "＋" stuck instead of flipping to "✓".
            # allow_update_framing=True: this dialog exists to dial in a
            # real framing, so if the target's already on tonight's plan
            # (e.g. quick-added earlier with no framing), Confirm should
            # update that plan row's pointing/rotation rather than refuse
            # with "Already Planned" -- that refusal was the reported bug.

        # Already on tonight's plan under this exact rig/filter mode? Then
        # Confirm is going to update that row's framing rather than add a
        # new one (see allow_update_framing above) -- label it accordingly
        # so that's not a surprise.
        _already_planned = self._planned_on_chips(t["id"])

        btn_row = tk.Frame(dlg, bg="#0d1620")
        btn_row.pack(fill="x", padx=16, pady=(6, 16))
        ttk.Button(btn_row, text="Update Framing" if _already_planned else "Confirm Framing",
                   command=_on_confirm).pack(side="right")
        ttk.Button(btn_row, text="Cancel", command=_on_cancel).pack(side="right", padx=(0, 6))

        dlg.protocol("WM_DELETE_WINDOW", _on_cancel)

        # Give the dialog a moment to map before running analysis (matches
        # the defer pattern used elsewhere before this dialog existed).
        # restore_saved_framing: open on the plan's framing for this target
        # even if its DSS image is still cached (see _analyze_framing_impl).
        self.root.after(50, lambda: self.analyze_framing(restore_saved_framing=True))

    def _add_target_to_tonight(self, target_id):
        """Add a card's target straight to Tonight's Plan — no framing
        dialog, no tab jump.

        This is the plain "Add to Tonight" action (as opposed to the
        card's "Frame" button, which opens the modal Frame dialog first).
        Since no interactive framing has happened, it commits the
        catalog's raw RA/Dec with a neutral 0° rotation rather than
        calling ``_framed_center``/reading ``self._fov_angle`` — those
        hold scratch state from whatever was last framed elsewhere in
        the app, and would silently carry over a stale pan/rotation onto
        an unrelated target. Framing first (via the Frame dialog) and
        then confirming is the path that sets a real pan/rotation.
        """
        key = target_id.replace(" ", "").upper()
        t = self.targets.get(key) or self.common_names_map.get(key)
        if not t:
            messagebox.showwarning("Target Not Found",
                f"Could not find '{target_id}' in the catalog.")
            return
        self._mark_grid_touched(t["id"])
        scope_name = self.scope_choice.get()
        cam_name   = self.camera_choice.get()
        if not scope_name or not cam_name:
            messagebox.showwarning("Equipment Needed",
                "Choose a scope and camera (via the rig chip) before adding "
                "a target to tonight's plan.")
            return
        try:
            reduction = float(self.reduction_factor.get().rstrip("×x"))
        except ValueError:
            reduction = 1.0
        self._add_target_to_plan_direct(
            t, scope_name, cam_name, self.bortle_choice.get(),
            self.filter_mode.get(), reduction,
            rotation_angle=self._screen_to_sky_pa(0.0),
            framed_ra_deg=None, framed_dec_deg=None,
            report_text="")

    def _min_alt(self):
        """The one minimum-altitude value (degrees) every scan, window,
        chart and export uses. Edited from Settings or the Filters popover."""
        try:
            return float(self.data.get("settings", {}).get("min_alt", 20))
        except (TypeError, ValueError):
            return 20.0

    def _set_min_alt(self, value):
        """Store a new minimum altitude and sync both editors that show it."""
        v = int(round(float(value)))
        self.data.setdefault("settings", {})["min_alt"] = v
        if hasattr(self, "_grid_min_alt_var") and self._grid_min_alt_var.get().strip() != str(v):
            self._grid_min_alt_var.set(str(v))
        if hasattr(self, "_settings_min_alt"):
            try:
                if int(self._settings_min_alt.get()) != v:
                    self._settings_min_alt.set(v)
                if hasattr(self, "_settings_min_alt_label"):
                    self._settings_min_alt_label.config(text=f"{v}°")
            except (tk.TclError, ValueError):
                pass

    def _grid_scan_finished(self):
        """Mark the grid scan done and run any rescan requested meanwhile."""
        self._grid_scan_running = False
        if getattr(self, "_grid_rescan_pending", False):
            self._grid_rescan_pending = False
            self.root.after(0, self._refresh_visible_grid)

    def _refresh_visible_grid(self, force=False):
        """(Re)build the browsing grid. Runs the catalog scan in a background
        thread so the UI doesn't freeze — but only when something that
        affects the result changed (night, site, minimum altitude, filters,
        catalog) or ``force`` is set (the Rescan button). Otherwise the
        last scan's result is re-rendered straight away, so tab visits,
        day/night switches and plan edits don't pay for a rescan."""
        if getattr(self, "_grid_scan_running", False):
            # A scan is already running with the OLD settings — queue one
            # more so this change isn't lost (see _grid_scan_finished).
            self._grid_rescan_pending = True
            return
        if not hasattr(self, "_grid_inner"):
            return   # tab not built yet
        self._grid_scan_running = True
        self._grid_hint_var.set("Scanning catalog…")

        lat, lon = self._get_saved_location()
        if lat is None or lon is None:
            self._grid_scan_finished()
            self._grid_hint_var.set("Set an observer location in Settings first.")
            self._populate_visible_grid([])
            return

        obj_type = self._grid_type_var.get()

        # Extra filters (Min Altitude / Max Magnitude / Seasonal), set via
        # the toolbar's "Filters" popover.
        min_alt = self._min_alt()
        mag_txt = self._grid_mag_limit_var.get().strip()
        try:
            mag_limit = float(mag_txt) if mag_txt else None
        except ValueError:
            mag_limit = None
        use_surf_br   = self._grid_use_surf_br_var.get()
        seasonal_only = self._grid_seasonal_var.get()

        # "🌙 Tonight" / "🔭 All" mode — All drops the altitude gate so the
        # grid becomes a free browse of the whole catalog (see _set_grid_mode).
        mode = self._grid_mode_var.get()
        require_min_alt = (mode != "all")

        cache_key = (round(_jd_local_noon(), 5), round(lat, 6), round(lon, 6), min_alt,
                     obj_type, mag_limit, use_surf_br, seasonal_only, require_min_alt,
                     tuple(sorted(self.catalog_filter.items())),
                     id(self.targets), len(self.targets), DARK_SUN_ALT)
        cached = getattr(self, "_grid_scan_cache", None)

        def _show(results, fallback_note):
            self._grid_scan_finished()
            shown, pinned_n, total = self._populate_visible_grid(results)
            capped = total > shown
            pin_note = f"{pinned_n} pinned + " if pinned_n else ""
            if mode == "all":
                if capped:
                    hint = (f"{fallback_note}Showing {pin_note}best-placed {shown} of {total} "
                            f"catalog objects — narrow with Type/Magnitude or search directly "
                            f"for a specific target")
                else:
                    hint = (f"{fallback_note}{total} catalog objects "
                            f"(not altitude-limited) · sorted by {self._grid_sort_desc()}")
            else:
                if capped:
                    hint = (f"{fallback_note}Showing {pin_note}best-placed {shown} of {total} "
                            f"visible tonight — narrow with Type/Magnitude to see the rest")
                else:
                    hint = (f"{fallback_note}{total} visible tonight · sorted by "
                            f"{self._grid_sort_desc()} · drag a row onto a rig lane to schedule it")
            self._grid_hint_var.set(hint)

        if not force and cached is not None and cached[0] == cache_key:
            self._grid_inputs = cached[3]
            _show(cached[1], cached[2])
            return

        def _compute():
            try:
                inputs = {}
                results, fallback_note = self._scan_visible_targets(
                    lat, lon, min_alt=min_alt, obj_type=obj_type,
                    mag_limit=mag_limit, use_surf_br=use_surf_br, seasonal_only=seasonal_only,
                    require_min_alt=require_min_alt, inputs_out=inputs)
            except Exception:       # noqa: BLE001 — never leave the grid stuck
                sys.stderr.write(traceback.format_exc())

                def _fail():
                    self._grid_scan_finished()
                    self._grid_hint_var.set("Catalog scan failed — press Rescan to try again.")
                self.root.after(0, _fail)
                return

            def _done():
                self._grid_inputs = inputs
                self._grid_scan_cache = (cache_key, results, fallback_note, inputs)
                _show(results, fallback_note)
            self.root.after(0, _done)

        threading.Thread(target=_compute, daemon=True).start()

    def _mark_grid_touched(self, target_id):
        """Record a target as touched (framed, or added to Tonight straight
        from a card) so _populate_visible_grid pins it at the top of the
        Plan tab's browsing grid — no re-searching for something you're
        actively working on. Re-touching moves it back to the front; a
        plain dict preserves insertion order, so "most recent" is just
        "last in" (read back via reversed() below)."""
        if not hasattr(self, "_grid_touched"):
            self._grid_touched = {}
        self._grid_touched.pop(target_id, None)
        self._grid_touched[target_id] = True

    def _unmark_grid_touched_if_unplanned(self, target_id):
        """Drop ``target_id``'s pin (see _mark_grid_touched) once it's no
        longer in tonight's plan.

        Being "touched" is what keeps a target pinned at the top of the
        browsing grid regardless of the active filters — useful while
        you're actively working with it, but once you remove it from the
        plan there's no reason for it to keep ignoring, say, a Type
        restriction that would otherwise exclude it. A target can have
        several plan entries (one per filter channel, e.g. split LRGB), so
        this only clears the pin once none of them reference it any more.
        """
        if not hasattr(self, "_grid_touched") or target_id not in self._grid_touched:
            return
        if any(e["target_id"] == target_id for e in self._plan_entries):
            return
        del self._grid_touched[target_id]

    _GRID_SORTS = (("best", "★ Best tonight"), ("alt", "Altitude"), ("transit", "Transit"))

    def _grid_sort_mode(self):
        """The search list's sort: "best" (tonight score), "alt" or "transit"."""
        m = self.data.get("settings", {}).get("grid_sort", "best")
        return m if m in dict(self._GRID_SORTS) else "best"

    def _grid_sort_desc(self):
        return {"best": "tonight score", "alt": "peak altitude",
                "transit": "peak time"}[self._grid_sort_mode()]

    def _set_grid_sort(self, mode):
        """Sort control clicked: remember it and re-render (no rescan)."""
        self.data.setdefault("settings", {})["grid_sort"] = mode
        self._persist_data()
        self._update_grid_sort_seg()
        self._refresh_visible_grid()

    def _update_grid_sort_seg(self):
        """Highlight the active sort on the hint line's segment."""
        segs = getattr(self, "_grid_sort_segs", None)
        if not segs:
            return
        nm = getattr(self, "night_mode", False)
        cur = self._grid_sort_mode()
        for key, lbl in segs.items():
            if key == cur:
                lbl.config(bg="#aa1a1a" if nm else "#38bdf8", fg="#0b0000" if nm else "#04202e")
            else:
                lbl.config(bg="#1a0404" if nm else "#1a2b3c", fg="#882222" if nm else "#8ea3b8")

    def _grid_nb_frac(self):
        """Share of the active filter set that's narrowband (0 for a color
        camera) — softens the Moon factor of the tonight score."""
        cam = self.camera_choice.get()
        if self._camera_is_color(cam):
            return 0.0
        fs = self.data.get("filter_sets", {}).get(self.filter_mode.get()) or {}
        mem = fs.get("members") or []
        if not mem:
            return 0.0
        return sum(1 for m in mem if m.get("type") == "narrowband") / len(mem)

    def _grid_scores(self, tuples):
        """{target id: (score, parts, inputs, framing)} for the search list,
        on the active rig (framing left out when no rig is chosen)."""
        inputs = getattr(self, "_grid_inputs", None)
        if inputs is None:
            inputs = self._grid_inputs = {}
        lat, lon = self._get_saved_location()
        dark_range = None
        fov = None
        if hasattr(self, "scope_choice"):
            fov = self._rig_fov(self.scope_choice.get(), self.camera_choice.get(),
                                self.reduction_factor.get())
        nb = self._grid_nb_frac() if hasattr(self, "camera_choice") else 0.0
        out = {}
        for t, _max_alt, _rise in tuples:
            tid = t["id"]
            if tid not in inputs and lat is not None and lon is not None:
                if dark_range is None:
                    dark_range = _dark_jd_range(lat, lon)
                inputs[tid] = _tonight_inputs(t["ra_deg"], t["dec_deg"], lat, lon,
                                              self._min_alt(), dark_range)
            inp = inputs.get(tid)
            fr = self._target_framing(t, fov[0], fov[1]) if fov and fov[0] > 0 else None
            score, parts = tonight_score(inp, fr["span_pct"] if fr else None,
                                         fr["fits"] if fr else True, nb)
            out[tid] = (score, parts, inp, fr)
        return out

    def _score_colors(self, score):
        """(ring, track) colors for a score in the current theme."""
        if getattr(self, "night_mode", False):
            ring = "#ff4040" if score >= 80 else "#b04010" if score >= 55 else "#661111"
            return ring, "#2a0808"
        ring = "#4ade80" if score >= 80 else "#fbbf24" if score >= 55 else "#64748b"
        return ring, "#1c2b3d"

    def _draw_score_ring(self, parent, bg, score):
        """A 30 px ring: the arc's sweep is the score, the number inside."""
        cv = tk.Canvas(parent, width=30, height=30, bg=bg, highlightthickness=0)
        ring, track = self._score_colors(score)
        cv.create_oval(3, 3, 27, 27, outline=track, width=4)
        if score > 0:
            cv.create_arc(3, 3, 27, 27, start=90, extent=-min(359.9, score * 3.6),
                          style="arc", outline=ring, width=4)
        cv.create_text(15, 15, text=str(score), font=("Helvetica", 9, "bold"),
                       fill="#cc0000" if getattr(self, "night_mode", False) else "#e6edf5")
        return cv

    def _score_tip_lines(self, t, sc):
        """Breakdown rows for the score popover: (label, part 0–1 or None, text)."""
        score, parts, inp, fr = sc
        if not inp or inp["dark_h"] <= 0:
            return [("Dark", 0.0, "not above your min altitude in the dark")]
        free = inp["moonfree_h"]
        up = inp["dark_h"] - free
        if up < 0.05:
            moon_txt = "moon-free all night"
        elif inp["illum"] <= 0.10:
            moon_txt = f"Moon up {up:.1f} h but only {inp['illum'] * 100:.0f}% lit"
        else:
            moon_txt = f"up {up:.1f} h, {inp['sep']:.0f}° away, {inp['illum'] * 100:.0f}% lit"
        lines = [("Dark", parts["dark"], f"{inp['dark_h']:.1f} h above {self._min_alt():.0f}°"),
                 ("Moon", parts["moon"], f"{free:.1f} h moon-free · {moon_txt}"),
                 ("Altitude", parts["alt"], f"peak {inp['peak']:.0f}° at "
                                            f"{_jd_to_local_hhmm(inp['peak_jd'])}")]
        if parts["fit"] is None:
            lines.append(("Framing", None, "no rig chosen — not scored"))
        elif fr and not fr["fits"]:
            lines.append(("Framing", 0.0, f"too big for this rig ({fr['span_pct']:.0f}%)"))
        else:
            lines.append(("Framing", parts["fit"], f"spans {fr['span_pct']:.0f}% of the frame"))
        return lines

    def _populate_visible_grid(self, results):
        """Rebuild the grid's card widgets from a _scan_visible_targets
        result list.

        Anything touched this session (see _mark_grid_touched) is pinned at
        the top, most-recently-touched first, even if it doesn't match the
        current scan/filters — computing its altitude/rise data fresh in
        that case. The remaining scan results follow in their original
        (altitude-sorted) order. GRID_CARD_CAP (see its comment) still
        bounds the total shown, but only trims the non-pinned tail — a
        touched target is never bumped off by the cap.

        Returns (shown, pinned_count, total) so the caller can build an
        accurate "Showing X of Y" hint.
        """
        for w in self._grid_inner.winfo_children():
            w.destroy()
        # Single column (Option C) — the earlier 2-column grid required
        # each card to fit in half the pane's width, and once the toolbar
        # above it grew (the search-box widening fix), two cards competing
        # for width was what actually got cropped. A single dense row per
        # target has no sibling column to compete with.
        cols = 1
        for c in range(cols):
            self._grid_inner.grid_columnconfigure(c, weight=1, uniform="gridcol")

        touched_ids = list(reversed(self._grid_touched)) if hasattr(self, "_grid_touched") else []
        by_id = {tup[0]["id"]: tup for tup in results}
        pinned, seen = [], set()
        if touched_ids:
            lat, lon = self._get_saved_location()
            min_alt = self._min_alt()
            dark_range = _dark_jd_range(lat, lon) if lat is not None and lon is not None else None
            for tid in touched_ids:
                if tid in seen:
                    continue
                seen.add(tid)
                if tid in by_id:
                    pinned.append(by_id[tid])
                elif dark_range is not None:
                    # Catalog targets are keyed by their own id, but custom
                    # ones (sky-map fields like "Field J2114+4713", or
                    # "LBN 302") by the compact upper-case key — try both,
                    # or a custom target never shows up here to re-frame.
                    ckey = tid.replace(" ", "").upper()
                    t = (self.targets.get(tid) or self.common_names_map.get(tid)
                         or self.targets.get(ckey) or self.common_names_map.get(ckey))
                    if not t:
                        continue
                    max_alt, rise_label = _alt_rise_tonight(
                        t["ra_deg"], t["dec_deg"], lat, lon, min_alt, dark_range)
                    pinned.append((t, max_alt, rise_label))
                # No saved location yet: skip computing a touched-but-unscanned
                # target rather than showing it with meaningless altitude data.

        others = [tup for tup in results if tup[0]["id"] not in seen]
        scores = self._grid_scores(pinned + others)
        self._grid_last_scores = scores
        mode = self._grid_sort_mode()
        if mode == "best":
            others.sort(key=lambda tup: (-scores[tup[0]["id"]][0], -tup[1]))
        elif mode == "transit":
            inp = getattr(self, "_grid_inputs", {}) or {}
            others.sort(key=lambda tup: ((inp.get(tup[0]["id"]) or {}).get("peak_jd", 9e9), -tup[1]))
        # "alt": the scan's own peak-altitude order
        budget = max(0, GRID_CARD_CAP - len(pinned))
        ordered = pinned + others[:budget]

        row_offset = 0
        if pinned:
            tk.Label(self._grid_inner, text="RECENTLY TOUCHED", bg="#0e1a28", fg="#556677",
                     font=("Helvetica", 8, "bold")).grid(
                row=0, column=0, columnspan=cols, sticky="w", padx=2, pady=(0, 4))
            row_offset = 1

        for idx, (t, max_alt, rise_label) in enumerate(ordered):
            card = self._build_target_card(self._grid_inner, t, max_alt, rise_label,
                                           score=scores.get(t["id"]))
            r, c = divmod(idx, cols)
            card.grid(row=r + row_offset, column=c, sticky="nsew", padx=6, pady=4)
            self._bind_wheel(card, self._grid_canvas, recursive=True)

        # Fresh cards are built with day colors. The grid fills in
        # asynchronously (after its background scan), so it lands AFTER
        # anything else re-themed the tab — e.g. switching back to Tonight's
        # Plan re-applied night mode for the plan rail, then this scan
        # finished and repainted the grid in day colors. Re-apply here, the
        # same way _refresh_plan_tree does for its cards.
        if getattr(self, "night_mode", False):
            self._apply_night_mode()
        self._update_grid_sort_seg()          # the walker repaints the segment

        return len(ordered), len(pinned), len(pinned) + len(others)

    def _build_plan_left_pane(self, parent):
        """Build the browsing grid — the left half of the Plan tab. The
        right half is the Tonight's Plan rail (see setup_plan_tab).

        Toolbar (left to right): the Tonight/All mode segment, the rig
        chip, a catalog search box that jumps straight to Frame for any
        target, one consolidated "⚙ Filters" popover (Object Type,
        Catalogs, Min Altitude / Max Magnitude / Seasonal — see
        _show_unified_filters_popup), and an icon-only Rescan. Keeping the
        filters in one popover leaves the toolbar narrow enough for the
        wide search box."""
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill="x", pady=(0, 8))

        # ── 🌙 Tonight / 🔭 All mode segment ─────────────────────────────
        # "All" drops the
        # altitude gate entirely (see _scan_visible_targets' require_min_alt)
        # so the grid becomes a free browse of the whole catalog — lets a
        # search for something not currently favorable stay on the list
        # instead of only opening Frame and disappearing, and supports
        # planning future sessions. Forces "Seasonal only" off while active,
        # since that's itself a curated tonight-relevant subset.
        self._grid_mode_var = tk.StringVar(value="tonight")
        self._grid_prior_seasonal = True
        seg_wrap = tk.Frame(toolbar, bg="#1a2b3c", highlightthickness=1, highlightbackground="#1e2d3e")
        seg_wrap.pack(side="left")
        self._grid_seg_tonight = tk.Label(seg_wrap, text="🌙 Tonight", font=("Helvetica", 9, "bold"),
                                           padx=10, pady=5, cursor="hand2")
        self._grid_seg_tonight.pack(side="left")
        self._grid_seg_all = tk.Label(seg_wrap, text="🔭 All", font=("Helvetica", 9, "bold"),
                                       padx=10, pady=5, cursor="hand2")
        self._grid_seg_all.pack(side="left")
        self._grid_seg_tonight.bind("<Button-1>", lambda e: self._set_grid_mode("tonight"))
        self._grid_seg_all.bind("<Button-1>", lambda e: self._set_grid_mode("all"))
        ToolTip(self._grid_seg_tonight, "Only objects above your minimum\naltitude tonight.")
        ToolTip(self._grid_seg_all, "Every catalog object, regardless of\n"
                                     "tonight's altitude — for planning ahead.\n"
                                     "Search results also stay on this list.")
        self._update_grid_mode_seg()

        # ── Rig chip — opens/closes the equipment drawer ────────────────
        # "ACTIVE RIG" caption + a glowing pill (blue-tinted fill/border plus
        # a green live-status dot), per the approved design round.
        chip_wrap = tk.Frame(toolbar, bg="#1e2d3e")
        chip_wrap.pack(side="left", padx=(14, 0))

        tk.Label(chip_wrap, text="ACTIVE RIG", bg="#1e2d3e", fg="#7eb8d4",
                 font=("Helvetica", 8, "bold")).pack(side="left", padx=(0, 8))

        self._rig_chip_pill = tk.Frame(chip_wrap, bg="#0f2233", cursor="hand2",
                                        highlightthickness=2, highlightbackground="#1f4a63")
        self._rig_chip_pill.pack(side="left")

        self._rig_chip_dot = tk.Canvas(self._rig_chip_pill, width=8, height=8,
                                        bg="#0f2233", highlightthickness=0, cursor="hand2")
        self._rig_chip_dot.pack(side="left", padx=(10, 6), pady=7)
        self._rig_chip_dot.create_oval(1, 1, 7, 7, fill="#34d399", outline="")

        self._rig_chip_btn = tk.Label(self._rig_chip_pill, bg="#0f2233", fg="#38bdf8",
                                       font=("Helvetica", 9, "bold"),
                                       padx=0, pady=7, cursor="hand2")
        self._rig_chip_btn.pack(side="left", padx=(0, 12))

        for _w in (self._rig_chip_pill, self._rig_chip_dot, self._rig_chip_btn):
            _w.bind("<Button-1>", lambda e: self._toggle_equip_drawer())
            ToolTip(_w, "Active equipment — click to switch\nrigs or tweak scope/camera/filter.")
        self._update_rig_chip_label()
        self.rig_choice.trace_add('write', lambda *a: self._update_rig_chip_label())

        # ── Catalog search — jump straight to any target, whether or not
        # it's in tonight's visible list below. Reuses the exact floating
        # suggestion popup the Explore search box uses (see the
        # "Search plumbing" section near _explore_on_search_key) rather
        # than a fresh implementation.
        # Font matches whatever ttk.Button actually renders with (its style
        # is never explicitly given a font, so this is the live theme
        # default) rather than a guessed size — that's the "match the
        # button" ask. A dedicated "PlanSearch.TEntry" style adds vertical
        # padding for a taller box without touching every other Entry in
        # the app; the placeholder style shares that same padding so the
        # box doesn't resize when the placeholder appears/disappears.
        _btn_font = ttk.Style().lookup("TButton", "font") or "TkDefaultFont"
        self.plan_search = ttk.Entry(toolbar, width=26, font=_btn_font,
                                     style="PlanSearch.TEntry")
        self.plan_search.pack(side="left", padx=(14, 0))
        ToolTip(self.plan_search, "Search by catalog ID (M42, NGC 224) or\n"
                                   "common name — opens straight into Frame,\n"
                                   "even if it's not in tonight's list below.")
        self.plan_search.bind("<KeyRelease>", self._plan_on_search_key)
        self.plan_search.bind("<Return>", lambda e: (self._hide_suggestions(), self._plan_search_submit()))
        self.plan_search.bind("<Escape>", lambda e: self._hide_suggestions())
        self.plan_search.bind("<FocusIn>", lambda e: self._plan_search_clear_placeholder())
        self.plan_search.bind("<FocusOut>", self._plan_search_on_focus_out)

        # A plain "it's a text box" placeholder — a dedicated style so the
        # gray only ever applies while the placeholder itself is showing;
        # swapping back to the "PlanSearch.TEntry" style (rather than
        # setting an instance-level foreground override) means the real
        # typed text keeps tracking the normal day/night TEntry color
        # automatically, instead of getting stuck at whichever color was
        # current when the placeholder was last cleared.
        style = ttk.Style()
        style.configure("PlanSearch.TEntry", padding=(8, 6))
        style.configure("PlanSearchPlaceholder.TEntry", foreground="#667788", padding=(8, 6))
        # TEntry's own style.map forces foreground back to the normal text
        # color in the "!disabled"/"focus"/"" states (see _setup_day_styles),
        # and a derived style inherits that map unless it defines its own —
        # without this override the placeholder text rendered in the normal
        # white/red day/night color instead of gray, no matter what
        # style.configure() above set as the plain default.
        style.map("PlanSearchPlaceholder.TEntry",
                  foreground=[("!disabled", "#667788"), ("focus", "#667788"), ("", "#667788")])
        self._plan_search_placeholder_active = False
        self._plan_search_show_placeholder()

        # ── Extra filters (Min Altitude / Max Magnitude / Seasonal) ─────
        # Seeded from the saved settings default but not written back to
        # it — kept in-memory for this session only.
        self._grid_touched         = {}   # target_id -> True, insertion-order = touch order (see _mark_grid_touched)
        self._grid_type_var        = tk.StringVar(value="All Types")
        self._grid_min_alt_var     = tk.StringVar(
            value=str(int(self._min_alt())))
        self._grid_mag_limit_var   = tk.StringVar(value="")
        self._grid_use_surf_br_var = tk.BooleanVar(value=False)
        self._grid_seasonal_var    = tk.BooleanVar(value=True)

        # Packed right-to-left: the first side="right" widget claims the
        # rightmost slot, so Rescan (icon-only, to save width) is packed
        # first to end up rightmost, then the single unified Filters
        # button just left of it.
        rescan_btn = ttk.Button(toolbar, text="🔄", width=3,
                                 command=lambda: self._refresh_visible_grid(force=True))
        rescan_btn.pack(side="right")
        ToolTip(rescan_btn, "Re-run the scan (e.g. after changing\nyour observer location).")

        self._unified_filters_btn = ttk.Button(toolbar, text="⚙ Filters ▾",
                                                command=self._toggle_unified_filters_popup)
        self._unified_filters_btn.pack(side="right", padx=(6, 0))
        ToolTip(self._unified_filters_btn,
                "Object type, catalogs (NGC/IC/Messier/\nCaldwell/Sharpless), min altitude, max\n"
                "magnitude, and seasonal-only — all in one place.")
        self._update_unified_filters_btn_label()

        self._grid_hint_var = tk.StringVar(value="")
        _hint_bg = DAY_TAB_BG              # the tab's own background, like the hint text
        hint_row = tk.Frame(parent, bg=_hint_bg)
        hint_row.pack(fill="x", pady=(0, 6))
        tk.Label(hint_row, text="Sort", bg=_hint_bg, fg="#778899",
                 font=("Helvetica", 9)).pack(side="left", padx=(0, 6))
        sort_wrap = tk.Frame(hint_row, bg="#1a2b3c", highlightthickness=1,
                             highlightbackground="#2e4a63")
        sort_wrap.pack(side="left")
        self._grid_sort_segs = {}
        for key, text in self._GRID_SORTS:
            lbl = tk.Label(sort_wrap, text=text, font=("Helvetica", 9, "bold"),
                           padx=9, pady=2, cursor="hand2")
            lbl.pack(side="left")
            lbl.bind("<Button-1>", lambda e, k=key: self._set_grid_sort(k))
            self._grid_sort_segs[key] = lbl
        ToolTip(self._grid_sort_segs["best"],
                "Tonight score for the active rig: dark time 35%,\n"
                "Moon 25%, altitude 20%, framing 20%.\nHover a row's ring for the breakdown.")
        ToolTip(self._grid_sort_segs["transit"], "Earliest peak first")
        self._update_grid_sort_seg()
        ttk.Label(hint_row, textvariable=self._grid_hint_var,
                  font=("Helvetica", 9), foreground="#778899").pack(side="left", padx=(10, 0))

        grid_frame = ttk.Frame(parent)
        grid_frame.pack(fill="both", expand=True)
        self._grid_canvas = tk.Canvas(grid_frame, bg="#0e1a28", highlightthickness=0)
        grid_scroll = ttk.Scrollbar(grid_frame, orient="vertical",
                                     command=self._grid_canvas.yview)
        self._grid_inner = tk.Frame(self._grid_canvas, bg="#0e1a28")
        self._grid_inner.bind("<Configure>",
            lambda e: self._grid_canvas.configure(scrollregion=self._grid_canvas.bbox("all")))
        self._grid_canvas.create_window((0, 0), window=self._grid_inner, anchor="nw", tags="inner")
        self._grid_canvas.bind("<Configure>",
            lambda e: self._grid_canvas.itemconfig("inner", width=e.width))
        self._grid_canvas.configure(yscrollcommand=grid_scroll.set)
        self._grid_canvas.pack(side="left", fill="both", expand=True)
        grid_scroll.pack(side="right", fill="y")
        self._bind_wheel(self._grid_canvas, self._grid_canvas)
        self._bind_wheel(self._grid_inner, self._grid_canvas)

        # First fill happens once the tab is actually visible (see
        # _on_tab_changed), same lazy-load pattern as the rest of the app.

    # ── Plan tab search (shares the floating suggestion popup,
    # same pattern as _explore_on_search_key / _explore_select_suggestion) ──

    _PLAN_SEARCH_PLACEHOLDER = "Search catalog…"

    def _plan_search_show_placeholder(self):
        """Show the gray "Search catalog…" hint text — only when the box
        is actually empty, so this never clobbers real (possibly emptied-
        then-refocused) user input."""
        if self.plan_search.get():
            return
        self._plan_search_placeholder_active = True
        self.plan_search.insert(0, self._PLAN_SEARCH_PLACEHOLDER)
        self.plan_search.configure(style="PlanSearchPlaceholder.TEntry")

    def _plan_search_clear_placeholder(self):
        """Clear the placeholder (called on focus-in) and restore the
        normal (padded) entry style so typed text tracks the current
        day/night color instead of staying gray."""
        if self._plan_search_placeholder_active:
            self._plan_search_placeholder_active = False
            self.plan_search.delete(0, tk.END)
            self.plan_search.configure(style="PlanSearch.TEntry")

    def _plan_search_on_focus_out(self, event):
        """Focus left the search box — keep the existing suggestion-popup
        dismissal, and re-show the placeholder if the box was left empty."""
        self.root.after(150, self._hide_suggestions)
        if not self.plan_search.get():
            self._plan_search_show_placeholder()

    def _plan_on_search_key(self, event):
        """Key release in the Plan tab's catalog search — drive the shared
        floating suggestion popup."""
        if event.keysym in ("Up", "Down", "Return", "Escape", "Tab"):
            return
        self._update_floating_suggestions(entry=self.plan_search,
                                           on_select=self._plan_select_suggestion)

    def _plan_select_suggestion(self, target_id):
        """Suggestion clicked — open that target straight into the Frame
        dialog, whether or not it's in tonight's visible-grid list."""
        self._hide_suggestions()
        self.plan_search.delete(0, tk.END)
        self._frame_from_card(target_id)

    def _plan_search_submit(self):
        """Enter pressed in the Plan tab's search box — same catalog-key
        normalization as Explore's search, then opens straight
        into Frame (_frame_from_card does its own not-found warning)."""
        raw = self.plan_search.get().strip().upper().replace(" ", "")
        if not raw:
            return
        raw = self._normalize_catalog_key(raw)
        self.plan_search.delete(0, tk.END)
        self._frame_from_card(raw)

    # ── Plan tab's consolidated "⚙ Filters" popover ─────────────────────
    # Object Type, Catalogs (NGC/IC/Messier/Caldwell/Sharpless/Other), and
    # Min Altitude / Max Magnitude / Seasonal, in one popup.
    # Embedded Frame + .place(), not a Toplevel — two overrideredirect
    # Toplevels (this popup and a tooltip) fight over z-order on macOS.

    def _toggle_unified_filters_popup(self):
        """Show or hide the consolidated Filters popup."""
        if self._unified_filters_popup and self._unified_filters_popup.winfo_exists():
            self._close_unified_filters_popup()
            return
        self._show_unified_filters_popup()

    def _show_unified_filters_popup(self):
        """Build the consolidated Filters popup beneath the Filters button.

        Catalog checkboxes and the Type combobox are rebuilt fresh each
        time the popup opens (cheap, and avoids any dangling-widget
        bookkeeping between opens) — the same pattern the old standalone
        catalog-filter popup already used.
        """
        if self._unified_filters_popup and self._unified_filters_popup.winfo_exists():
            self._close_unified_filters_popup()

        nm = getattr(self, "night_mode", False)
        bg_panel   = "#2a0000" if nm else "#1e2d3e"
        bg_active  = "#330000" if nm else "#263545"
        bg_field   = "#1a0000" if nm else "#132233"
        border_col = "#882222" if nm else "#2e4a63"
        fg_primary = "#cc0000" if nm else "#cbd9e5"
        fg_dim     = "#882222" if nm else "#6a8aa8"
        fg_muted   = "#552222" if nm else "#445566"

        popup = tk.Frame(self.root, bg=bg_panel,
                          highlightthickness=1, highlightbackground=border_col)
        self._unified_filters_popup = popup

        self.root.update_idletasks()
        self._unified_filters_btn.update_idletasks()
        btn_x = self._unified_filters_btn.winfo_rootx() - self.root.winfo_rootx()
        btn_y = self._unified_filters_btn.winfo_rooty() - self.root.winfo_rooty()
        btn_h = self._unified_filters_btn.winfo_height()
        btn_w = self._unified_filters_btn.winfo_width()
        popup_w = 230
        # Right-align under the button — it sits at the toolbar's right
        # edge, so left-aligning could run the popup off-window.
        popup.place(x=btn_x + btn_w - popup_w, y=btn_y + btn_h + 2, width=popup_w, height=440)
        popup.lift()

        # ── Object Type ──────────────────────────────────────────────
        tk.Label(popup, text="OBJECT TYPE", bg=bg_panel, fg=fg_dim,
                 font=("Helvetica", 8, "bold")).pack(anchor="w", padx=10, pady=(8, 4))
        type_combo = ttk.Combobox(popup, textvariable=self._grid_type_var,
                                   values=OBJECT_TYPE_FILTERS, state="readonly")
        type_combo.pack(fill="x", padx=10, pady=(0, 8))
        type_combo.bind("<<ComboboxSelected>>", lambda e: self._on_unified_filters_change())

        tk.Frame(popup, bg=border_col, height=1).pack(fill="x", padx=10, pady=(0, 8))

        # ── Catalogs ──────────────────────────────────────────────────
        cat_header = tk.Frame(popup, bg=bg_panel)
        cat_header.pack(fill="x", padx=10, pady=(0, 4))
        tk.Label(cat_header, text="CATALOGS", bg=bg_panel, fg=fg_dim,
                 font=("Helvetica", 8, "bold")).pack(side="left")
        none_lbl = tk.Label(cat_header, text="None", bg=bg_panel, fg=fg_dim,
                             font=("Helvetica", 8, "underline"), cursor="hand2")
        none_lbl.pack(side="right")
        none_lbl.bind("<Button-1>", lambda e: self._set_all_catalog_filters(False))
        self._bind_link_hover(none_lbl, normal=fg_dim, hover=fg_primary)
        tk.Label(cat_header, text="·", bg=bg_panel, fg=fg_muted,
                 font=("Helvetica", 8)).pack(side="right", padx=5)
        all_lbl = tk.Label(cat_header, text="All", bg=bg_panel, fg=fg_dim,
                            font=("Helvetica", 8, "underline"), cursor="hand2")
        all_lbl.pack(side="right")
        all_lbl.bind("<Button-1>", lambda e: self._set_all_catalog_filters(True))
        self._bind_link_hover(all_lbl, normal=fg_dim, hover=fg_primary)

        counts = self._count_targets_by_catalog()
        cat_order = ["NGC", "IC", "Messier", "Caldwell", "Sharpless", "Other"]
        self._catalog_filter_vars = {}
        for cat in cat_order:
            row = tk.Frame(popup, bg=bg_panel, cursor="hand2")
            row.pack(fill="x", padx=4, pady=1)
            var = tk.BooleanVar(value=self.catalog_filter.get(cat, True))
            self._catalog_filter_vars[cat] = var
            cb = tk.Checkbutton(row, text=cat, variable=var,
                                 bg=bg_panel, fg=fg_primary, selectcolor=bg_panel,
                                 activebackground=bg_active, activeforeground=fg_primary,
                                 font=("Helvetica", 10), anchor="w", padx=4,
                                 command=lambda c=cat: self._on_catalog_filter_change(c))
            cb.pack(side="left", padx=(4, 0))
            count = counts.get(cat, 0)
            tk.Label(row, text=f"{count:,}", bg=bg_panel, fg=fg_dim,
                      font=("Helvetica", 9)).pack(side="right", padx=(0, 10))

        tk.Frame(popup, bg=border_col, height=1).pack(fill="x", padx=10, pady=(6, 8))

        # ── Min Altitude / Max Magnitude / Seasonal ──────────────────
        tk.Label(popup, text="OTHER", bg=bg_panel, fg=fg_dim,
                 font=("Helvetica", 8, "bold")).pack(anchor="w", padx=10, pady=(0, 4))

        row1 = tk.Frame(popup, bg=bg_panel)
        row1.pack(fill="x", padx=10, pady=(0, 6))
        tk.Label(row1, text="Min. Altitude", bg=bg_panel, fg=fg_primary,
                 font=("Helvetica", 10)).pack(side="left")
        tk.Label(row1, text="°", bg=bg_panel, fg=fg_dim,
                 font=("Helvetica", 10)).pack(side="right")
        alt_entry = tk.Entry(row1, textvariable=self._grid_min_alt_var, width=4,
                              bg=bg_field, fg=fg_primary, insertbackground=fg_primary,
                              relief="flat", highlightthickness=1, highlightbackground=border_col)
        alt_entry.pack(side="right", padx=(0, 4))
        alt_entry.bind("<Return>", lambda e: self._on_unified_filters_change())
        alt_entry.bind("<FocusOut>", lambda e: self._on_unified_filters_change())

        row2 = tk.Frame(popup, bg=bg_panel)
        row2.pack(fill="x", padx=10, pady=(0, 2))
        tk.Label(row2, text="Max Magnitude", bg=bg_panel, fg=fg_primary,
                 font=("Helvetica", 10)).pack(side="left")
        mag_entry = tk.Entry(row2, textvariable=self._grid_mag_limit_var, width=4,
                              bg=bg_field, fg=fg_primary, insertbackground=fg_primary,
                              relief="flat", highlightthickness=1, highlightbackground=border_col)
        mag_entry.pack(side="right")
        mag_entry.bind("<Return>", lambda e: self._on_unified_filters_change())
        mag_entry.bind("<FocusOut>", lambda e: self._on_unified_filters_change())
        ToolTip(mag_entry, "Leave blank to show all magnitudes.")

        surf_cb = tk.Checkbutton(popup, text="Use surface brightness",
                                  variable=self._grid_use_surf_br_var,
                                  bg=bg_panel, fg=fg_primary, selectcolor=bg_panel,
                                  activebackground=bg_panel, activeforeground=fg_primary,
                                  font=("Helvetica", 9), anchor="w",
                                  command=self._on_unified_filters_change)
        surf_cb.pack(fill="x", padx=6, pady=(0, 4))

        tk.Frame(popup, bg=border_col, height=1).pack(fill="x", padx=10, pady=(2, 6))

        season_cb = tk.Checkbutton(popup, text="Seasonal targets only",
                                    variable=self._grid_seasonal_var,
                                    bg=bg_panel, fg=fg_primary, selectcolor=bg_panel,
                                    activebackground=bg_panel, activeforeground=fg_primary,
                                    font=("Helvetica", 9), anchor="w",
                                    command=self._on_unified_filters_change)
        # Disabled while the "🔭 All" mode is active — seasonal is itself a
        # curated tonight-relevant subset, which fights "show me everything".
        if self._grid_mode_var.get() == "all":
            season_cb.config(state="disabled")
        season_cb.pack(fill="x", padx=6, pady=(0, 8))
        self._grid_seasonal_cb = season_cb

        # Same Cocoa Tk paint bug _kick_paint already works around elsewhere
        # (see its docstring) — freshly-created Entry widgets on macOS can
        # stay blank until the pointer physically enters them. Kick the two
        # text fields right away instead of waiting for the user's mouse.
        self._kick_paint([alt_entry, mag_entry])

        self._unified_filters_click_binding = self.root.bind(
            "<Button-1>", self._maybe_close_unified_filters_popup, add="+")
        self._unified_filters_escape_binding = self.root.bind(
            "<Escape>", lambda e: self._close_unified_filters_popup(), add="+")

    def _maybe_close_unified_filters_popup(self, event):
        """Close the unified filters popup if the click landed outside it
        (and outside the Filters button, which toggles it itself)."""
        popup = self._unified_filters_popup
        if not popup or not popup.winfo_exists():
            return
        px, py = popup.winfo_rootx(), popup.winfo_rooty()
        pw, ph = popup.winfo_width(), popup.winfo_height()
        if px <= event.x_root <= px + pw and py <= event.y_root <= py + ph:
            return
        if hasattr(self, "_unified_filters_btn"):
            btn = self._unified_filters_btn
            bx, by = btn.winfo_rootx(), btn.winfo_rooty()
            bw, bh = btn.winfo_width(), btn.winfo_height()
            if bx <= event.x_root <= bx + bw and by <= event.y_root <= by + bh:
                return
        self._close_unified_filters_popup()

    def _close_unified_filters_popup(self):
        """Tear down the unified filters popup and its root-level bindings."""
        if getattr(self, "_unified_filters_click_binding", None):
            try:
                self.root.unbind("<Button-1>", self._unified_filters_click_binding)
            except (tk.TclError, AttributeError):
                pass
            self._unified_filters_click_binding = None
        if getattr(self, "_unified_filters_escape_binding", None):
            try:
                self.root.unbind("<Escape>", self._unified_filters_escape_binding)
            except (tk.TclError, AttributeError):
                pass
            self._unified_filters_escape_binding = None
        if self._unified_filters_popup and self._unified_filters_popup.winfo_exists():
            self._unified_filters_popup.destroy()
        self._unified_filters_popup = None

    def _on_unified_filters_change(self):
        """Any control in the unified Filters popup changed — validate,
        store the minimum altitude (it is the app-wide value, shared with
        Settings), refresh the Filters button's dot, and re-scan."""
        try:
            new_alt = float(self._grid_min_alt_var.get())
            if not -5.0 <= new_alt <= 85.0:
                raise ValueError
        except (TypeError, ValueError):
            new_alt = None
            self._grid_min_alt_var.set(str(int(self._min_alt())))
        if new_alt is not None and int(round(new_alt)) != int(self._min_alt()):
            self._set_min_alt(new_alt)
            self._persist_data()
        mag_txt = self._grid_mag_limit_var.get().strip()
        if mag_txt:
            try:
                float(mag_txt)
            except ValueError:
                self._grid_mag_limit_var.set("")
        self._update_unified_filters_btn_label()
        self._refresh_visible_grid()

    def _update_unified_filters_btn_label(self):
        """Light up the Filters button's "•" indicator when any filter is
        off its default: object type, catalogs, min-altitude setting, mag
        limit, surface-brightness toggle, or seasonal-only.

        Seasonal-only is excluded from this check while "🔭 All" mode is
        active — it's forced off by the mode itself, not a user choice, so
        it shouldn't make the Filters button look "active" on its own.
        """
        if not hasattr(self, "_unified_filters_btn"):
            return
        default_alt = str(int(self._min_alt()))
        in_all_mode = getattr(self, "_grid_mode_var", None) is not None \
            and self._grid_mode_var.get() == "all"
        catalogs_restricted = self.catalog_filter is not None and \
            not all(self.catalog_filter.values())
        type_restricted = getattr(self, "_grid_type_var", None) is not None \
            and self._grid_type_var.get() != "All Types"
        active = (type_restricted
                  or catalogs_restricted
                  or self._grid_min_alt_var.get().strip() != default_alt
                  or bool(self._grid_mag_limit_var.get().strip())
                  or self._grid_use_surf_br_var.get()
                  or (not self._grid_seasonal_var.get() and not in_all_mode))
        self._unified_filters_btn.config(text="⚙ Filters • ▾" if active else "⚙ Filters ▾")

    def _set_grid_mode(self, mode):
        """Switch the Plan tab grid between "tonight" (altitude/seasonal
        gated) and "all" (free browse — every catalog object regardless of
        tonight's altitude, so a search result or a target you're planning
        ahead for stays on the list instead of disappearing)."""
        if mode == self._grid_mode_var.get():
            return
        self._grid_mode_var.set(mode)
        if mode == "all":
            self._grid_prior_seasonal = self._grid_seasonal_var.get()
            self._grid_seasonal_var.set(False)
        else:
            self._grid_seasonal_var.set(getattr(self, "_grid_prior_seasonal", True))
        seasonal_cb = getattr(self, "_grid_seasonal_cb", None)
        if seasonal_cb is not None and seasonal_cb.winfo_exists():
            seasonal_cb.config(state="disabled" if mode == "all" else "normal")
        self._update_unified_filters_btn_label()
        self._update_grid_mode_seg()
        self._refresh_visible_grid()

    def _update_grid_mode_seg(self):
        """Restyle the Tonight/All segment labels to match the active mode."""
        if not hasattr(self, "_grid_seg_tonight"):
            return
        mode = self._grid_mode_var.get()
        for lbl, key in ((self._grid_seg_tonight, "tonight"), (self._grid_seg_all, "all")):
            if mode == key:
                lbl.config(bg="#38bdf8", fg="#0e1a28")
            else:
                lbl.config(bg="#1a2b3c", fg="#556677")

    def _update_rig_chip_label(self):
        """Refresh the Plan tab's rig-chip text to match the active rig."""
        if not hasattr(self, "_rig_chip_btn"):
            return
        name = self.rig_choice.get() or "Custom…"
        self._rig_chip_btn.config(text=f"⚙ {name}")

    def _select_rig_chip(self, name):
        """Apply a saved rig chosen from the equipment drawer's chip row.

        Setting the StringVar alone doesn't fire <<ComboboxSelected>> (that
        only fires on user interaction with the combobox widget itself), so
        this calls the same handler the dropdown uses to actually apply the
        rig's equipment snapshot."""
        self.rig_choice.set(name)
        self._on_rig_selected()
        self._close_equip_drawer()
        self._open_equip_drawer()   # rebuild so the chip row highlights the new active rig

    def _toggle_equip_drawer(self):
        if getattr(self, "_equip_drawer", None) is not None:
            self._close_equip_drawer()
        else:
            self._open_equip_drawer()

    def _open_equip_drawer(self):
        """Open the equipment slide-in drawer (Option 2, approved) over the
        right edge of the Plan tab.

        The drawer has its own Combobox widgets bound to the shared
        StringVars (self.scope_choice, self.reduction_factor,
        self.camera_choice, self.filter_mode), so Tk keeps every view of a
        selection in sync. Dropdown options (values=) come from
        self._scope_names / _camera_names / _filter_choices and are kept
        current by refresh_dropdowns() while the drawer is open.

        Bortle (sky darkness) is deliberately NOT shown here — it isn't
        equipment, it's a single global "sky conditions" setting that lives
        in the header, and this drawer is scoped to "ACTIVE EQUIPMENT" /
        rig settings. Showing a second view of it under a rig's name would
        wrongly imply it's part of that rig.

        Known simplification: this appears/disappears instantly rather than
        sliding, and there's no dimmed "scrim" over the rest of the tab like
        the mockup — both are cosmetic and cheap to add later if wanted.
        """
        if getattr(self, "_equip_drawer", None) is not None or not hasattr(self, "_plan_split"):
            return

        DRAWER_W = 330
        drawer = tk.Frame(self._plan_split, bg="#131f2e",
                           highlightthickness=1, highlightbackground="#2e4a63")
        drawer.place(relx=1.0, rely=0.0, anchor="ne", relheight=1.0, width=DRAWER_W)
        drawer.lift()
        self._equip_drawer = drawer
        # Resolve the place() geometry now, synchronously — otherwise a
        # drawer rebuilt immediately after a prior one closes (e.g. from
        # _select_rig_chip) can get children packed before Tk has computed
        # this frame's actual height from relheight, and pack silently
        # declines to map anything that doesn't yet fit.
        self.root.update_idletasks()

        head = tk.Frame(drawer, bg="#131f2e")
        head.pack(fill="x", padx=16, pady=(14, 10))
        tk.Label(head, text="ACTIVE EQUIPMENT", bg="#131f2e", fg="#7eb8d4",
                 font=("Helvetica", 10, "bold")).pack(side="left")
        tk.Button(head, text="✕", relief="flat", bd=0, bg="#131f2e", fg="#778899",
                  activebackground="#131f2e", activeforeground="#ffffff",
                  cursor="hand2", command=self._close_equip_drawer).pack(side="right")

        body = tk.Frame(drawer, bg="#131f2e")
        body.pack(fill="both", expand=True, padx=16)

        tk.Label(body, text="SAVED RIGS", bg="#131f2e", fg="#556677",
                 font=("Helvetica", 8, "bold")).pack(anchor="w", pady=(0, 8))
        chips_wrap = tk.Frame(body, bg="#131f2e")
        chips_wrap.pack(fill="x", pady=(0, 16))

        # Chips wrap onto additional rows instead of overflowing the fixed
        # drawer width — plenty of vertical room, no reason to let a rig
        # with several saved chips get clipped. Tk's pack/grid don't wrap
        # on their own, so this measures each chip's rendered width up
        # front (via tkfont, before the widget is ever created — a Label's
        # master can't be changed after construction, so we have to know
        # which row a chip belongs to before building it) and starts a new
        # row Frame whenever the next chip would overflow.
        CHIP_FONT = ("Helvetica", 9)
        CHIP_GAP  = 6
        chip_font_obj = tkfont.Font(family=CHIP_FONT[0], size=CHIP_FONT[1])
        # DRAWER_W matches the width= passed to drawer.place() above; body's
        # own padx=16 (both sides) is the only other thing eating into it.
        available_w = DRAWER_W - 2 * 16 - 6   # small safety margin

        def _chip_width(text, bordered=False):
            # padx=10 both sides (Label's padx param) + ~2px for chips that
            # also carry a 1px highlightthickness border (the "+ New rig" chip).
            return chip_font_obj.measure(text) + 20 + (2 if bordered else 0)

        rows = [tk.Frame(chips_wrap, bg="#131f2e")]
        rows[0].pack(fill="x", anchor="w")
        row_w = [0]

        def _place_chip(name, bordered=False, **label_kwargs):
            w = _chip_width(name, bordered) + CHIP_GAP
            if row_w[0] > 0 and row_w[0] + w > available_w:
                rows.append(tk.Frame(chips_wrap, bg="#131f2e"))
                rows[-1].pack(fill="x", anchor="w")
                row_w[0] = 0
            # A single rig name long enough to exceed the whole drawer width
            # has nowhere to wrap TO — starting a new row wouldn't help a
            # chip that's wider than the drawer itself. Wrap its own text
            # internally instead of letting it overflow sideways.
            wrap_kwargs = {}
            if w - CHIP_GAP > available_w:
                wrap_kwargs["wraplength"] = available_w - 20
                wrap_kwargs["justify"] = "left"
            chip = tk.Label(rows[-1], text=name, font=CHIP_FONT,
                             padx=10, pady=4, cursor="hand2", **wrap_kwargs, **label_kwargs)
            chip.pack(side="left", padx=(0, CHIP_GAP), pady=(0, 6))
            row_w[0] += w
            return chip

        active_rig = self.rig_choice.get()
        for name in self._rig_names:
            is_active = (name == active_rig)
            chip = _place_chip(name,
                                bg=("#0f2233" if is_active else "#1a2836"),
                                fg=("#7eb8d4" if is_active else "#aabbcc"))
            chip.bind("<Button-1>", lambda e, n=name: self._select_rig_chip(n))
        add_chip = _place_chip("+ New rig", bordered=True,
                                bg="#131f2e", fg="#556677",
                                highlightthickness=1, highlightbackground="#2e4a63")
        add_chip.bind("<Button-1>", lambda e: self._open_save_rig_dialog())

        tk.Label(body, text=f"{active_rig or 'CUSTOM'} SETTINGS".upper(),
                 bg="#131f2e", fg="#556677", font=("Helvetica", 8, "bold")
                 ).pack(anchor="w", pady=(0, 8))
        field_stack = tk.Frame(body, bg="#131f2e")
        field_stack.pack(fill="x")

        def _row(label, values, var):
            r = tk.Frame(field_stack, bg="#1a2836")
            r.pack(fill="x", pady=(0, 6))
            tk.Label(r, text=label, bg="#1a2836", fg="#7a8a9a",
                     font=("Helvetica", 8), width=8, anchor="w").pack(
                     side="left", padx=(8, 4), pady=6)
            dd = ttk.Combobox(r, textvariable=var, values=values, state="readonly")
            dd.pack(side="left", fill="x", expand=True, padx=(0, 8), pady=4)
            return dd

        self._drawer_scope_dd  = _row("Scope",   self._scope_names,  self.scope_choice)
        _row("Reducer", REDUCTION_CHOICES, self.reduction_factor)
        self._drawer_camera_dd = _row("Camera",  self._camera_names, self.camera_choice)

        # Filter row/combobox — built here but shown only for mono cameras;
        # toggle_filter_visibility (already trace-bound to camera_choice)
        # packs/forgets it (mono cameras only).
        self._drawer_filter_row = tk.Frame(field_stack, bg="#1a2836")
        tk.Label(self._drawer_filter_row, text="Filter", bg="#1a2836", fg="#7a8a9a",
                 font=("Helvetica", 8), width=8, anchor="w").pack(
                 side="left", padx=(8, 4), pady=6)
        self._drawer_filter_dd = ttk.Combobox(
            self._drawer_filter_row, textvariable=self.filter_mode,
            values=self._filter_choices, state="readonly")
        self._drawer_filter_dd.pack(side="left", fill="x", expand=True, padx=(0, 8), pady=4)
        self.toggle_filter_visibility()

        foot = tk.Frame(drawer, bg="#131f2e")
        foot.pack(fill="x", padx=16, pady=14)
        ttk.Button(foot, text="Manage Rigs",
                   command=self._open_manage_rigs_dialog).pack(side="left")
        ttk.Button(foot, text="Done", command=self._close_equip_drawer).pack(side="right")

    def _close_equip_drawer(self):
        """Destroy the drawer and its widgets. Nothing needs to be handed
        back anywhere — the drawer's widgets only share StringVars with
        the rest of the app (see _open_equip_drawer)."""
        drawer = getattr(self, "_equip_drawer", None)
        if drawer is None:
            return
        self._drawer_filter_row = None
        drawer.destroy()
        self._equip_drawer = None

    def setup_plan_tab(self):
        """Build the Plan tab in the Night Strip layout: the Rig Lanes
        across the top with the Plan dock (totals and Save / Load / Report /
        Send to NINA / Clear) along their bottom edge; below them the
        browsing grid (left) and the Inspector for the selected block
        (right). Adding a target commits straight to _plan_entries (see
        _add_target_to_plan_direct)."""
        tab_outer = ttk.Frame(self.tab_plan)
        tab_outer.pack(fill="both", expand=True)
        STRIP_BG = "#050810"

        # ── Night Strip (Rig Lanes) — packed first, at the top, so its
        # height is reserved before the expanding grid below takes the rest.
        self._gantt_strip = tk.Frame(tab_outer, bg=STRIP_BG, highlightthickness=1,
                                      highlightbackground="#2e4a63")
        gantt_header = tk.Frame(self._gantt_strip, bg=STRIP_BG)
        gantt_header.pack(fill="x", padx=12, pady=(6, 2))
        tk.Label(gantt_header, text="NIGHT STRIP", bg=STRIP_BG, fg="#7eb8d4",
                 font=("Helvetica", 9, "bold")).pack(side="left")
        tk.Label(gantt_header, text="·  one lane per rig  ·  click a block to inspect it, drag to move it",
                 bg=STRIP_BG, fg="#556677", font=("Helvetica", 9)).pack(side="left", padx=(6, 0))
        self._gantt_collapse_btn = tk.Label(gantt_header, text="⌄ collapse", bg=STRIP_BG,
                 fg="#38bdf8", font=("Helvetica", 9, "underline"), cursor="hand2")
        self._gantt_collapse_btn.pack(side="right")
        self._gantt_collapse_btn.bind("<Button-1>", lambda e: self._toggle_gantt_strip())

        self._gantt_body = tk.Frame(self._gantt_strip, bg=STRIP_BG)
        self._gantt_body.pack(fill="x")
        self._gantt_collapsed = False

        self.queue_gantt = tk.Canvas(self._gantt_body, height=190, bg=STRIP_BG,
                                     highlightthickness=0)
        self.queue_gantt.pack(fill="x", padx=12, pady=(0, 2))
        self.queue_gantt.bind("<ButtonPress-1>",   self._gantt_press)
        self.queue_gantt.bind("<B1-Motion>",       self._gantt_drag)
        self.queue_gantt.bind("<ButtonRelease-1>", self._gantt_release)
        self.queue_gantt.bind("<Motion>",          self._gantt_motion)
        self.queue_gantt.bind("<Configure>",       lambda e: self._draw_queue_gantt())
        self.queue_gantt.bind("<Map>",             lambda e: self.root.after(20, self._draw_queue_gantt))

        self._build_plan_dock(self._gantt_body, STRIP_BG)
        self._gantt_strip.pack(side="top", fill="x", padx=12, pady=(10, 0))

        # ── Below: browsing grid (left) | Inspector (right) ──
        split = ttk.Frame(tab_outer)
        split.pack(side="top", fill="both", expand=True)
        self._plan_split = split   # equipment drawer overlays this

        leftpane = ttk.Frame(split)
        leftpane.pack(side="left", fill="both", expand=True, padx=(20, 10), pady=10)
        self._build_plan_left_pane(leftpane)

        rightpane = tk.Frame(split, width=380, bg="#0e1a28", highlightthickness=1,
                             highlightbackground="#1e2d3e")
        rightpane.pack(side="left", fill="y", padx=(0, 20), pady=10)
        rightpane.pack_propagate(False)
        self._build_inspector(rightpane)

        self._plan_card_selected = None     # selected plan row (its block is the selection)

        # Plan shortcuts: Ctrl+S save, Ctrl+O load (⌘ on macOS).
        mod = "Command" if sys.platform == "darwin" else "Control"
        self.root.bind(f"<{mod}-s>", lambda e: (self._save_session_as(), "break")[1])
        self.root.bind(f"<{mod}-o>", lambda e: (self._load_session(), "break")[1])

    def _build_plan_dock(self, parent, bg):
        """The Plan dock: totals on the left, plan actions on the right,
        along the bottom edge of the Night Strip (approved Option A)."""
        dock = tk.Frame(parent, bg=bg)
        dock.pack(fill="x", padx=12, pady=(4, 10))
        tk.Frame(dock, bg="#1c2b3d", height=1).pack(fill="x", pady=(0, 8))
        row = tk.Frame(dock, bg=bg)
        row.pack(fill="x")

        self._plan_total_alloc_var = tk.StringVar(value="—")
        self._plan_total_int_var   = tk.StringVar(value="—")
        self._plan_total_subs_var  = tk.StringVar(value="—")
        for var, cap in ((self._plan_total_alloc_var, "ALLOCATED"),
                         (self._plan_total_int_var, "INTEGRATION"),
                         (self._plan_total_subs_var, "SUBS")):
            box = tk.Frame(row, bg=bg)
            box.pack(side="left", padx=(0, 22))
            tk.Label(box, textvariable=var, bg=bg, fg="#ffffff",
                     font=("Helvetica", 13, "bold")).pack(anchor="w")
            tk.Label(box, text=cap, bg=bg, fg="#8ea3b8",
                     font=("Helvetica", 7, "bold")).pack(anchor="w")

        # Buttons, right to left (packed side="right").
        mod = "⌘" if sys.platform == "darwin" else "Ctrl+"
        self._dock_button(row, "✕ Clear", self._clear_plan, "danger",
                          "Remove every target from tonight's plan.")
        self._dock_button(row, "🔭 Send to NINA", self._export_nina, "nina",
                          "Export tonight's plan as a NINA target set\n(.ninaTargetSet) for import into N.I.N.A.\n"
                          "Each target becomes a CaptureSequenceList\nwith its sub-exposure and sub-count filled in.")
        self._dock_button(row, "📄 Report", self._export_session, "normal",
                          "Save tonight's plan as a text or HTML report.\nThe HTML report embeds a per-target altitude chart;\n"
                          "choose the format in the Save dialog's file-type list.")
        self._dock_button(row, "📂 Load", self._load_session, "normal",
                          f"Load a saved session into tonight's plan.  ({mod}O)")
        self._dock_button(row, "💾 Save", self._save_session_as, "normal",
                          f"Save tonight's plan to a named .json file.  ({mod}S)")

        # Timeline notes ("Scheduled 7 targets…") sit between totals and buttons.
        self._gantt_note_lbl = tk.Label(row, text="", bg=bg, fg="#cc8800",
                                        font=("Helvetica", 9, "italic"), anchor="w")
        self._gantt_note_lbl.pack(side="left", fill="x", expand=True, padx=(4, 8))

    def _dock_button(self, parent, text, command, kind, tip):
        """One Plan-dock button (a Label with hover), packed to the right."""
        day = {"normal": ("#132235", "#e6edf5", "#23384f", "#1d3350"),
               "nina":   ("#22c55e", "#04210f", "#22c55e", "#34d399"),
               "danger": ("#050810", "#fca5a5", "#4a1d24", "#2a1015")}[kind]
        bg, fg, edge, hover = day
        btn = tk.Label(parent, text=text, bg=bg, fg=fg, cursor="hand2",
                       font=("Helvetica", 10, "bold" if kind == "nina" else "normal"),
                       padx=12, pady=5, highlightthickness=1, highlightbackground=edge)
        btn.pack(side="right", padx=(6, 0))
        btn.bind("<Button-1>", lambda e: command())
        btn._lb_day = (bg, fg, edge)
        self.__dict__.setdefault("_dock_btns", []).append(btn)
        if self.night_mode:
            btn.config(bg="#1a0000", fg="#cc0000", highlightbackground="#4a1010")

        def _enter(e):
            if self.night_mode:
                btn.config(bg="#3a0000", fg="#ff5555")
            else:
                btn.config(bg=hover)

        def _leave(e):
            if self.night_mode:
                btn.config(bg="#1a0000", fg="#cc0000")
            else:
                btn.config(bg=bg, fg=fg)
        btn.bind("<Enter>", _enter, add="+")
        btn.bind("<Leave>", _leave, add="+")
        ToolTip(btn, tip)
        return btn

    def _theme_dock_buttons(self):
        """Dock/Inspector buttons in the current theme (their borders and
        the NINA green aren't covered by the night recolor walker)."""
        live = []
        for b in getattr(self, "_dock_btns", []):
            try:
                if self.night_mode:
                    b.config(bg="#1a0000", fg="#cc0000", highlightbackground="#4a1010")
                else:
                    bg, fg, edge = b._lb_day
                    b.config(bg=bg, fg=fg, highlightbackground=edge)
                live.append(b)
            except tk.TclError:
                pass                    # destroyed (Inspector rebuilt)
        self._dock_btns = live

    def _build_inspector(self, parent):
        """Right-hand Inspector shell — its content is rebuilt by
        _refresh_plan_tree for the selected block."""
        self._insp_body = tk.Frame(parent, bg="#0e1a28")
        self._insp_body.pack(fill="both", expand=True, padx=14, pady=(10, 10))
        self._insp_body.bind("<Configure>", lambda e: self.root.after_idle(self._insp_fit))

    def _make_icon_button(self, parent, icon, command, tooltip_text,
                          base_fg="#e6eef6", hover_fg="#ffffff"):
        """Build one icon-only "button" (a plain Label with a click binding
        and a hover pill) for the Plan tab's action toolbar and similar
        icon rows. Returns the Label so callers can restyle it further if
        needed.

        Frameless: near-white icon on the panel color, with a soft pill
        behind it on hover. The background is the app's panel color
        (DAY_TAB_BG), NOT a ttk style lookup — this row is built before
        _setup_day_styles runs, so a lookup returned the native theme's
        light background on Windows (white buttons). Hover follows night
        mode, since the night recolor walker sets these labels' resting
        colors but not their hover ones."""
        bg = DAY_TAB_BG
        lbl = tk.Label(parent, text=icon, bg=bg, fg=base_fg,
                       font=("Helvetica", 15), cursor="hand2", padx=7, pady=2)
        lbl.pack(side="left", padx=(0, 2))
        lbl.bind("<Button-1>", lambda e: command())

        def _enter(e):
            if getattr(self, "night_mode", False):
                lbl.config(bg="#3a0000", fg="#ff5555")
            else:
                lbl.config(bg="#2e4a63", fg=hover_fg)

        def _leave(e):
            if getattr(self, "night_mode", False):
                lbl.config(bg="#1a0000", fg="#cc0000")
            else:
                lbl.config(bg=bg, fg=base_fg)
        lbl.bind("<Enter>", _enter)
        lbl.bind("<Leave>", _leave)
        ToolTip(lbl, tooltip_text)
        return lbl

    def _toggle_gantt_strip(self):
        """Collapse/expand the full-width schedule-timeline strip.

        Collapsing hides _gantt_body (canvas + note label) but leaves the
        header (with the collapse/expand toggle) visible. _draw_queue_gantt
        already bails out early via winfo_ismapped() when collapsed, so no
        further guard is needed here.
        """
        self._gantt_collapsed = not self._gantt_collapsed
        if self._gantt_collapsed:
            self._gantt_body.pack_forget()
            self._gantt_collapse_btn.config(text="⌃ expand")
        else:
            self._gantt_body.pack(fill="x")
            self._gantt_collapse_btn.config(text="⌄ collapse")
            self.root.after(20, self._draw_queue_gantt)

    @staticmethod
    def _wheel_steps(event):
        """Scroll steps for a <MouseWheel> event. Windows reports deltas as
        ±120 per notch; macOS reports small ints (often 1-3) per event, so
        a naive ``delta / 120`` rounds to 0 there and the wheel never moves."""
        if abs(event.delta) >= 120:
            return int(-1 * (event.delta / 120))
        if event.delta:
            return -1 if event.delta > 0 else 1
        return 0

    def _bind_wheel(self, widget, canvas, recursive=False):
        """Make the mouse wheel over ``widget`` (and, with ``recursive``,
        every descendant) scroll ``canvas``.

        Tk routes wheel events to the widget under the cursor, so once
        cards or rows cover a canvas, the canvas itself never sees them —
        every child needs the binding. Uses one bind tag per canvas (bound
        once with bind_class) instead of a separate callback per widget,
        so rebuilding a long list stays cheap."""
        tag = f"wheel{canvas}"
        bound = self.__dict__.setdefault("_wheel_tags", set())
        if tag not in bound:
            bound.add(tag)
            def _scroll(e, c=canvas):
                steps = self._wheel_steps(e)
                if steps:
                    c.yview_scroll(steps, "units")
            self.root.bind_class(tag, "<MouseWheel>", _scroll)
            self.root.bind_class(tag, "<Button-4>", lambda e, c=canvas: c.yview_scroll(-1, "units"))
            self.root.bind_class(tag, "<Button-5>", lambda e, c=canvas: c.yview_scroll(1, "units"))

        def _add(w):
            tags = w.bindtags()
            if tag not in tags:
                w.bindtags((tag,) + tuple(tags))
            if recursive:
                for child in w.winfo_children():
                    _add(child)
        _add(widget)

    def setup_settings_tab(self):
        """Build the Settings panel — observer location, analysis preferences, data management."""
        # Scrollable container so the panel fits shorter windows (the catalog
        # section can run past the bottom).  `outer` stays a ttk.Frame, so the
        # cards/labels render exactly as before — it just lives in the canvas.
        _sb_bg = ttk.Style().lookup("TFrame", "background") or "#1e2d3e"
        self._settings_canvas = tk.Canvas(self.tab_settings, bg=_sb_bg,
                                          highlightthickness=0)
        _settings_sb = ttk.Scrollbar(self.tab_settings, orient="vertical",
                                     command=self._settings_canvas.yview)
        self._settings_canvas.configure(yscrollcommand=_settings_sb.set)
        _settings_sb.pack(side="right", fill="y")
        self._settings_canvas.pack(side="left", fill="both", expand=True)

        outer = ttk.Frame(self._settings_canvas, padding=(20, 10))
        outer.bind("<Configure>", lambda e: self._settings_canvas.configure(
            scrollregion=self._settings_canvas.bbox("all")))
        self._settings_canvas.create_window((0, 0), window=outer,
                                            anchor="nw", tags="inner")
        self._settings_canvas.bind("<Configure>", lambda e:
            self._settings_canvas.itemconfig("inner", width=e.width))

        # Title
        ttk.Label(outer, text="Settings",
                  font=("Helvetica", 16, "bold")).pack(anchor="w", pady=(0, 2))
        ttk.Label(outer, text="Observer location, analysis preferences, data management",
                  font=("Helvetica", 10), foreground="#556677").pack(anchor="w", pady=(0, 14))

        # ── OBSERVER LOCATION ─────────────────────────────────────────────
        loc_card = self._make_settings_card(outer, "OBSERVER LOCATION", "#38bdf8")

        # Location-profile selector — named sites for dark-site travelers
        prof_row = ttk.Frame(loc_card)
        prof_row.pack(fill="x", padx=8, pady=(4, 0))
        ttk.Label(prof_row, text="Location:").grid(row=0, column=0, padx=4, pady=2, sticky="e")
        self._settings_loc_choice = tk.StringVar(value=self.data.get("active_location", ""))
        self._settings_loc_combo = ttk.Combobox(
            prof_row, textvariable=self._settings_loc_choice, state="readonly",
            width=22, values=self._location_names())
        self._settings_loc_combo.grid(row=0, column=1, padx=4, pady=2, sticky="w")
        self._settings_loc_combo.bind("<<ComboboxSelected>>", self._on_settings_location_selected)
        ttk.Button(prof_row, text="☆ Save",
                   command=self._open_save_location_dialog).grid(row=0, column=2, padx=(8, 2), pady=2)
        ttk.Button(prof_row, text="⚙ Manage",
                   command=self._open_manage_locations_dialog).grid(row=0, column=3, padx=2, pady=2)
        if hasattr(self, "bortle_choice"):
            ttk.Label(prof_row, text="Sky (Bortle):").grid(row=0, column=4, padx=(16, 4), pady=2,
                                                           sticky="e")
            site_bortle = ttk.Combobox(prof_row, textvariable=self.bortle_choice, state="readonly",
                                       width=20, values=list(BORTLE_FACTORS.keys()))
            site_bortle.grid(row=0, column=5, padx=4, pady=2, sticky="w")
            ToolTip(site_bortle, "This site's sky darkness — saved with the site,\n"
                                 "and the same control as the header's SKY.")
        ToolTip(self._settings_loc_combo,
                "Switch between saved observing sites.\n"
                "Save the current coordinates as a profile with ☆,\n"
                "or rename/delete saved sites with ⚙.")

        loc_row = ttk.Frame(loc_card)
        loc_row.pack(fill="x", padx=8, pady=4)

        ttk.Label(loc_row, text="Latitude:").grid(row=0, column=0, padx=4, pady=2, sticky="e")
        self._settings_lat_var = tk.StringVar()
        lat_entry = ttk.Entry(loc_row, textvariable=self._settings_lat_var, width=14)
        lat_entry.grid(row=0, column=1, padx=4, pady=2)

        ttk.Label(loc_row, text="Longitude:").grid(row=0, column=2, padx=(12, 4), pady=2, sticky="e")
        self._settings_lon_var = tk.StringVar()
        lon_entry = ttk.Entry(loc_row, textvariable=self._settings_lon_var, width=14)
        lon_entry.grid(row=0, column=3, padx=4, pady=2)

        ttk.Button(loc_row, text="📍 Auto-detect",
                   command=self._settings_autodetect_location).grid(row=0, column=4, padx=(12, 4), pady=2)

        # Manual save — only needed if user types coordinates by hand
        ttk.Button(loc_row, text="Save",
                   command=self._settings_save_location).grid(row=0, column=5, padx=4, pady=2)
        ToolTip(lat_entry, "Edit manually and press Save, or use Auto-detect")

        self._settings_loc_status = ttk.Label(loc_card, text="", font=("Helvetica", 9))
        self._settings_loc_status.pack(anchor="w", padx=8, pady=(0, 6))

        # Load saved location into the fields and show status
        saved_lat, saved_lon = self._get_saved_location()
        if saved_lat is not None:
            self._settings_lat_var.set(f"{saved_lat:.4f}")
            self._settings_lon_var.set(f"{saved_lon:.4f}")
            self._settings_loc_status.config(text="✅ Location saved", foreground="#4caf50")

        # ── ANALYSIS PREFERENCES ──────────────────────────────────────────
        pref_card = self._make_settings_card(outer, "ANALYSIS PREFERENCES", "#f59e0b")

        pref_grid = ttk.Frame(pref_card)
        pref_grid.pack(fill="x", padx=8, pady=4)

        # C-constant
        ttk.Label(pref_grid, text="C-constant (sub-exposure factor):").grid(
            row=0, column=0, padx=4, pady=4, sticky="w")
        self._settings_c_var = tk.StringVar(value=str(C_VALUE))
        c_entry = ttk.Entry(pref_grid, textvariable=self._settings_c_var, width=8)
        c_entry.grid(row=0, column=1, padx=4, pady=4, sticky="w")
        ttk.Label(pref_grid, text="Controls the sky-noise multiplier for recommended exposure",
                  font=("Helvetica", 9), foreground="#556677").grid(
            row=0, column=2, padx=(8, 4), pady=4, sticky="w")

        # Default Bortle
        ttk.Label(pref_grid, text="Default Bortle class:").grid(
            row=1, column=0, padx=4, pady=4, sticky="w")
        self._settings_default_bortle = tk.StringVar(
            value=self.data.get("settings", {}).get("default_bortle", "4 (Rural/Suburban)"))
        bortle_combo = ttk.Combobox(pref_grid, textvariable=self._settings_default_bortle,
                                     values=list(BORTLE_FACTORS.keys()), state="readonly", width=22)
        bortle_combo.grid(row=1, column=1, columnspan=2, padx=4, pady=4, sticky="w")

        # Default allocated hours
        ttk.Label(pref_grid, text="Default allocated hours:").grid(
            row=2, column=0, padx=4, pady=4, sticky="w")
        self._settings_default_alloc_hrs = tk.StringVar(
            value=str(self.data.get("settings", {}).get("default_alloc_hrs", "4.0")))
        alloc_entry = ttk.Entry(pref_grid, textvariable=self._settings_default_alloc_hrs, width=8)
        alloc_entry.grid(row=2, column=1, padx=4, pady=4, sticky="w")
        ttk.Label(pref_grid, text="h   (set to 0 to always use tonight's dark-window duration)",
                  font=("Helvetica", 9), foreground="#556677").grid(
            row=2, column=2, padx=(8, 4), pady=4, sticky="w")

        # Minimum altitude slider
        ttk.Label(pref_grid, text="Minimum altitude:").grid(
            row=3, column=0, padx=4, pady=4, sticky="w")
        self._settings_min_alt = tk.IntVar(
            value=int(self._min_alt()))
        min_alt_scale = ttk.Scale(pref_grid, from_=10, to=60,
                                   variable=self._settings_min_alt, orient="horizontal",
                                   length=160, command=lambda v: self._settings_min_alt_label.config(
                                       text=f"{int(float(v))}°"))
        min_alt_scale.grid(row=3, column=1, padx=4, pady=4, sticky="w")
        self._settings_min_alt_label = ttk.Label(pref_grid,
            text=f"{self._settings_min_alt.get()}°", width=5, anchor="w")
        self._settings_min_alt_label.grid(row=3, column=2, padx=4, pady=4, sticky="w")

        # Save preferences button
        ttk.Button(pref_card, text="Save Preferences",
                   command=self._settings_save_preferences).pack(anchor="w", padx=8, pady=(4, 8))

        # ── DATA MANAGEMENT ───────────────────────────────────────────────
        data_card = self._make_settings_card(outer, "DATA MANAGEMENT", "#8b5cf6")

        data_grid = ttk.Frame(data_card)
        data_grid.pack(fill="x", padx=8, pady=4)

        # NINA profile import
        ttk.Label(data_grid, text="NINA profile import:").grid(
            row=0, column=0, padx=4, pady=4, sticky="w")
        ttk.Button(data_grid, text="Import NINA Profile",
                   command=self._import_nina_profile).grid(
            row=0, column=1, padx=4, pady=4, sticky="w")
        self._settings_nina_profile_status = ttk.Label(data_grid, text="",
            font=("Helvetica", 9), foreground="#556677")
        self._settings_nina_profile_status.grid(row=0, column=2, padx=(8, 4), pady=4, sticky="w")
        self._update_nina_profile_status()

        # Catalog re-download
        ttk.Label(data_grid, text="NGC/IC catalog:").grid(
            row=1, column=0, padx=4, pady=4, sticky="w")
        ttk.Button(data_grid, text="Re-download",
                   command=self._settings_redownload_catalog).grid(
            row=1, column=1, padx=4, pady=4, sticky="w")
        self._settings_catalog_status = ttk.Label(data_grid, text="",
            font=("Helvetica", 9), foreground="#4caf50")
        self._settings_catalog_status.grid(row=1, column=2, padx=(8, 4), pady=4, sticky="w")
        self._update_catalog_status()

        # DSS cache clear
        ttk.Label(data_grid, text="DSS image cache:").grid(
            row=2, column=0, padx=4, pady=4, sticky="w")
        ttk.Button(data_grid, text="Clear cache",
                   command=self._settings_clear_dss_cache).grid(
            row=2, column=1, padx=4, pady=4, sticky="w")

        # ── Sky-map catalog tiers ─────────────────────────────────────────
        sky_card = self._make_settings_card(outer, "SKY-MAP CATALOG", "#5dcaa5")
        ttk.Label(sky_card,
                  text="Extra star & deep-sky detail for the embedded sky map.",
                  font=("Helvetica", 9), foreground="#556677").pack(
            anchor="w", padx=8, pady=(0, 2))
        sky_grid = ttk.Frame(sky_card)
        sky_grid.pack(fill="x", padx=8, pady=4)
        self._skymap_tier_var = tk.StringVar(value=self._skymap_active_tier())
        self._skymap_rows = {}
        for _i, _tier in enumerate(("lean", "extended", "full")):
            _spec = SKYMAP_TIERS[_tier]
            _rb = ttk.Radiobutton(sky_grid, text=_spec["label"], value=_tier,
                                  variable=self._skymap_tier_var,
                                  command=lambda tr=_tier: self._skymap_select_tier(tr))
            _rb.grid(row=_i, column=0, padx=4, pady=4, sticky="w")
            ttk.Label(sky_grid, text=_spec["blurb"], font=("Helvetica", 9),
                      foreground="#556677").grid(row=_i, column=1, padx=4, pady=4, sticky="w")
            _btn = ttk.Button(sky_grid, text="Download",
                              command=lambda tr=_tier: self._skymap_download_tier(tr))
            _btn.grid(row=_i, column=2, padx=4, pady=4, sticky="w")
            _prog = ttk.Progressbar(sky_grid, length=130, mode="determinate")
            _prog.grid(row=_i, column=2, padx=4, pady=4, sticky="w")
            _prog.grid_remove()
            _status = ttk.Label(sky_grid, text="", font=("Helvetica", 9))
            _status.grid(row=_i, column=3, padx=(8, 4), pady=4, sticky="w")
            self._skymap_rows[_tier] = {"rb": _rb, "status": _status,
                                        "prog": _prog, "btn": _btn}
        self._update_skymap_catalog_ui()

        # ── UPDATES ───────────────────────────────────────────────────────
        upd_card = self._make_settings_card(outer, "UPDATES", "#5dcaa5")
        ttk.Label(upd_card,
                  text=("Checks GitHub once a day for a newer release. "
                        "Nothing is downloaded or installed automatically."),
                  font=("Helvetica", 9), foreground="#556677").pack(
            anchor="w", padx=8, pady=(0, 4))

        self._settings_check_updates = tk.BooleanVar(
            value=self.data.get("settings", {}).get("check_for_updates", True))
        ttk.Checkbutton(upd_card, text="Check for updates on launch",
                        variable=self._settings_check_updates,
                        command=self._settings_toggle_update_check).pack(
            anchor="w", padx=8, pady=(0, 4))

        upd_row = ttk.Frame(upd_card)
        upd_row.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(upd_row, text="Check now",
                   command=lambda: self._check_for_updates(manual=True)).pack(side="left")
        self._settings_update_status = ttk.Label(
            upd_row, text=f"Current version {__version__}",
            font=("Helvetica", 9), foreground="#556677")
        self._settings_update_status.pack(side="left", padx=(10, 0))

        # About line
        ttk.Label(outer, text=f"Lightbucket Astro Planner  ·  Data: {self.data_path}",
                  font=("Helvetica", 9), foreground="#334455").pack(anchor="center", pady=(12, 0))

        # Wheel-scroll the whole panel (canvas + every card widget).
        self._bind_wheel(self._settings_canvas, self._settings_canvas)
        self._bind_wheel(outer, self._settings_canvas, recursive=True)

    # ═══════════════════════════════════════════════════════════════════
    # UPDATE CHECKING
    # ═══════════════════════════════════════════════════════════════════
    #
    # Flow:  _maybe_check_for_updates (throttle)  →  _check_for_updates
    #        →  _update_check_worker (background thread, network)
    #        →  _update_check_finished (back on the UI thread via after)
    #        →  _show_update_banner  →  _show_update_dialog (on demand)
    #
    # Every network operation happens on a daemon thread and every widget
    # touch happens on the Tk main thread.  Failures are silent for the
    # automatic path (offline at a dark site is normal, not an error worth
    # a dialog) and reported inline for the manual "Check now" path.

    def _maybe_check_for_updates(self):
        """Run the automatic update check if enabled and not checked recently."""
        if not getattr(self, "check_updates_enabled", True):
            return
        last = self.data.get("settings", {}).get("last_update_check", 0)
        try:
            last = float(last)
        except (TypeError, ValueError):
            last = 0
        if (datetime.now(timezone.utc).timestamp() - last) < UPDATE_CHECK_INTERVAL_S:
            return
        self._check_for_updates(manual=False)

    def _check_for_updates(self, manual=False):
        """Start a background update check.

        ``manual=True`` comes from the Settings "Check now" button: it
        bypasses the once-a-day throttle, ignores a previously-skipped
        version, and reports its result (including "you're up to date" and
        network errors) instead of failing silently.
        """
        if self._update_checking:
            return
        self._update_checking = True
        if manual:
            self._set_update_status("Checking…", "#7eb8d4")
        threading.Thread(target=self._update_check_worker,
                         args=(manual,), daemon=True).start()

    def _update_check_worker(self, manual):
        """Fetch the latest release from GitHub (runs off the UI thread)."""
        info, error = None, None
        try:
            req = urllib.request.Request(
                UPDATE_API_URL,
                headers={"User-Agent": f"LightbucketAstroPlanner/{__version__}",
                         "Accept": "application/vnd.github+json"})
            with _urlopen(req, UPDATE_CHECK_TIMEOUT_S) as resp:   # never unverified
                payload = json.loads(resp.read().decode("utf-8"))
            info = {
                "tag":   payload.get("tag_name", "") or "",
                "name":  payload.get("name", "") or "",
                "notes": payload.get("body", "") or "",
                "url":   payload.get("html_url", "") or UPDATE_RELEASES_URL,
            }
        except Exception as exc:
            error = exc
        self.root.after(0, lambda: self._update_check_finished(info, error, manual))

    def _update_check_finished(self, info, error, manual):
        """Handle a completed update check on the UI thread."""
        self._update_checking = False

        # Stamp the attempt time even on failure so a machine that is
        # offline every launch doesn't retry the network on every start.
        self.data.setdefault("settings", {})["last_update_check"] = \
            datetime.now(timezone.utc).timestamp()
        try:
            self._persist_data()
        except Exception:
            pass

        if error is not None:
            if manual:
                self._set_update_status("Couldn't reach GitHub — check your connection.",
                                        "#e05555")
            return

        latest  = _parse_version(info.get("tag"))
        current = _parse_version(__version__)
        if latest is None or current is None:
            if manual:
                self._set_update_status("Couldn't read the latest version number.",
                                        "#e05555")
            return

        self._update_info = info

        if latest <= current:
            if manual:
                self._set_update_status(f"You're up to date (v{__version__}).", "#4caf50")
            return

        # A newer release exists.  Honor a skip only on the automatic path —
        # an explicit "Check now" should always show what's out there.
        skipped = self.data.get("settings", {}).get("skipped_version", "")
        if not manual and skipped and _parse_version(skipped) == latest:
            return

        version_txt = ".".join(str(p) for p in latest)
        if manual:
            self._set_update_status(f"Version {version_txt} is available.", "#5dcaa5")
        self._show_update_banner(version_txt)

    # ── Banner (Option A) ────────────────────────────────────────────────

    def _update_banner_colors(self):
        """Return (bg, accent, text, muted) for the banner in the current theme."""
        if getattr(self, "night_mode", False):
            return "#2a0000", "#cc0000", "#ff6633", "#993300"
        return "#1b3a2e", "#5dcaa5", "#d8f0e6", "#7ea99a"

    def _show_update_banner(self, version_txt):
        """Show the dismissible 'update available' strip beneath the header.

        Packed with ``before=self._main_frame`` so it slots between the header
        and the sidebar/notebook area regardless of when it's created — the
        main frame was packed long before this runs.
        """
        self._dismiss_update_banner()   # replace any existing banner

        bg, accent, fg, muted = self._update_banner_colors()

        bar = tk.Frame(self.root, bg=bg)
        try:
            bar.pack(fill="x", before=self._main_frame)
        except Exception:
            # Extremely defensive: if the main frame is gone, don't crash the
            # app over a notification.
            bar.destroy()
            return
        self._update_banner = bar

        # Left accent stripe, mirroring the settings-card visual language.
        tk.Frame(bar, bg=accent, width=3).pack(side="left", fill="y")

        inner = tk.Frame(bar, bg=bg)
        inner.pack(fill="x", padx=(11, 12), pady=7)

        tk.Label(inner, text="⬆", bg=bg, fg=accent,
                 font=("Helvetica", 12, "bold")).pack(side="left", padx=(0, 8))
        tk.Label(inner, text=f"Version {version_txt} is available",
                 bg=bg, fg=fg, font=("Helvetica", 11, "bold")).pack(side="left")
        tk.Label(inner, text=f"you have {__version__}",
                 bg=bg, fg=muted, font=("Helvetica", 10)).pack(side="left", padx=(9, 0))

        # Dismiss sits at the far right; the two actions pack right-to-left
        # beside it so the primary action lands closest to the edge content.
        close = tk.Label(inner, text="✕", bg=bg, fg=muted,
                         font=("Helvetica", 11), cursor="hand2", padx=6)
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self._dismiss_update_banner())
        ToolTip(close, "Dismiss until the next check")

        def _pill(text, command, primary):
            """Build a flat clickable pill.

            The outline on the secondary pill is drawn with a 1 px wrapper
            Frame rather than ``highlightthickness`` — native macOS Tk
            frequently refuses to paint highlight borders on a Label, which
            would leave 'What's new' looking like unclickable text.
            """
            border = tk.Frame(inner, bg=accent)
            border.pack(side="right", padx=(8, 0))
            fill_bg = accent if primary else bg
            fill_fg = ("#04342C" if not getattr(self, "night_mode", False)
                       else "#1a0000") if primary else fg
            lbl = tk.Label(border, text=text, cursor="hand2",
                           font=("Helvetica", 10, "bold" if primary else "normal"),
                           padx=11, pady=3, bg=fill_bg, fg=fill_fg)
            lbl.pack(padx=0 if primary else 1, pady=0 if primary else 1)
            for _w in (border, lbl):
                _w.bind("<Button-1>", lambda e: command())
            return border

        _pill("Download", self._open_release_page, True)
        _pill("What's new", self._show_update_dialog, False)

    def _dismiss_update_banner(self):
        """Remove the update banner if it's showing."""
        bar = getattr(self, "_update_banner", None)
        if bar is not None:
            try:
                bar.destroy()
            except Exception:
                pass
            self._update_banner = None

    def _retheme_update_banner(self):
        """Rebuild the banner in the current theme after a day/night toggle.

        The banner is created after ``_snapshot_original_colors`` runs, so it
        isn't in ``_orig_colors`` and the theme-restore loop can't reach it —
        same situation as the plan cards, and handled the same way:
        by rebuilding rather than recoloring in place.
        """
        if getattr(self, "_update_banner", None) is None:
            return
        info = getattr(self, "_update_info", None)
        latest = _parse_version((info or {}).get("tag"))
        if latest is None:
            self._dismiss_update_banner()
            return
        self._show_update_banner(".".join(str(p) for p in latest))

    # ── Release-notes dialog (Option B) ──────────────────────────────────

    @staticmethod
    def _plain_release_notes(md):
        """Flatten GitHub-flavored Markdown release notes to readable text.

        Not a Markdown parser — just enough to stop headings, emphasis, and
        link syntax from showing up as punctuation noise in a Tk Text widget.
        """
        if not md:
            return "No release notes were provided for this version."
        text = md.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)   # [label](url) → label
        text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)        # bold
        text = re.sub(r"`{1,3}([^`]*)`{1,3}", r"\1", text)     # code spans
        text = re.sub(r"^\s*[-*+]\s+", "• ", text, flags=re.MULTILINE)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip() or "No release notes were provided for this version."

    def _show_update_dialog(self):
        """Open the release-notes dialog for the pending update."""
        info = getattr(self, "_update_info", None)
        if not info:
            return
        latest = _parse_version(info.get("tag"))
        version_txt = ".".join(str(p) for p in latest) if latest else info.get("tag", "")

        dlg = tk.Toplevel(self.root)
        dlg.title("Update Available")
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)

        head = ttk.Frame(dlg, padding=(16, 14, 16, 6))
        head.pack(fill="x")
        ttk.Label(head, text=info.get("name") or f"Version {version_txt}",
                  font=("Helvetica", 13, "bold")).pack(side="left")
        ttk.Label(head, text=f"{__version__}  →  {version_txt}",
                  font=("Helvetica", 10), foreground="#5dcaa5").pack(side="right")

        body = ttk.Frame(dlg, padding=(16, 0, 16, 6))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="What's new", font=("Helvetica", 9, "bold"),
                  foreground="#7eb8d4").pack(anchor="w", pady=(0, 4))

        notes_wrap = ttk.Frame(body)
        notes_wrap.pack(fill="both", expand=True)
        notes_sb = ttk.Scrollbar(notes_wrap, orient="vertical")
        notes_sb.pack(side="right", fill="y")
        notes = tk.Text(notes_wrap, width=62, height=13, wrap="word",
                        relief="flat", padx=10, pady=8,
                        font=("Helvetica", 10),
                        yscrollcommand=notes_sb.set)
        notes.pack(side="left", fill="both", expand=True)
        notes_sb.config(command=notes.yview)
        notes.insert("1.0", self._plain_release_notes(info.get("notes")))
        notes.config(state="disabled")
        # Text isn't a ttk widget, so it needs explicit theme colors.
        if getattr(self, "night_mode", False):
            notes.config(bg="#200000", fg="#cc0000", insertbackground="#cc0000")
        else:
            notes.config(bg="#1b2836", fg="#c8d6e2", insertbackground="#c8d6e2")

        foot = ttk.Frame(dlg, padding=(16, 4, 16, 14))
        foot.pack(fill="x")

        skip_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(foot, text="Skip this version", variable=skip_var).pack(side="left")

        def _finish(open_page):
            self.data.setdefault("settings", {})
            if skip_var.get() and latest is not None:
                self.data["settings"]["skipped_version"] = ".".join(str(p) for p in latest)
                self._dismiss_update_banner()
            else:
                self.data["settings"].pop("skipped_version", None)
            try:
                self._persist_data()
            except Exception:
                pass
            dlg.destroy()
            if open_page:
                self._open_release_page()

        ttk.Button(foot, text="Open release page",
                   command=lambda: _finish(True)).pack(side="right", padx=(6, 0))
        ttk.Button(foot, text="Later",
                   command=lambda: _finish(False)).pack(side="right")

        self._theme_popup(dlg)
        dlg.protocol("WM_DELETE_WINDOW", lambda: _finish(False))

    def _open_release_page(self):
        """Open the GitHub release page in the user's default browser."""
        info = getattr(self, "_update_info", None) or {}
        url = info.get("url") or UPDATE_RELEASES_URL
        try:
            webbrowser.open(url)
        except Exception:
            messagebox.showinfo(
                "Download the Update",
                f"Couldn't open your browser automatically.\n\n"
                f"Visit:\n{url}")

    def _set_update_status(self, text, color="#556677"):
        """Update the Settings panel's update-status line, if it's been built."""
        lbl = getattr(self, "_settings_update_status", None)
        if lbl is not None:
            try:
                lbl.config(text=text, foreground=color)
            except Exception:
                pass

    # ═══════════════════════════════════════════════════════════════════
    # SETTINGS PANEL HANDLERS
    # ═══════════════════════════════════════════════════════════════════

    def _make_settings_card(self, parent, title, accent_color):
        """Create a settings section card with a left accent line and section title."""
        card = tk.Frame(parent, bg="#131f2e", highlightthickness=0)
        card.pack(fill="x", pady=(0, 10))

        # Left accent line using a thin frame
        accent = tk.Frame(card, bg=accent_color, width=3)
        accent.pack(side="left", fill="y")

        inner = ttk.Frame(card)
        inner.pack(side="left", fill="both", expand=True, padx=(8, 0))

        ttk.Label(inner, text=title, font=("Helvetica", 10, "bold"),
                  foreground=accent_color).pack(anchor="w", padx=8, pady=(8, 2))

        return inner

    def _settings_autodetect_location(self):
        """Auto-detect location (network lookup on a background thread so the
        window never freezes), fill the fields and save immediately."""
        if getattr(self, "_autodetect_running", False):
            return
        self._autodetect_running = True
        self._settings_loc_status.config(text="Detecting…", foreground="orange")

        self._detect_location_async(self._finish_settings_autodetect)

    def _finish_settings_autodetect(self, lat, lon):
        """UI-thread half of _settings_autodetect_location."""
        self._autodetect_running = False
        if lat is None:
            self._settings_loc_status.config(
                text="❌ Failed — enter manually and press Save", foreground="red")
            return
        self._settings_lat_var.set(f"{lat:.4f}")
        self._settings_lon_var.set(f"{lon:.4f}")
        self.data["location"] = {"lat": lat, "lon": lon}
        # Same as a manual save: keep the active named profile in sync, or
        # switching profiles later would "revert" the detected location.
        active = self.data.get("active_location", "")
        prof = self._find_location(active) if active else None
        if prof is not None:
            prof["lat"], prof["lon"] = lat, lon
        self.save_data()
        self.refresh_twilight_header()
        self.refresh_moon_header()
        self._refresh_location_dropdowns()
        self._refresh_visible_grid()
        self._settings_loc_status.config(
            text=(f"✅ Detected and saved to '{active}'" if prof is not None
                  else "✅ Detected — press ☆ Save to keep it as a named profile"),
            foreground="#4caf50")

    def _settings_save_location(self):
        """Save the observer location from manually-entered settings fields."""
        try:
            lat = float(self._settings_lat_var.get())
            lon = float(self._settings_lon_var.get())
        except ValueError:
            messagebox.showerror("Invalid", "Please enter valid latitude and longitude.")
            return
        self.data["location"] = {"lat": lat, "lon": lon}
        # If a named profile is active, keep its stored coordinates in sync.
        active = self.data.get("active_location", "")
        prof = self._find_location(active) if active else None
        if prof is not None:
            prof["lat"], prof["lon"] = lat, lon
        self.save_data()
        self.refresh_twilight_header()
        self.refresh_moon_header()
        self._refresh_location_dropdowns()
        self._refresh_visible_grid()
        self._settings_loc_status.config(
            text=("✅ Location saved" + (f" to '{active}'" if prof is not None else "")),
            foreground="#4caf50")

    def _settings_save_preferences(self):
        """Save analysis preferences to the data file."""
        global C_VALUE
        try:
            c_val = int(self._settings_c_var.get())
            if c_val <= 0:
                raise ValueError
            C_VALUE = c_val
        except ValueError:
            messagebox.showerror("Invalid", "C-constant must be a positive integer.")
            return

        self.data.setdefault("settings", {})
        self.data["settings"]["default_bortle"] = self._settings_default_bortle.get()
        self.data["settings"]["default_alloc_hrs"] = self._settings_default_alloc_hrs.get()
        self._set_min_alt(self._settings_min_alt.get())
        self.data["settings"].pop("auto_update", None)   # retired setting
        self.data["settings"]["c_value"] = C_VALUE
        if hasattr(self, "_settings_check_updates"):
            self.data["settings"]["check_for_updates"] = self._settings_check_updates.get()
            self.check_updates_enabled = self._settings_check_updates.get()

        # Apply default bortle to the active Bortle choice
        if self._settings_default_bortle.get() in BORTLE_FACTORS:
            self.bortle_choice.set(self._settings_default_bortle.get())

        self.save_data()
        # The minimum altitude may have changed — rescan so the grid uses it.
        self._update_unified_filters_btn_label()
        self._refresh_visible_grid()
        messagebox.showinfo("Saved", "Preferences saved successfully.")

    def _settings_toggle_update_check(self):
        """Persist the update-check toggle immediately.

        Saved on click rather than waiting for 'Save Preferences' — a user
        switching this off wants the network call to stop now, not after they
        remember to press another button.  Turning it off also clears any
        visible banner so the opt-out is immediately believable.
        """
        enabled = self._settings_check_updates.get()
        self.check_updates_enabled = enabled
        self.data.setdefault("settings", {})["check_for_updates"] = enabled
        try:
            self._persist_data()
        except Exception:
            pass
        if enabled:
            self._set_update_status(f"Current version {__version__}", "#556677")
        else:
            self._dismiss_update_banner()
            self._set_update_status("Automatic checks are off.", "#556677")

    def _settings_redownload_catalog(self):
        """Delete existing catalog and re-download."""
        try:
            self.catalog_path.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            self.addendum_path.unlink(missing_ok=True)
        except Exception:
            pass
        self.ensure_catalog_exists(on_done=self._update_catalog_status)
        self._update_catalog_status()

    def _update_catalog_status(self):
        """Update the catalog status label in the settings panel.

        Shows a per-catalog breakdown when the catalog is loaded — e.g.
        "✓ Catalog loaded (14,300 objects)
            8,026 NGC · 5,566 IC · 109 Messier · 109 Caldwell · 313 Sharpless"
        """
        if hasattr(self, '_settings_catalog_status'):
            count = len(self.targets) if self.targets else 0
            if count > 0:
                counts = self._count_targets_by_catalog()
                # Build breakdown line — only show catalogs with non-zero counts
                # so a fallback-only load (110 Messier objects, nothing else)
                # doesn't show a wall of zeros.
                segments = []
                for cat in ("NGC", "IC", "Messier", "Caldwell", "Sharpless"):
                    if counts.get(cat, 0):
                        segments.append(f"{counts[cat]:,} {cat}")
                # Total unique objects (deduped by id) — usually a few hundred
                # less than len(self.targets) because of regex-alias keys.
                seen_ids = {t.get("id") for t in self.targets.values() if t.get("id")}
                unique = len(seen_ids)
                header = f"✓ Catalog loaded ({unique:,} objects)"
                breakdown = "   " + "  ·  ".join(segments) if segments else ""
                full = f"{header}\n{breakdown}" if breakdown else header
                self._settings_catalog_status.config(text=full, foreground="#4caf50")
            elif self.catalog_path.exists():
                self._settings_catalog_status.config(
                    text="Catalog file present (loading…)", foreground="#f59e0b")
            else:
                self._settings_catalog_status.config(
                    text="No catalog loaded", foreground="#f59e0b")

    def _settings_clear_dss_cache(self):
        """Clear the cached DSS image."""
        self._cached_dss_img = None
        self._cached_dss_target = None
        self._cached_dss_survey_deg = None
        messagebox.showinfo("Cache Cleared", "DSS image cache has been cleared.")

    def _update_nina_profile_status(self):
        """Update the NINA profile status label in the settings panel.

        Shows the imported filter configuration (LRGB / narrowband + bandwidth)
        and, when present, the most recently imported telescope.  Scope info is
        read from ``nina_filters['scope']`` — a small breadcrumb dropped by the
        importer so we can report it here without keeping an entirely separate
        ``nina_profile`` block in the JSON.
        """
        if not hasattr(self, '_settings_nina_profile_status'):
            return
        nf = self.data.get("nina_filters", {})
        imported_date = nf.get("imported_date")
        lrgb = nf.get("lrgb")
        nb = nf.get("narrowband")
        scope = nf.get("scope")  # {"name": ..., ...} or None — written by importer
        if imported_date or lrgb or nb or scope:
            parts = []
            if scope and scope.get("name"):
                parts.append(f"Scope: {scope['name']}")
            if lrgb:
                parts.append(f"LRGB: {', '.join(lrgb)}")
            if nb:
                bw = nf.get("bandwidth_nm")
                bw_str = f" ({int(bw)}nm)" if bw else ""
                parts.append(f"NB: {', '.join(nb)}{bw_str}")
            filter_list = "  ·  ".join(parts) if parts else ""
            date_str = imported_date or "unknown date"
            self._settings_nina_profile_status.config(
                text=f"✓ Profile imported {date_str}" +
                     (f"\n   {filter_list}" if filter_list else ""),
                foreground="#4caf50")
        else:
            self._settings_nina_profile_status.config(
                text="No profile imported yet",
                foreground="#556677")

    def _refresh_settings_display(self):
        """Refresh dynamic status labels on the Settings panel.

        Touching widget content forces the Cocoa Tk backend to repaint the
        settings frame, fixing the blank-tab issue on macOS.
        """
        self._update_catalog_status()
        self._update_nina_profile_status()
        # Reload saved location into the fields
        saved_lat, saved_lon = self._get_saved_location()
        if saved_lat is not None:
            self._settings_lat_var.set(f"{saved_lat:.4f}")
            self._settings_lon_var.set(f"{saved_lon:.4f}")

    def _get_default_alloc_hrs(self):
        """Return the default allocated hours from settings, or 4.0 as final fallback."""
        try:
            val = float(self.data.get("settings", {}).get("default_alloc_hrs", "0"))
            return val if val > 0 else 4.0
        except (ValueError, TypeError):
            return 4.0


    def _get_sessions_dir(self):
        """Return (and create) the sessions subfolder inside the data folder."""
        d = self.data_path.parent / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ═══════════════════════════════════════════════════════════════════
    # TONIGHT'S PLAN — card rendering, selection, totals
    # ═══════════════════════════════════════════════════════════════════

    def _night_rig_accent(self, color):
        """A rig accent color for night mode: same hue (so plan cards still
        match their timeline bars) at reduced brightness."""
        return self._dim_hex(color, 0.6)

    def _get_rig_accent_color(self, scope, camera):
        """Return a stable accent color for a scope+camera pairing.

        Colors are handed out from RIG_ACCENT_COLORS in first-seen order and
        cached on self._rig_color_map for the rest of the session, so a
        rig's card color never shifts just because the plan list was
        reordered, refreshed, or had entries added/removed.
        """
        if not hasattr(self, "_rig_color_map"):
            self._rig_color_map = {}
        key = (scope or "", camera or "")
        color = self._rig_color_map.get(key)
        if color is None:
            color = RIG_ACCENT_COLORS[len(self._rig_color_map) % len(RIG_ACCENT_COLORS)]
            self._rig_color_map[key] = color
        return color

    def _refresh_plan_tree(self):
        """Refresh everything that shows Tonight's Plan: the Inspector (for
        the selected block), the dock totals and the Night Strip. Called
        after every change to _plan_entries. Keeps the selection on a valid
        row (first row if the old one is gone)."""
        if not hasattr(self, "_insp_body"):
            return
        sel = self._plan_card_selected
        if not self._plan_entries:
            self._plan_card_selected = None
        elif sel is None and getattr(self, "_insp_rig_changed", False):
            pass                 # cleared by a rig change — see _insp_on_rig_change
        elif sel is None or not (0 <= sel < len(self._plan_entries)):
            self._plan_card_selected = 0
        self._render_inspector()
        self._update_plan_totals()
        self._draw_queue_gantt()
        # Fresh widgets are built in day colors — re-theme them at night.
        if self.night_mode:
            self._apply_night_mode()

    def _selected_plan_group(self):
        """(key, [row indices]) of the block holding the selected plan row,
        or (None, []) — a block is one target on one rig, all its filters."""
        i = self._plan_card_selected
        if i is None or not (0 <= i < len(self._plan_entries)):
            return None, []
        e = self._plan_entries[i]
        key = (e["target_id"], e.get("scope", ""), e.get("camera", ""))
        rows = [j for j, r in enumerate(self._plan_entries)
                if (r["target_id"], r.get("scope", ""), r.get("camera", "")) == key]
        return key, rows

    _INSP_SKY_W, _INSP_SKY_H = 352, 150

    def _catalog_target(self, target_id):
        """Catalog record for a plan target id (or None)."""
        key = (target_id or "").replace(" ", "").upper()
        return self.targets.get(key) or self.common_names_map.get(key)

    def _insp_block_on_chips(self):
        """True when the selected block is on the rig the chips show now
        (scope, camera and reducer), or nothing is selected."""
        key, rows = self._selected_plan_group()
        if not rows:
            return True
        e = self._plan_entries[rows[0]]
        return (e.get("scope") == self.scope_choice.get()
                and e.get("camera") == self.camera_choice.get()
                and self._same_reducer(e.get("reduction"), self.reduction_factor.get()))

    def _insp_on_rig_change(self):
        """Rig chips changed: clear the Inspector when its block isn't on the
        new rig (⌖ Frame switches to the block's own rig, so it never
        clears). Unsaved edits wait for Update plan / Esc."""
        if not hasattr(self, "_insp_body"):
            return
        key, rows = self._selected_plan_group()
        if not rows:
            if getattr(self, "_insp_rig_changed", False):
                self._refresh_plan_tree()        # same empty state, new rig's picks
            return
        if self._insp_block_on_chips():
            self._insp_pending_clear = False
            return
        if getattr(self, "_insp_draft", None):
            self._insp_pending_clear = True       # cleared once applied or discarded
            return
        self._plan_card_selected = None
        self._insp_rig_changed = True
        self._refresh_plan_tree()

    def _insp_chip_rig_label(self):
        """The active rig's name, or scope · camera · reducer when unsaved."""
        name = self.rig_choice.get() if hasattr(self, "rig_choice") else ""
        if name and name != "Custom…":
            return name
        return " · ".join(x for x in (self.scope_choice.get(), self.camera_choice.get(),
                                      self.reduction_factor.get()) if x)

    def _insp_render_rig_picks(self, body, BG):
        """Option B empty state after a rig change: what's already planned on
        the new rig, one click each to inspect."""
        nm = self.night_mode
        scope, cam = self.scope_choice.get(), self.camera_choice.get()
        red = self.reduction_factor.get()
        t_bg, t_fg, t_edge = (("#1a0000", "#cc0000", "#661111") if nm
                              else ("#2e2208", "#fbbf24", "#7a5a12"))
        tag = tk.Label(body, text=f"⚙ Rig changed · {self._insp_chip_rig_label()}",
                       bg=t_bg, fg=t_fg, font=("Helvetica", 10), wraplength=300,
                       justify="center", padx=12, pady=4, highlightthickness=1,
                       highlightbackground=t_edge, highlightcolor=t_edge)
        tag.pack(pady=(26, 18))
        tk.Label(body, text="ON THIS RIG TONIGHT", bg=BG, fg="#7f97ad",
                 font=("Helvetica", 8, "bold")).pack(anchor="w")
        on_rig, elsewhere = [], []
        seen = set()
        for i, e in enumerate(self._plan_entries):
            k = (e["target_id"], e.get("scope", ""), e.get("camera", ""))
            if k in seen or e.get("scope") != scope or e.get("camera") != cam:
                continue
            seen.add(k)
            rows = [j for j, r in enumerate(self._plan_entries)
                    if (r["target_id"], r.get("scope", ""), r.get("camera", "")) == k]
            if self._same_reducer(e.get("reduction"), red):
                on_rig.append((i, rows))
            else:
                elsewhere.append(e)
        accent = self._get_rig_accent_color(scope, cam)
        for i, rows in on_rig:
            e = self._plan_entries[i]
            alloc = sum(self._plan_entries[j].get("allocated_hrs") or 0.0 for j in rows)
            st_h = self._parse_h(e.get("start_time") or e.get("win_start"))
            when = (f"{_fmt_hm(st_h)}–{_fmt_hm(st_h + alloc)}" if st_h is not None
                    else "not up tonight")
            n = len(rows)
            card = tk.Frame(body, bg="#132235", highlightthickness=1,
                            highlightbackground="#23384f", cursor="hand2")
            card.pack(fill="x", pady=(6, 0))
            tk.Frame(card, bg=accent, width=3).pack(side="left", fill="y")
            name = tk.Label(card, text=e["target_id"], bg="#132235", fg="#e6edf5",
                            font=("Helvetica", 11), padx=8, pady=6)
            name.pack(side="left")
            info = tk.Label(card, text=f"{when} · {n} filter{'s' if n != 1 else ''}",
                            bg="#132235", fg="#8ea3b8", font=("Helvetica", 9), padx=8)
            info.pack(side="right")
            for w in (card, name, info):
                w.bind("<Button-1>", lambda ev, j=i: self._insp_pick_block(j))
                w.bind("<Enter>", lambda ev, c=card: c.config(highlightbackground="#38bdf8"))
                w.bind("<Leave>", lambda ev, c=card: c.config(highlightbackground="#23384f"))
        if not on_rig:
            tk.Label(body, text="Nothing planned on this rig yet.", bg=BG, fg="#556677",
                     font=("Helvetica", 10)).pack(anchor="w", pady=(6, 0))
        if elsewhere:
            names = [e["target_id"] for e in elsewhere[:3]]
            more = "…" if len(elsewhere) > 3 else ""
            reds = {self._red_str(e.get("reduction")) for e in elsewhere}
            at = f" at {reds.pop()}" if len(reds) == 1 else " at another reducer"
            verb, them = ("is", "it") if len(elsewhere) == 1 else ("are", "them")
            tk.Label(body, text=f"{', '.join(names)}{more} {verb} planned{at} — ＋ moves {them} here.",
                     bg=BG, fg="#556677", font=("Helvetica", 9), wraplength=330,
                     justify="left").pack(anchor="w", pady=(10, 0))

    def _insp_pick_block(self, row):
        """Select a block from the rig-changed picks."""
        self._insp_rig_changed = False
        self._plan_card_selected = row
        self._refresh_plan_tree()

    def _render_inspector(self):
        """Rebuild the Inspector for the selected block (Option A): header,
        sky strip, readout, editable acquisition table (total integration on
        its heading line) and Frame · Remove · Update plan. A draft of unsaved edits survives a
        rebuild while the same block stays selected."""
        body = self._insp_body
        for w in body.winfo_children():
            w.destroy()
        self._insp_sky = None
        self._insp_rows = []
        BG, MUTED = "#0e1a28", self._CARD_MUTED
        if getattr(self, "_insp_pending_clear", False) and not getattr(self, "_insp_draft", None):
            # A rig change arrived while edits were unsaved; they're now
            # applied or discarded, so clear as the change asked.
            self._insp_pending_clear = False
            if not self._insp_block_on_chips():
                self._plan_card_selected = None
                self._insp_rig_changed = True
        if not self._plan_entries:
            self._insp_draft = None
            tk.Label(body, text="No targets in tonight's plan yet.\n\n"
                                "Add targets from the grid with their ＋\n"
                                "button, or frame one first.",
                     bg=BG, fg="#556677", font=("Helvetica", 11), justify="center").pack(pady=(40, 0))
            return
        key, rows = self._selected_plan_group()
        if not rows:
            self._insp_draft = None
            if getattr(self, "_insp_rig_changed", False):
                self._insp_render_rig_picks(body, BG)
                return
            tk.Label(body, text="Click a block on the Night Strip\nto see it here.",
                     bg=BG, fg="#556677", font=("Helvetica", 11), justify="center").pack(pady=(40, 0))
            return
        self._insp_rig_changed = False
        draft = getattr(self, "_insp_draft", None)
        if not draft or draft.get("key") != key or len(draft.get("sub", [])) != len(rows):
            draft = self._insp_draft = None
        self._insp_key = key
        first = self._plan_entries[rows[0]]
        accent = self._get_rig_accent_color(first.get("scope", ""), first.get("camera", ""))

        # Name + rig
        name_row = tk.Frame(body, bg=BG)
        name_row.pack(fill="x")
        tk.Label(name_row, text=first["target_id"], bg=BG, fg="#ffffff",
                 font=("Helvetica", 14, "bold")).pack(side="left")
        if first.get("common"):
            tk.Label(name_row, text=first["common"], bg=BG, fg="#7eb8d4",
                     font=("Helvetica", 9)).pack(side="left", padx=(8, 0))
        rig_row = tk.Frame(body, bg=BG)
        rig_row.pack(fill="x", pady=(1, 5))
        acc = tk.Frame(rig_row, width=3, height=13,
                       bg=self._night_rig_accent(accent) if self.night_mode else accent)
        acc._lb_rig_accent = accent
        acc.pack(side="left", padx=(0, 6))
        rig_txt = "  ·  ".join(p for p in (first.get("scope", ""), first.get("camera", "")) if p)
        tk.Label(rig_row, text=rig_txt, bg=BG, fg=MUTED, font=("Helvetica", 8)).pack(side="left")

        # Sky strip — starts at full height; _insp_fit shrinks it to the
        # room the panel actually has once everything else is laid out.
        sky = tk.Canvas(body, width=self._INSP_SKY_W, height=self._INSP_SKY_H, bg="black",
                        highlightthickness=0)
        sky.pack(anchor="w")
        self._insp_sky = sky
        self._insp_draw_sky()

        self._insp_readout_lbl = tk.Label(body, text=self._insp_readout(first), bg=BG, fg="#9fb3c8",
                                          font=("Helvetica", 9), anchor="w")
        self._insp_readout_lbl.pack(fill="x", pady=(3, 0))
        tk.Label(body, text=self._insp_facts(first, rows), bg=BG, fg=MUTED,
                 font=("Helvetica", 8), anchor="w").pack(fill="x")
        moon = self._insp_moon_line(first)
        if moon:
            mrow = tk.Frame(body, bg=BG)
            mrow.pack(fill="x")
            free_txt, rest = moon
            if free_txt:
                tk.Label(mrow, text=free_txt, bg=BG, fg="#86efac",
                         font=("Helvetica", 8)).pack(side="left")
            if rest:
                tk.Label(mrow, text=rest, bg=BG, fg=MUTED, font=("Helvetica", 8)).pack(side="left")

        # Acquisition table
        cap = tk.Frame(body, bg=BG)
        cap.pack(fill="x", pady=(6, 1))
        cam = self.data["cameras"].get(first.get("camera"), {})
        set_name = "Color" if cam.get("is_color", True) else (first.get("filter_mode") or "")
        tk.Label(cap, text=f"ACQUISITION · {set_name.upper()}" if set_name else "ACQUISITION",
                 bg=BG, fg="#7eb8d4", font=("Helvetica", 8, "bold")).pack(side="left")
        self._insp_dirty_lbl = tk.Label(cap, text="", bg=BG, fg="#fbbf24", font=("Helvetica", 8))
        self._insp_dirty_lbl.pack(side="left", padx=(6, 0))
        self._insp_total_lbl = tk.Label(cap, text="", bg=BG, fg="#38bdf8", font=("Helvetica", 8, "bold"))
        self._insp_total_lbl.pack(side="right")

        # Column headings stay put above the scroll area; the rows scroll
        # (a whole row per step) when the list is longer than the room
        # left after the sky strip — see _insp_fit.
        COLS = self._INSP_COLS
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        for c, h in enumerate(("Filter", "Sub (s)", "Subs", "Hours", "Integ")):
            head.grid_columnconfigure(c, minsize=COLS[c])
            tk.Label(head, text=h, bg=BG, fg=MUTED, font=("Helvetica", 8)).grid(row=0, column=c, sticky="w")
        tbl_wrap = tk.Frame(body, bg=BG)
        tbl_cv = tk.Canvas(tbl_wrap, bg=BG, highlightthickness=0, height=10,
                           yscrollincrement=self._INSP_ROW_H)
        tbl_sb = ttk.Scrollbar(tbl_wrap, orient="vertical", command=tbl_cv.yview)
        tbl_cv.configure(yscrollcommand=tbl_sb.set)
        table = tk.Frame(tbl_cv, bg=BG)
        tbl_win = tbl_cv.create_window((0, 0), window=table, anchor="nw")
        table.bind("<Configure>", lambda e, c=tbl_cv: c.configure(scrollregion=c.bbox("all")))
        # the rows span the whole scroll area, so its own background never shows
        tbl_cv.bind("<Configure>", lambda e, c=tbl_cv, w=tbl_win: c.itemconfig(w, width=e.width))
        tbl_cv.pack(side="left", fill="both", expand=True)
        self._insp_tbl = (tbl_wrap, tbl_cv, tbl_sb, table)
        for c, w in enumerate(COLS):
            table.grid_columnconfigure(c, minsize=w)
        for r, j in enumerate(rows, start=1):
            table.grid_rowconfigure(r - 1, minsize=self._INSP_ROW_H)
            e = self._plan_entries[j]
            filt = e.get("filter") or ("Color" if cam.get("is_color", True) else "—")
            fb, ff = filter_colors(filt) if filt not in ("—", "Color") else (None, None)
            tk.Label(table, text=filt, bg=fb or BG, fg=ff or "#ffffff",
                     font=("Helvetica", 9), padx=4).grid(row=r - 1, column=0, sticky="w")
            sub_v = tk.StringVar(value=draft["sub"][r - 1] if draft else f"{e['exp_s']:g}")
            hrs_v = tk.StringVar(value=draft["hrs"][r - 1] if draft else f"{e['allocated_hrs']:.2f}")
            ents = []
            for col, var in ((1, sub_v), (3, hrs_v)):
                en = tk.Entry(table, textvariable=var, width=6, font=("Helvetica", 9),
                              bg="#0a131f", fg="#ffffff", insertbackground="#ffffff",
                              relief="flat", highlightthickness=1, highlightbackground="#2e4a63",
                              highlightcolor="#38bdf8", justify="right")
                en.grid(row=r - 1, column=col, sticky="w")
                en.bind("<Return>", lambda ev: self._insp_apply())
                en.bind("<Escape>", lambda ev: self._insp_discard())
                en.bind("<FocusIn>", lambda ev, w=en: self._insp_scroll_to(w))
                ents.append(en)
            subs_l = tk.Label(table, text="", bg=BG, fg="#ffffff", font=("Helvetica", 10), width=4, anchor="w")
            subs_l.grid(row=r - 1, column=2, sticky="w")
            integ_l = tk.Label(table, text="", bg=BG, fg="#38bdf8", font=("Helvetica", 10), width=6, anchor="w")
            integ_l.grid(row=r - 1, column=4, sticky="w")
            self._insp_rows.append(dict(row=j, sub=sub_v, hrs=hrs_v, sub_en=ents[0], hrs_en=ents[1],
                                        subs=subs_l, integ=integ_l))
            sub_v.trace_add("write", lambda *a, k=r - 1: self._insp_edited(k, "sub"))
            hrs_v.trace_add("write", lambda *a, k=r - 1: self._insp_edited(k, "hrs"))

        # Actions — Frame · Remove on the left (swapped for the "match the
        # other filters?" offer while it's showing, so it costs no height),
        # Update plan on the right.
        acts = tk.Frame(body, bg=BG)
        # packed ahead of everything else so the buttons keep their space
        # even if a long filter list makes the panel tight
        acts.pack(fill="x", side="bottom", pady=(8, 0), before=name_row)
        tbl_wrap.pack(fill="both", expand=True)
        self._bind_wheel(table, tbl_cv, recursive=True)
        self._bind_wheel(tbl_cv, tbl_cv)
        self._insp_update_btn = tk.Label(acts, text="Update plan", font=("Helvetica", 10, "bold"),
                                         padx=12, pady=5, highlightthickness=1)
        self._insp_update_btn.pack(side="right")
        acts_main = tk.Frame(acts, bg=BG)
        acts_main.pack(side="left", fill="x", expand=True)
        self._insp_acts_main = acts_main
        for text, cmd, kind, tip in (
                ("⌖ Frame", self._inspector_frame, "normal",
                 "Open the Frame dialog for this target on this block's rig\n"
                 "(it becomes the active rig) to change its framing."),
                ("🗑 Remove", self._inspector_remove, "danger",
                 "Remove this target (all its filters on this rig)\n"
                 "from tonight's plan. Undo puts it back.")):
            self._dock_button(acts_main, text, cmd, kind, tip).pack_configure(side="left", padx=(0, 6))
        self._insp_offer = None
        offer = tk.Frame(acts, bg=BG)
        self._insp_offer_frame = offer
        self._insp_offer_lbl = tk.Label(offer, text="", bg=BG, fg="#fbbf24", font=("Helvetica", 9),
                                        wraplength=150, justify="left")   # wraps, so ✕ stays visible
        self._insp_offer_lbl.pack(side="left")
        self._insp_offer_tip = ToolTip(self._insp_offer_lbl, "")
        m = tk.Label(offer, text="Match", bg="#38bdf8", fg="#04202e", font=("Helvetica", 9, "bold"),
                     padx=9, pady=3, cursor="hand2")
        m.pack(side="left", padx=(6, 2))
        m.bind("<Button-1>", lambda ev: self._insp_match())
        x = tk.Label(offer, text="✕", bg=BG, fg=MUTED, font=("Helvetica", 9), cursor="hand2", padx=4)
        x.pack(side="left")
        x.bind("<Button-1>", lambda ev: self._insp_dismiss_offer())
        ToolTip(x, "Keep the other filters as they are")
        self._insp_update_btn.bind("<Button-1>", lambda ev: self._insp_apply())
        ToolTip(self._insp_update_btn, "Apply the edited sub-exposures and hours\n"
                                       "(Enter). Esc discards them. Undo reverses it.")
        if draft:
            self._insp_offer = draft.get("offer")    # a pending "match?" survives a rebuild
        self._insp_recalc()
        self.root.after_idle(self._insp_fit)

    _INSP_SKY_MIN = 90
    _INSP_ROW_H = 26                       # one filter row (scroll step)
    _INSP_COLS = (54, 64, 42, 64, 60)      # column widths, headings and rows alike

    def _insp_fit(self, event=None):
        """Share the panel's height between the sky strip and the filter
        table: the table gets its full height when there's room, the sky
        strip keeps at least _INSP_SKY_MIN px, and a filter list longer
        than what's left scrolls (scrollbar appears). The buttons are packed
        at the bottom and always stay visible."""
        cv = getattr(self, "_insp_sky", None)
        body = getattr(self, "_insp_body", None)
        tbl = getattr(self, "_insp_tbl", None)
        if cv is None or body is None or tbl is None or not self._widget_alive(cv):
            return
        wrap, tcv, sb, table = tbl
        body.update_idletasks()
        avail = body.winfo_height()
        if avail <= 1:
            return
        sky_now = int(float(cv.cget("height")))
        view_now = int(float(tcv.cget("height")))
        fixed = body.winfo_reqheight() - sky_now - view_now    # everything else
        room = avail - fixed                                   # sky + table view
        need = table.winfo_reqheight()
        R = self._INSP_ROW_H
        if room >= self._INSP_SKY_H + need:
            sky, view = self._INSP_SKY_H, need
        else:
            sky = max(self._INSP_SKY_MIN, room - need)
            view = max(R, (room - sky) // R * R)    # whole rows only
            sky = max(self._INSP_SKY_MIN, room - view)
        if (sky, view) != (sky_now, view_now):
            cv.config(height=sky)
            tcv.config(height=view)
            if sky != sky_now:
                self._insp_draw_sky()
        if need > view:
            if not sb.winfo_ismapped():
                sb.pack(side="right", fill="y", before=tcv)
        elif sb.winfo_ismapped():
            sb.pack_forget()
            tcv.yview_moveto(0)

    def _insp_scroll_to(self, widget):
        """Scroll the filter table so a focused cell (e.g. via Tab) is visible."""
        tbl = getattr(self, "_insp_tbl", None)
        if tbl is None:
            return
        wrap, tcv, sb, table = tbl
        R = self._INSP_ROW_H
        rows_visible = max(1, tcv.winfo_height() // R)
        if table.winfo_reqheight() <= tcv.winfo_height():
            return
        row = int(widget.grid_info().get("row", 0))
        first = int(round(tcv.canvasy(0) / R))
        if row < first:
            tcv.yview_scroll(row - first, "units")
        elif row >= first + rows_visible:
            tcv.yview_scroll(row - first - rows_visible + 1, "units")

    # ── Inspector: sky strip ──────────────────────────────────────────
    def _insp_framing(self, e):
        """(fov, pa, center_ra, center_dec) of a plan row's framing."""
        fov = self._rig_fov(e.get("scope"), e.get("camera"), e.get("reduction"))
        pa = float(e.get("rotation_angle") or 0.0) % 360.0
        ra = e.get("framed_ra_deg")
        dec = e.get("framed_dec_deg")
        if ra is None or dec is None:
            ra, dec = e.get("ra_deg", 0.0), e.get("dec_deg", 0.0)
        return fov, pa, float(ra), float(dec)

    def _insp_draw_sky(self):
        """Draw the sky strip for the selected block: DSS cutout when cached
        (else start the download and show the drawn view), the target
        outline at its catalog angle and the sensor frame at the block's
        saved angle. Safe to call again any time (night toggle, download
        landing)."""
        cv = getattr(self, "_insp_sky", None)
        if cv is None or not self._widget_alive(cv):
            return
        key, rows = self._selected_plan_group()
        if not rows:
            return
        e = self._plan_entries[rows[0]]
        nm = self.night_mode
        W, H = self._INSP_SKY_W, int(float(cv.cget("height")))
        cv.delete("all")
        cv.configure(bg="#0b0000" if nm else "black")
        fov, pa, ra_f, dec_f = self._insp_framing(e)
        if not fov:
            cv.create_text(W / 2, H / 2, text="This block's rig isn't in your equipment",
                           fill="#661111" if nm else "#8ea3b8", font=("Helvetica", 9))
            return
        fw, fh = fov
        a = math.radians(pa)
        bw = abs(fw * math.cos(a)) + abs(fh * math.sin(a))
        bh = abs(fw * math.sin(a)) + abs(fh * math.cos(a))
        ppd = min(W * 0.86 / max(bw, 1e-6), H * 0.86 / max(bh, 1e-6))
        size_deg = round(W / ppd * 1.02, 3)
        ckey = (round(ra_f % 360.0, 4), round(dec_f, 4), size_deg)
        cache = self.__dict__.setdefault("_insp_img_cache", {})
        failed = self.__dict__.setdefault("_insp_img_failed", set())
        inflight = self.__dict__.setdefault("_insp_img_inflight", set())
        img = cache.get(ckey)
        status = ""
        if img is not None:
            ppx = img.size[0] / size_deg
            cw, ch = W / ppd * ppx, H / ppd * ppx
            cx0, cy0 = img.size[0] / 2.0, img.size[1] / 2.0
            crop = img.crop((cx0 - cw / 2, cy0 - ch / 2, cx0 + cw / 2, cy0 + ch / 2)).resize(
                (W, H), Image.Resampling.LANCZOS)
            if nm:
                crop = self._night_sky_image(crop)
            self._insp_photo = ImageTk.PhotoImage(crop)
            cv.create_image(0, 0, image=self._insp_photo, anchor="nw")
        elif ckey in failed:
            status = "sky image unavailable — drawn view"
        else:
            status = "loading sky image…"
            if ckey not in inflight:
                self._insp_fetch(ckey, ra_f % 360.0, dec_f, size_deg)
        cx, cy = W / 2.0, H / 2.0
        # target outline, offset from the frame center if the frame was moved
        t = self._catalog_target(e["target_id"])
        if t and t.get("size_maj"):
            d_e = ((t["ra_deg"] - ra_f + 540.0) % 360.0 - 180.0) * math.cos(math.radians(dec_f))
            d_n = t["dec_deg"] - dec_f
            tx, ty = cx - d_e * ppd, cy - d_n * ppd
            maj = t["size_maj"] / 60.0 * ppd
            mn = (t.get("size_min") or t["size_maj"]) / 60.0 * ppd
            cv.create_polygon(ellipse_points(tx, ty, maj, mn, t.get("pos_ang")),
                              outline="#992211" if nm else "#67e8f9", fill="", width=1, smooth=True)
        # sensor frame at the block's PA, in the rig's color
        acc = self._get_rig_accent_color(e.get("scope", ""), e.get("camera", ""))
        col = self._night_rig_accent(acc) if nm else acc
        s_a = math.radians(-pa)
        ca, sa = math.cos(s_a), math.sin(s_a)
        rw, rh = fw * ppd / 2.0, fh * ppd / 2.0
        pts = []
        for dx, dy in ((-rw, -rh), (rw, -rh), (rw, rh), (-rw, rh)):
            pts += [cx + dx * ca - dy * sa, cy + dx * sa + dy * ca]
        cv.create_polygon(pts, outline=col, fill="", width=2, dash=(6, 3))
        cv.create_text(6, 4, anchor="nw", text="N↑ E←", fill="#661111" if nm else "#8ea3b8",
                       font=("Helvetica", 8))
        if status:
            st = cv.create_text(W - 6, H - 4, anchor="se", text=status,
                                fill="#661111" if nm else "#8ea3b8", font=("Helvetica", 8))
            x0, y0, x1, y1 = cv.bbox(st)
            cv.tag_lower(cv.create_rectangle(x0 - 4, y0 - 1, x1 + 3, y1 + 1, outline="",
                                             fill="#0b0000" if nm else "black"), st)

    def _insp_fetch(self, ckey, ra, dec, size_deg):
        """Download the sky strip's DSS cutout in the background."""
        self._insp_img_inflight.add(ckey)

        def ok(img, deg, ckey=ckey):
            self._insp_img_inflight.discard(ckey)
            cache = self._insp_img_cache
            cache[ckey] = img
            while len(cache) > 16:
                cache.pop(next(iter(cache)))
            self._insp_draw_sky()

        def fail(ckey=ckey):
            self._insp_img_inflight.discard(ckey)
            self._insp_img_failed.add(ckey)
            self._insp_draw_sky()

        threading.Thread(target=self._fetch_dss_lane,
                         args=({"id": "inspector", "ra_deg": ra, "dec_deg": dec},
                               [(size_deg, 30)], ok, fail), daemon=True).start()

    def _insp_readout(self, e):
        """PA · span · image scale · field for a plan row."""
        fov, pa, _, _ = self._insp_framing(e)
        parts = [f"PA {pa:.1f}°"]
        t = self._catalog_target(e["target_id"])
        if fov and t:
            parts.append(f"span {self._target_framing(t, *fov)['span_pct']:.0f}%")
        scope = self.data.get("scopes", {}).get(e.get("scope"), {})
        cam = self.data.get("cameras", {}).get(e.get("camera"), {})
        try:
            eff_fl = float(scope.get("native_fl")) * self._red_float(e.get("reduction"))
            parts.append(f"{float(cam.get('pixel_size')) / eff_fl * 206.265:.2f}″/px")
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        if fov:
            parts.append(f"{fov[0]:.1f}°×{fov[1]:.1f}°")
        return " · ".join(parts)

    def _insp_moon_line(self, first):
        """(green moon-free part, the rest) for the Inspector's Moon line,
        or None when the target isn't up in the dark tonight."""
        lat, lon = self._get_saved_location()
        if lat is None or lon is None:
            return None
        try:
            inp = _tonight_inputs(first.get("ra_deg", 0.0), first.get("dec_deg", 0.0), lat, lon,
                                  self._min_alt(), _dark_jd_range(lat, lon))
        except Exception:      # noqa: BLE001 — a missing fact, not an error
            return None
        if not inp or inp["dark_h"] <= 0:
            return None
        free, dark = inp["moonfree_h"], inp["dark_h"]
        where = f"Moon {inp['sep']:.0f}° away, {inp['illum'] * 100:.0f}% lit"
        if dark - free < 0.05:
            return "🌑 moon-free all night", ""
        if free < 0.05:
            return "", f"Moon up all night · {inp['sep']:.0f}° away, {inp['illum'] * 100:.0f}% lit"
        return f"🌑 moon-free {free:.1f} h", f" of {dark:.1f} h · {where}"

    def _insp_facts(self, first, rows):
        """Booked · window · peak line for the selected block."""
        alloc = sum(self._plan_entries[j].get("allocated_hrs") or 0.0 for j in rows)
        st_h = self._parse_h(first.get("start_time") or first.get("win_start"))
        bits = []
        if first.get("win_start") and st_h is not None:
            bits.append(f"Booked {_fmt_hm(st_h)}–{_fmt_hm(st_h + alloc)}")
            bits.append(f"window {first['win_start']}–{first['win_end']}")
        else:
            bits.append("Not up in the dark tonight")
        lat, lon = self._get_saved_location()
        if lon is not None:
            try:
                tr = _calc_transit_time(first.get("ra_deg", 0.0), lon)
                bits.append(f"peak {tr} at {max(0.0, 90.0 - abs(lat - (first.get('dec_deg') or 0.0))):.0f}°")
            except Exception:      # noqa: BLE001 — a missing fact, not an error
                pass
        return "  ·  ".join(bits)

    # ── Inspector: editable table ─────────────────────────────────────
    @staticmethod
    def _insp_subs(sub_s, hrs):
        """(subs, integration hours) for a sub-exposure and allocated hours."""
        n = int(round(hrs * 3600.0 / sub_s, 6))
        return n, round(n * sub_s / 3600.0, 2)

    def _insp_values(self):
        """[(sub, hrs) or None per row] from the Inspector's entries."""
        out = []
        for r in getattr(self, "_insp_rows", []):
            try:
                sub = float(r["sub"].get())
                hrs = float(r["hrs"].get())
                out.append((sub, hrs) if sub > 0 and 0 <= hrs <= 24 else None)
            except ValueError:
                out.append(None)
        return out

    def _insp_recalc(self):
        """Live update of Subs / Integ, the total integration, the unsaved
        mark and the Update button after any edit."""
        rows = getattr(self, "_insp_rows", [])
        if not rows or not self._widget_alive(rows[0]["subs"]):
            return
        nm = self.night_mode
        vals = self._insp_values()
        dirty = False
        for r, v in zip(rows, vals):
            e = self._plan_entries[r["row"]]
            bad = "#ff4444" if nm else "#f87171"
            ok_edge = "#4a1010" if nm else "#2e4a63"
            if v is None:
                r["subs"].config(text="—")
                r["integ"].config(text="—")
                for en in (r["sub_en"], r["hrs_en"]):
                    en.config(highlightbackground=bad)
                dirty = True
                continue
            sub, hrs = v
            n, integ = self._insp_subs(sub, hrs)
            r["subs"].config(text=str(n))
            r["integ"].config(text=f"{integ:.2f}h")
            for en in (r["sub_en"], r["hrs_en"]):
                en.config(highlightbackground=ok_edge)
            if abs(sub - float(e.get("exp_s") or 0)) > 1e-6 or \
                    abs(hrs - float(e.get("allocated_hrs") or 0)) > 0.005:
                dirty = True
        valid = all(v is not None for v in vals)
        integ_total = sum(self._insp_subs(*v)[1] for v in vals if v is not None)
        self._insp_total_lbl.config(text=f"{integ_total:.2f} h integration" if valid else "—")
        self._insp_dirty_lbl.config(
            text=("● check values" if not valid else "● unsaved" if dirty else ""))
        if dirty:
            self._insp_draft = {"key": self._insp_key,
                                "sub": [r["sub"].get() for r in rows],
                                "hrs": [r["hrs"].get() for r in rows],
                                "offer": getattr(self, "_insp_offer", None)}
        else:
            self._insp_draft = None
        self._insp_update_offer(vals)
        enabled = dirty and valid
        btn = self._insp_update_btn
        btn._lb_enabled = enabled
        if nm:
            btn.config(bg="#3a0000" if enabled else "#1a0000", fg="#ff5555" if enabled else "#552222",
                       highlightbackground="#771212" if enabled else "#2a0808",
                       cursor="hand2" if enabled else "")
        else:
            btn.config(bg="#38bdf8" if enabled else "#132235", fg="#04202e" if enabled else "#4b6a85",
                       highlightbackground="#38bdf8" if enabled else "#23384f",
                       cursor="hand2" if enabled else "")

    def _insp_edited(self, k, field):
        """A Sub or Hours cell changed — remember which, for the "match the
        other filters?" offer (not for changes the Inspector makes itself)."""
        if not getattr(self, "_insp_suppress", False):
            self._insp_offer = (k, field)
        self._insp_recalc()

    def _insp_match_group(self, e):
        """Which filters a plan row matches against: its filter set plus,
        when that set lists the member's type, LRGB vs narrowband — so a
        mixed set never offers to copy Ha's subs onto Lum."""
        fm = e.get("filter_mode") or ""
        fs = self.data.get("filter_sets", {}).get(fm) or {}
        name = e.get("filter") or ""
        kind = next((m.get("type") for m in fs.get("members", [])
                     if m.get("name") == name), None)
        return fm, kind

    def _insp_update_offer(self, vals):
        """Show "1.50 h on the other 2 filters? Match ✕" in place of the
        Frame · Remove buttons when the cell just edited differs from other filters
        in the same filter set (the old edit dialog's "match across
        filters" question). Matching hours keeps each filter's own
        sub-exposure, and vice versa; another set on the same rig (LRGB
        beside SHO), or the other type in a mixed set, is never touched."""
        frame = getattr(self, "_insp_offer_frame", None)
        main = getattr(self, "_insp_acts_main", None)
        if frame is None or main is None or not self._widget_alive(frame):
            return
        state = None
        off = getattr(self, "_insp_offer", None)
        rows = self._insp_rows
        if off and off[0] < len(vals) and vals[off[0]] is not None:
            k, field = off
            f = 0 if field == "sub" else 1
            tol = 1e-6 if field == "sub" else 0.005
            v = vals[k][f]
            groups = [self._insp_match_group(self._plan_entries[r["row"]]) for r in rows]
            grp = groups[k]
            fm, kind = grp
            sib = [i for i, g in enumerate(groups) if i != k and g == grp
                   and (vals[i] is None or abs(vals[i][f] - v) > tol)]
            if sib:
                state = (k, field, sib)
                what = f"{v:g} s subs" if field == "sub" else f"{v:.2f} h"
                # Name the group only when the block holds more than one:
                # the type inside a mixed set, else the set's own name
                mixed = len({g[1] for g in groups if g[0] == fm}) > 1
                if len(set(groups)) <= 1:
                    which = ""
                elif mixed and kind:
                    which = " LRGB" if kind == "lrgb" else f" {kind}"
                else:
                    which = f" {fm}" if fm else ""
                self._insp_offer_lbl.config(text=f"{what} on the other {len(sib)}{which}?")
                self._insp_offer_tip.text = (f"Use {what} on the other {len(sib)}{which} "
                                             f"filter{'s' if len(sib) > 1 else ''} of this set too")
        self._insp_offer_state = state
        if state and frame.winfo_manager() != "pack":
            main.pack_forget()
            frame.pack(side="left")
        elif not state and frame.winfo_manager() == "pack":
            frame.pack_forget()
            main.pack(side="left", fill="x", expand=True)

    def _insp_match(self):
        """Match: copy the edited value to the other filters in the set."""
        st = getattr(self, "_insp_offer_state", None)
        if not st:
            return
        k, field, sib = st
        txt = self._insp_rows[k][field].get()
        self._insp_suppress = True
        try:
            for i in sib:
                self._insp_rows[i][field].set(txt)
        finally:
            self._insp_suppress = False
        self._insp_offer = None
        self._insp_recalc()

    def _insp_dismiss_offer(self):
        self._insp_offer = None
        self._insp_recalc()

    def _insp_apply(self):
        """Update plan: write the edited sub-exposures and hours (subs and
        integration follow), Undo-able."""
        btn = getattr(self, "_insp_update_btn", None)
        if btn is None or not getattr(btn, "_lb_enabled", False):
            return
        vals = self._insp_values()
        if any(v is None for v in vals):
            return
        before = [dict(e) for e in self._plan_entries]
        for r, (sub, hrs) in zip(self._insp_rows, vals):
            e = self._plan_entries[r["row"]]
            n, integ = self._insp_subs(sub, hrs)
            e["exp_s"] = round(sub, 1)
            e["allocated_hrs"] = round(hrs, 2)
            e["n_subs"] = n
            e["total_int_hrs"] = integ
        self._insp_draft = None
        self._gantt_push_undo(before)
        self._refresh_plan_tree()
        self._gantt_show_note(f"Updated {self._insp_key[0]} · Undo puts it back")

    def _insp_discard(self):
        """Esc in the Inspector: drop unsaved edits."""
        self._insp_draft = None
        self._refresh_plan_tree()

    def _inspector_frame(self):
        """⌖ Frame in the Inspector: make the block's rig active, then Frame."""
        key, rows = self._selected_plan_group()
        if not rows:
            return
        e = self._plan_entries[rows[0]]
        red = self._red_str(e.get("reduction"))
        filt = e.get("filter_mode") or ""
        # Same path as Explore: a saved rig is applied by name (rig chip shows
        # it); an unsaved setup just sets the chips and reads "Custom…".
        self._sync_rig_to_app(e.get("scope"), e.get("camera"), red, filt)
        self._frame_from_card(e["target_id"])

    def _inspector_remove(self):
        """🗑 Remove in the Inspector: drop the selected block (every filter
        row of that target on that rig) — same as the block's ✕."""
        key, rows = self._selected_plan_group()
        if rows:
            self._remove_plan_block(rows)

    def _remove_plan_block(self, rows):
        """Remove one block (these plan rows: one target on one rig), Undo-able.
        The target stays pinned under RECENTLY TOUCHED in the search list —
        showing ＋ again — so it can go straight back onto a lane."""
        if not rows:
            return
        tid = self._plan_entries[rows[0]]["target_id"]
        before = [dict(e) for e in self._plan_entries]
        first = rows[0]
        for j in sorted(rows, reverse=True):
            del self._plan_entries[j]
        self._plan_card_selected = (min(first, len(self._plan_entries) - 1)
                                    if self._plan_entries else None)
        self._gantt_preview = None
        self._gantt_push_undo(before)
        self._mark_grid_touched(tid)
        self._refresh_plan_tree()
        self._refresh_visible_grid()
        self._gantt_show_note(f"Removed {tid} from tonight · Undo puts it back")

    def _update_plan_totals(self):
        """Recalculate the Plan dock's totals."""
        if not hasattr(self, "_plan_total_alloc_var"):
            return
        if not self._plan_entries:
            for v in (self._plan_total_alloc_var, self._plan_total_int_var,
                      self._plan_total_subs_var):
                v.set("—")
            return
        total_alloc = sum(e["allocated_hrs"] for e in self._plan_entries)
        total_int   = sum(e["total_int_hrs"] for e in self._plan_entries)
        total_subs  = sum(e["n_subs"]        for e in self._plan_entries)
        self._plan_total_alloc_var.set(f"{total_alloc:.1f}h")
        self._plan_total_int_var.set(f"{total_int:.2f}h")
        self._plan_total_subs_var.set(f"{total_subs:,}")

    def _clear_plan(self):
        """Clear all entries from tonight's plan after confirmation."""
        if not self._plan_entries:
            return
        if messagebox.askyesno("Clear Plan",
                "Remove all entries from tonight's plan?"):
            removed_ids = {e["target_id"] for e in self._plan_entries}
            self._plan_entries.clear()
            self._plan_card_selected = None
            self._refresh_plan_tree()
            # Same browsing-grid pin cleanup as removing one block (see
            # _gantt_sync_grid) — every entry is gone now, so this drops
            # the pin unconditionally.
            for tid in removed_ids:
                if hasattr(self, "_grid_touched"):
                    self._grid_touched.pop(tid, None)
            self._refresh_visible_grid()

    # ═══════════════════════════════════════════════════════════════════
    # SESSION I/O & NINA EXPORT
    # ═══════════════════════════════════════════════════════════════════

    # Current session-file schema version.  Bump and add migration logic
    # in _migrate_session when the entry dict shape changes.
    _SESSION_SCHEMA = 3

    @staticmethod
    def _migrate_session(data):
        """Apply forward migrations to a loaded session dict, return the entries list.

        Accepts both old (no session_schema key) and new session files.

        Migration history
        -----------------
        session_schema 0 → 1  (Beta1)
            • No entry-level changes — this version just stamps the schema
              so future entry-shape changes can be detected and migrated.
        session_schema 1 → 2  (Beta4_5)
            • Abbreviate ``filter_mode`` values from ``"Narrowband (Xnm)"``
              to ``"NB (Xnm)"`` in every plan entry to match the new UI labels.
        session_schema 2 → 3  (Beta4_5)
            • Abbreviate ``filter_mode`` values from ``"None (Luminance)"``
              to ``"Mono Lum"`` in every plan entry to match the new UI labels.
        """
        v = data.get("session_schema", 0)
        entries = data.get("entries", [])

        if v < 2:
            for e in entries:
                fm = e.get("filter_mode")
                if isinstance(fm, str) and fm.startswith("Narrowband "):
                    e["filter_mode"] = "NB " + fm[len("Narrowband "):]
            v = 2

        if v < 3:
            for e in entries:
                if e.get("filter_mode") == "None (Luminance)":
                    e["filter_mode"] = "Mono Lum"
            v = 3

        return entries

    @staticmethod
    def _group_plan_entries(entries):
        """Group plan rows by imaging setup: ``{(target_id, scope, camera):
        [rows…]}`` in first-seen order. One group = one target on one rig
        (all of its filters). The same object on two rigs — including two
        cameras sharing one scope — is two groups, so exports never merge
        them (a NINA CaptureSequenceList is loaded for one camera)."""
        groups = {}
        for e in entries:
            key = (e["target_id"], e.get("scope", ""), e.get("camera", ""))
            groups.setdefault(key, []).append(e)
        return groups

    def _save_session_as(self):
        """Prompt for a session name and save to a named .json file.

        Returns ``True`` if the file was written successfully, ``False`` if the
        user canceled the dialog or the write failed.  The return value is used
        by :meth:`_on_close` to decide whether to proceed with shutdown.
        """
        if not self._plan_entries:
            messagebox.showwarning("Empty Plan",
                "Tonight's plan is empty — add some targets first.")
            return False
        default = datetime.now().strftime("Session_%Y-%m-%d")
        path = filedialog.asksaveasfilename(
            title="Save Session",
            initialdir=str(self._get_sessions_dir()),
            initialfile=default,
            defaultextension=".json",
            filetypes=[("Session files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return False
        try:
            payload = {
                "session_schema": self._SESSION_SCHEMA,
                "name":    Path(path).stem,
                "saved":   datetime.now().strftime("%Y-%m-%d %H:%M"),
                "entries": self._plan_entries,
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            messagebox.showinfo("Saved", f"Session saved to:\n{path}")
            return True
        except OSError as e:
            messagebox.showerror("Save Failed", f"Could not write file.\n\nDetail: {e}")
            return False

    def _export_session(self):
        """Prompt for a file name and save tonight's plan as a formatted text report."""
        if not self._plan_entries:
            messagebox.showwarning("Empty Plan",
                "Tonight's plan is empty — add some targets first.")
            return
        default = datetime.now().strftime("Session_%Y-%m-%d")
        ftype_var = tk.StringVar()
        path = filedialog.asksaveasfilename(
            title="Export Session",
            initialdir=str(self._get_sessions_dir()),
            initialfile=default,
            defaultextension="",
            filetypes=[("Text report", "*.txt"), ("HTML report", "*.html"), ("All files", "*.*")],
            typevariable=ftype_var,
        )
        if not path:
            return
        # A typed, recognized extension wins; otherwise the file-type dropdown
        # selection decides the format and we append the matching extension.
        ext = Path(path).suffix.lower()
        if ext in (".html", ".htm"):
            fmt = "html"
        elif ext == ".txt":
            fmt = "text"
        else:
            fmt = "html" if "html" in (ftype_var.get() or "").lower() else "text"
            path = path + (".html" if fmt == "html" else ".txt")

        if fmt == "html":
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(self._build_session_html(Path(path).stem))
                messagebox.showinfo("Exported", f"Session exported to:\n{path}")
            except OSError as e:
                messagebox.showerror("Export Failed", f"Could not write file.\n\nDetail: {e}")
            return

        try:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            session_name = Path(path).stem
            lines = []
            lines.append(f"Lightbucket Astro Planner  —  Session: {session_name}")
            lines.append(f"Saved: {now_str}")
            lines.append("=" * 80)
            lines.append("")

            # One section per imaging setup — see _group_plan_entries.
            groups = self._group_plan_entries(self._plan_entries)
            total_targets = len(groups)
            target_num = 0

            for target_entries in groups.values():
                target_num += 1
                first = target_entries[0]

                lines.append("━" * 80)
                lines.append(f"TARGET {target_num} of {total_targets}")
                lines.append("━" * 80)
                lines.append("")

                # Report snapshot (strip and re-emit)
                report = first.get("report_text", "").strip()
                if report:
                    lines.append(report)
                else:
                    lines.append(f"TARGET: {first['target_id']} | {first.get('common', '')}")
                lines.append("")

                # Plan summary rows for each filter within this rig
                for e in target_entries:
                    filt_str = f"  Filter:   {e['filter']}" if e.get("filter") else ""
                    win_str  = f"{e['win_start']}–{e['win_end']}" if e.get("win_start") else "—"
                    ra_str   = self._fmt_ra_hms(e["ra_deg"])  if e.get("ra_deg")  is not None else "—"
                    dec_str  = self._fmt_dec_dms(e["dec_deg"]) if e.get("dec_deg") is not None else "—"
                    lines.append(f"  RA / Dec: {ra_str}  /  {dec_str}")
                    lines.append(f"  Scope:    {e['scope']}")
                    lines.append(f"  Camera:   {e['camera']}")
                    if filt_str:
                        lines.append(filt_str)
                    lines.append(f"  Bortle:   {e['bortle']}")
                    lines.append(f"  Exposure: {e['exp_s']}s × {e['n_subs']} subs  =  {e['total_int_hrs']:.2f}h integration")
                    lines.append(f"  Window:   {win_str}")
                    if len(target_entries) > 1:
                        lines.append("")

                lines.append("─" * 80)
                lines.append("")

            # Totals block
            total_subs  = sum(e["n_subs"]        for e in self._plan_entries)
            total_alloc = sum(e["allocated_hrs"]  for e in self._plan_entries)
            total_int   = sum(e["total_int_hrs"]  for e in self._plan_entries)
            lines.append("TOTALS")
            lines.append(f"  Targets:             {total_targets}")
            lines.append(f"  Total subs:          {total_subs}")
            lines.append(f"  Total allocated:     {total_alloc:.2f}h")
            lines.append(f"  Total integration:   {total_int:.2f}h")
            lines.append("=" * 80)

            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            messagebox.showinfo("Saved", f"Session saved to:\n{path}")
        except OSError as e:
            messagebox.showerror("Save Failed", f"Could not write file.\n\nDetail: {e}")


    def _build_session_html(self, session_name):
        """Build a self-contained, light-theme HTML plan report with a per-target
        altitude chart drawn as inline SVG.

        No external assets and no extra dependencies — the file opens in any
        browser, and a PDF copy is just Print -> Save as PDF.
        """
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        lat, lon = self._get_saved_location()
        site = (self.data.get("active_location") or "").strip()

        def esc(x):
            return (str(x if x is not None else "")
                    .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

        # One section per imaging setup — see _group_plan_entries.
        groups = self._group_plan_entries(self._plan_entries)
        total_targets = len(groups)

        total_subs  = sum(e["n_subs"]        for e in self._plan_entries)
        total_alloc = sum(e["allocated_hrs"] for e in self._plan_entries)
        total_int   = sum(e["total_int_hrs"] for e in self._plan_entries)

        if site and lat is not None and lon is not None:
            loc_str = f"{esc(site)} &middot; {lat:.4f}, {lon:.4f}"
        elif lat is not None and lon is not None:
            loc_str = f"{lat:.4f}, {lon:.4f}"
        else:
            loc_str = "location not set"

        css = (
            "*{box-sizing:border-box}"
            "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
            "color:#1f2730;margin:0;padding:28px;background:#f4f5f3;line-height:1.5}"
            ".page{max-width:880px;margin:0 auto;background:#fff;border:1px solid #d8dde3;"
            "border-radius:10px;padding:26px 32px}"
            ".hdr{border-bottom:2px solid #0f6e56;padding-bottom:10px;margin-bottom:16px}"
            ".hdr h1{font-size:20px;font-weight:600;margin:0}"
            ".hdr .sub{font-size:12px;color:#5f6b78;margin-top:4px}"
            ".totals{display:flex;flex-wrap:wrap;gap:20px;font-size:13px;margin-bottom:24px}"
            ".totals .k{color:#7a8593}.totals b{font-weight:600}"
            ".target{margin-bottom:30px;page-break-inside:avoid}"
            ".target h2{font-size:16px;font-weight:600;margin:0 0 10px;color:#16323b}"
            ".fields{display:grid;grid-template-columns:auto 1fr auto 1fr;gap:5px 16px;"
            "font-size:13px;margin-bottom:14px}"
            ".fields .k{color:#7a8593;white-space:nowrap}"
            "table.subs{width:100%;border-collapse:collapse;font-size:12.5px;margin-bottom:14px}"
            "table.subs th{text-align:left;font-weight:600;color:#5f6b78;"
            "border-bottom:1px solid #d8dde3;padding:4px 10px 6px 0}"
            "table.subs td{padding:4px 10px 4px 0;border-bottom:1px solid #eef1f4}"
            ".chart{border:1px solid #e2e7ec;border-radius:6px;background:#fbfcfd;padding:6px}"
            ".note{font-size:12px;color:#9aa5b1;font-style:italic;padding:10px 0}"
            ".foot{border-top:1px solid #e2e7ec;margin-top:18px;padding-top:10px;"
            "font-size:11px;color:#9aa5b1;text-align:right}"
            "@media print{body{background:#fff;padding:0}"
            ".page{border:none;border-radius:0;max-width:none;padding:0}"
            ".target{page-break-inside:avoid}}"
        )

        out = []
        out.append("<!DOCTYPE html>")
        out.append('<html lang="en"><head><meta charset="utf-8">')
        out.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
        out.append(f"<title>{esc(session_name)} &mdash; Lightbucket Astro Planner</title>")
        out.append(f"<style>{css}</style></head><body><div class=\"page\">")
        out.append("<div class=\"hdr\"><h1>Lightbucket Astro Planner</h1>")
        out.append(f"<div class=\"sub\">Session: {esc(session_name)} &middot; "
                   f"generated {now_str} &middot; {loc_str}</div></div>")

        out.append("<div class=\"totals\">"
                   f"<span><span class=\"k\">Targets</span> <b>{total_targets}</b></span>"
                   f"<span><span class=\"k\">Subs</span> <b>{total_subs}</b></span>"
                   f"<span><span class=\"k\">Allocated</span> <b>{total_alloc:.1f} h</b></span>"
                   f"<span><span class=\"k\">Integration</span> <b>{total_int:.1f} h</b></span>"
                   "</div>")

        num = 0
        for (tid, _scope_key, _camera_key), group in groups.items():
            num += 1
            first = group[0]
            common = (first.get("common") or "").split(",")[0].strip()
            title = esc(tid) + (f" &mdash; {esc(common)}" if common else "")

            ra  = first.get("ra_deg")
            dec = first.get("dec_deg")
            ra_str  = self._fmt_ra_hms(ra)   if ra  is not None else "&mdash;"
            dec_str = self._fmt_dec_dms(dec)  if dec is not None else "&mdash;"
            pa  = first.get("rotation_angle", 0.0) or 0.0

            out.append("<div class=\"target\">")
            out.append(f"<h2>{num}. {title}</h2>")
            out.append("<div class=\"fields\">"
                       f"<span class=\"k\">RA / Dec</span><span>{ra_str} / {dec_str}</span>"
                       f"<span class=\"k\">Position angle</span><span>{pa:.1f}&deg;</span>"
                       f"<span class=\"k\">Scope</span><span>{esc(first.get('scope', ''))}</span>"
                       f"<span class=\"k\">Camera</span><span>{esc(first.get('camera', ''))}</span>"
                       f"<span class=\"k\">Reduction</span><span>{esc(first.get('reduction', '1.0×'))}</span>"
                       f"<span class=\"k\">Bortle</span><span>{esc(first.get('bortle', ''))}</span>"
                       "</div>")

            out.append("<table class=\"subs\"><thead><tr>"
                       "<th>Filter</th><th>Sub</th><th>Count</th>"
                       "<th>Integration</th><th>Window</th></tr></thead><tbody>")
            for e in group:
                filt = esc(e.get("filter") or "&mdash;") if e.get("filter") else "&mdash;"
                win  = (f"{e['win_start']}&ndash;{e['win_end']}"
                        if e.get("win_start") and e.get("win_end") else "&mdash;")
                out.append(f"<tr><td>{filt}</td>"
                           f"<td>{(e.get('exp_s') or 0):.0f} s</td>"
                           f"<td>{e.get('n_subs', 0)}</td>"
                           f"<td>{e.get('total_int_hrs', 0.0):.2f} h</td>"
                           f"<td>{win}</td></tr>")
            out.append("</tbody></table>")

            if lat is None or lon is None:
                out.append("<div class=\"note\">Observer location not set &mdash; "
                           "altitude chart omitted.</div>")
            else:
                svg = self._altitude_chart_svg(ra, dec, lat, lon,
                                               first.get("win_start"), first.get("win_end"))
                if svg:
                    out.append(f"<div class=\"chart\">{svg}</div>")
                else:
                    out.append("<div class=\"note\">No astronomical-dark window at this "
                               "site tonight &mdash; altitude chart omitted.</div>")
            out.append("</div>")

        out.append(f"<div class=\"foot\">Generated by Lightbucket Astro Planner &middot; "
                   f"{now_str} &middot; coordinates J2000</div>")
        out.append("</div></body></html>")
        return "\n".join(out)

    def _altitude_chart_svg(self, ra_deg, dec_deg, lat, lon,
                            win_start=None, win_end=None, width=760, height=190):
        """Return an inline-SVG altitude-vs-time chart for one target, styled for
        the light HTML report.

        Mirrors the Frame dialog's chart (astronomical-dark window, altitude curve,
        min-altitude and horizon lines, imaging-window markers, moon rise/set,
        peak marker), using the same module-level astronomy helpers.  Returns ""
        when coordinates/location are missing or there is no dark window, so the
        caller can substitute a short note.
        """
        if ra_deg is None or dec_deg is None or lat is None or lon is None:
            return ""

        # Same dark-window / altitude / moon sampling as the Frame dialog.
        ser = self._sample_altitude_series({"ra_deg": ra_deg, "dec_deg": dec_deg}, lat, lon)
        if ser["dark_start_jd"] is None:
            return ""
        utc_offset_h  = ser["utc_offset_h"]
        dark_start_jd = ser["dark_start_jd"]
        dark_end_jd   = ser["dark_end_jd"]
        scan_start    = ser["scan_start"]
        total_jd      = ser["total_jd"]
        n_steps       = ser["n_steps"]
        times_h       = ser["times_h"]
        alts          = ser["alts"]

        def _frac_label(frac):
            jd = scan_start + frac * total_jd
            lh = (((jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
            return f"{int(lh):02d}:{int((lh % 1) * 60):02d}"

        moon_rise_x = ser["moon_rise_frac"]
        moon_set_x  = ser["moon_set_frac"]
        moon_rise_lbl = _frac_label(moon_rise_x) if moon_rise_x is not None else ""
        moon_set_lbl  = _frac_label(moon_set_x) if moon_set_x is not None else ""

        # Layout
        lm, rm, tm, bm = 42, 14, 18, 28
        pw = width - lm - rm
        ph = height - tm - bm
        y_min = max(-10, min(alts) - 5)
        y_max = min(90,  max(alts) + 8)
        y_range = (y_max - y_min) or 1
        min_alt = int(self._min_alt())

        def ix(i):  return lm + (i / (n_steps - 1)) * pw
        def iy(a):  return tm + ph - ((a - y_min) / y_range) * ph
        def cyf(y): return max(tm, min(tm + ph, y))
        def fx(fr): return lm + fr * pw

        dark_x0 = lm + ((dark_start_jd - scan_start) / total_jd) * pw
        dark_x1 = lm + ((dark_end_jd   - scan_start) / total_jd) * pw

        s = []
        s.append(f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" '
                 f'style="width:100%;height:auto;font-family:sans-serif" role="img" '
                 f'aria-label="Altitude versus time across tonight\'s dark window">')
        # Background: twilight surround + darker astronomical-dark band
        s.append(f'<rect x="{lm:.1f}" y="{tm}" width="{pw:.1f}" height="{ph}" fill="#eef2f6"/>')
        s.append(f'<rect x="{dark_x0:.1f}" y="{tm}" width="{(dark_x1 - dark_x0):.1f}" '
                 f'height="{ph}" fill="#d9e2ec"/>')
        # Altitude grid + labels
        for a in range(0, 91, 15):
            if y_min <= a <= y_max:
                y = iy(a)
                s.append(f'<line x1="{lm}" y1="{y:.1f}" x2="{lm + pw:.1f}" y2="{y:.1f}" '
                         f'stroke="#dde4ec" stroke-width="1"/>')
                s.append(f'<text x="{lm - 5}" y="{y + 3:.1f}" fill="#7a8593" '
                         f'font-size="10" text-anchor="end">{a}&#176;</text>')
        # Horizon (0 deg)
        if y_min <= 0 <= y_max:
            yh = iy(0)
            s.append(f'<line x1="{lm}" y1="{yh:.1f}" x2="{lm + pw:.1f}" y2="{yh:.1f}" '
                     f'stroke="#d6a6a6" stroke-width="1" stroke-dasharray="5 4"/>')
        # Minimum-altitude line (from Settings)
        if y_min <= min_alt <= y_max:
            ym = iy(min_alt)
            s.append(f'<line x1="{lm}" y1="{ym:.1f}" x2="{lm + pw:.1f}" y2="{ym:.1f}" '
                     f'stroke="#c79a33" stroke-width="1" stroke-dasharray="4 5"/>')
            s.append(f'<text x="{lm + 4}" y="{ym - 4:.1f}" fill="#9a7a1f" '
                     f'font-size="10">{min_alt}&#176; min</text>')
        # X-axis time labels
        dark_span_h = (dark_end_jd - dark_start_jd) * 24.0
        label_step_h = 1 if dark_span_h <= 8 else 2
        scan_start_localh = (((scan_start + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
        h = math.ceil(scan_start_localh / label_step_h) * label_step_h
        guard = 0
        while guard < 48:
            guard += 1
            h_frac = ((h - scan_start_localh) % 24) / (total_jd * 24.0)
            if h_frac > 1.0:
                break
            x = lm + h_frac * pw
            s.append(f'<line x1="{x:.1f}" y1="{tm}" x2="{x:.1f}" y2="{tm + ph}" '
                     f'stroke="#e6ebf0" stroke-width="1"/>')
            s.append(f'<text x="{x:.1f}" y="{tm + ph + 13}" fill="#7a8593" '
                     f'font-size="10" text-anchor="middle">{int(h) % 24:02d}:00</text>')
            if h_frac > 0.98:
                break
            h = (h + label_step_h) % 24
        # Imaging-window markers
        for wt in (win_start, win_end):
            if wt:
                try:
                    p = wt.split(":")
                    wh = float(p[0]) + float(p[1]) / 60.0
                    wf = ((wh - scan_start_localh) % 24) / (total_jd * 24.0)
                    if 0.0 <= wf <= 1.0:
                        wx = lm + wf * pw
                        s.append(f'<line x1="{wx:.1f}" y1="{tm}" x2="{wx:.1f}" '
                                 f'y2="{tm + ph}" stroke="#3f9d4a" stroke-width="1.2" '
                                 f'stroke-dasharray="4 4"/>')
                except (ValueError, IndexError):
                    pass
        # Moon rise/set bars
        for mx, mlbl, ta, ox in ((moon_rise_x, moon_rise_lbl, "start", 4),
                                 (moon_set_x,  moon_set_lbl,  "end",  -4)):
            if mx is not None:
                x = fx(mx)
                s.append(f'<line x1="{x:.1f}" y1="{tm}" x2="{x:.1f}" y2="{tm + ph}" '
                         f'stroke="#b9a94a" stroke-width="2"/>')
                s.append(f'<text x="{x + ox:.1f}" y="{tm + 11}" fill="#8a7d2a" '
                         f'font-size="10" text-anchor="{ta}">\u263e {mlbl}</text>')
        # Soft fill under the above-horizon curve
        above = [(ix(i), cyf(iy(alts[i]))) for i in range(n_steps) if alts[i] >= 0]
        if len(above) >= 2:
            base_y = cyf(iy(0)) if y_min <= 0 <= y_max else tm + ph
            inner = " ".join(f"{x:.1f},{y:.1f}" for x, y in above)
            poly = f"{above[0][0]:.1f},{base_y:.1f} {inner} {above[-1][0]:.1f},{base_y:.1f}"
            s.append(f'<polygon points="{poly}" fill="#e3f2ec"/>')
        # Altitude curve
        curve = " ".join(f"{ix(i):.1f},{cyf(iy(alts[i])):.1f}" for i in range(n_steps))
        s.append(f'<polyline points="{curve}" fill="none" stroke="#0f6e56" stroke-width="2"/>')
        # Peak marker
        peak_i = max(range(n_steps), key=lambda i: alts[i])
        px, py = ix(peak_i), cyf(iy(alts[peak_i]))
        peak_h = int(times_h[peak_i]) % 24
        peak_m = int((times_h[peak_i] % 1) * 60)
        s.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="#ba7517"/>')
        p_anchor = "start" if px < lm + pw * 0.6 else "end"
        p_ox = 7 if p_anchor == "start" else -7
        s.append(f'<text x="{px + p_ox:.1f}" y="{py - 7:.1f}" fill="#8a560f" '
                 f'font-size="10" font-weight="500" text-anchor="{p_anchor}">'
                 f'\u25b2 {alts[peak_i]:.0f}&#176; @ {peak_h:02d}:{peak_m:02d}</text>')
        # Plot border
        s.append(f'<rect x="{lm:.1f}" y="{tm}" width="{pw:.1f}" height="{ph}" '
                 f'fill="none" stroke="#cdd5de" stroke-width="1"/>')
        s.append('</svg>')
        return "".join(s)

    def _build_nina_xml(self, entries):
        """Build NINA .ninaTargetSet XML content for the given plan entries.

        Returns (xml_string, n_targets).
        """
        def _ra_parts(ra_deg):
            ra_h = (ra_deg % 360.0) / 15.0
            h    = int(ra_h)
            m    = int((ra_h - h) * 60)
            s    = (ra_h - h - m / 60.0) * 3600.0
            return h, m, s

        def _dec_parts(dec_deg):
            negative = dec_deg < 0
            dec_abs  = abs(dec_deg)
            d = int(dec_abs)
            m = int((dec_abs - d) * 60)
            s = (dec_abs - d - m / 60.0) * 3600.0
            return d, m, s, negative

        # One CaptureSequenceList per imaging setup — see _group_plan_entries.
        groups = self._group_plan_entries(entries)

        lines = ['<?xml version="1.0" encoding="utf-8"?>']
        lines.append('<ArrayOfCaptureSequenceList '
                     'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                     'xmlns:xsd="http://www.w3.org/2001/XMLSchema">')

        for (tid, _scope_key, _camera_key), target_entries in groups.items():
            first = target_entries[0]

            # Prefer the FOV-framed center (catalog center adjusted for any pan
            # of the framing box); fall back to the catalog center when absent.
            ra_deg  = first.get("framed_ra_deg")
            if ra_deg is None:
                ra_deg = first.get("ra_deg", 0.0)
            dec_deg = first.get("framed_dec_deg")
            if dec_deg is None:
                dec_deg = first.get("dec_deg", 0.0)
            rah, ram, ras             = _ra_parts(ra_deg)
            decd, decm, decs, neg_dec = _dec_parts(dec_deg)
            pos_angle = first.get("rotation_angle", 0.0)

            common = first.get("common", "").strip()
            target_name = f"{tid} {common}".strip() if common else tid
            for ch, esc in [("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;")]:
                target_name = target_name.replace(ch, esc)

            lines.append(
                f'  <CaptureSequenceList TargetName="{target_name}" Mode="STANDARD" '
                f'RAHours="{rah}" RAMinutes="{ram}" RASeconds="{ras:.2f}" '
                f'DecDegrees="{decd}" DecMinutes="{decm}" DecSeconds="{decs:.1f}" '
                f'PositionAngle="{pos_angle:.1f}" '
                f'Delay="0" SlewToTarget="false" AutoFocusOnStart="false" '
                f'CenterTarget="false" RotateTarget="false" StartGuiding="false" '
                f'AutoFocusOnFilterChange="false" AutoFocusAfterSetTime="false" '
                f'AutoFocusSetTime="30" AutoFocusAfterSetExposures="false" '
                f'AutoFocusSetExposures="10" AutoFocusAfterTemperatureChange="false" '
                f'AutoFocusAfterTemperatureChangeAmount="5" AutoFocusAfterHFRChange="false" '
                f'AutoFocusAfterHFRChangeAmount="10">'
            )

            for e in target_entries:
                exp_s  = e.get("exp_s", 1.0) or 1.0
                n_subs = e.get("n_subs", 1)  or 1
                filt_name = e.get("filter", "") or ""
                for ch, esc in [("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;")]:
                    filt_name = filt_name.replace(ch, esc)
                lines.append('    <CaptureSequence>')
                lines.append('      <Enabled>true</Enabled>')
                lines.append(f'      <ExposureTime>{exp_s}</ExposureTime>')
                lines.append('      <ImageType>LIGHT</ImageType>')
                if filt_name:
                    lines.append('      <FilterType>')
                    lines.append(f'        <Name>{filt_name}</Name>')
                    lines.append('      </FilterType>')
                lines.append('      <Binning>')
                lines.append('        <X>1</X>')
                lines.append('        <Y>1</Y>')
                lines.append('      </Binning>')
                lines.append('      <Gain>-1</Gain>')
                lines.append('      <Offset>-1</Offset>')
                lines.append(f'      <TotalExposureCount>{n_subs}</TotalExposureCount>')
                lines.append('      <ProgressExposureCount>0</ProgressExposureCount>')
                lines.append('      <Dither>false</Dither>')
                lines.append('      <DitherAmount>1</DitherAmount>')
                lines.append('    </CaptureSequence>')

            neg_str = "true" if neg_dec else "false"
            lines.append('    <Coordinates>')
            lines.append(f'      <RA>{(ra_deg % 360.0) / 15.0:.10f}</RA>')
            lines.append(f'      <Dec>{dec_deg:.5f}</Dec>')
            lines.append('      <Epoch>J2000</Epoch>')
            lines.append('    </Coordinates>')
            lines.append(f'    <NegativeDec>{neg_str}</NegativeDec>')
            lines.append('  </CaptureSequenceList>')

        lines.append('</ArrayOfCaptureSequenceList>')
        return "\n".join(lines) + "\n", len(groups)

    def _export_nina(self):
        """Export tonight's plan as N.I.N.A. CaptureSequenceList (.ninaTargetSet).

        If entries use more than one rig \u2014 a scope+camera combo, which
        includes two cameras sharing one scope (e.g. an LRGB camera and a
        narrowband camera riding the same telescope) \u2014 a separate file is
        written per rig (the user picks a directory and filenames are
        auto-generated). When every entry shares a single rig the original
        single-file dialog is used. A CaptureSequenceList file is loaded
        into NINA for whichever camera is currently connected, so two rigs
        must never end up combined into one file even if they share a scope.
        """
        if not self._plan_entries:
            messagebox.showwarning("Empty Plan",
                "Tonight's plan is empty \u2014 add some targets first.")
            return

        # Determine distinct rigs (scope, camera) in the plan.
        distinct_rigs = []
        for e in self._plan_entries:
            rig = (e.get("scope", "") or "", e.get("camera", "") or "")
            if rig not in distinct_rigs:
                distinct_rigs.append(rig)

        date_tag = datetime.now().strftime("Session_%Y-%m-%d")

        if len(distinct_rigs) <= 1:
            # ---------- single-rig: original behavior ----------
            path = filedialog.asksaveasfilename(
                title="Export as NINA Target Set",
                initialdir=str(self._get_sessions_dir()),
                initialfile=date_tag,
                defaultextension=".ninaTargetSet",
                filetypes=[("NINA target set", "*.ninaTargetSet"), ("All files", "*.*")],
            )
            if not path:
                return
            xml, n_targets = self._build_nina_xml(self._plan_entries)
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(xml)
                messagebox.showinfo("Exported",
                    f"NINA target set exported with {n_targets} target(s):\n{path}")
            except OSError as exc:
                messagebox.showerror("Export Failed",
                    f"Could not write file.\n\nDetail: {exc}")
        else:
            # ---------- multi-rig: one file per scope+camera ----------
            out_dir = filedialog.askdirectory(
                title="Choose folder for per-rig NINA exports",
                initialdir=str(self._get_sessions_dir()),
            )
            if not out_dir:
                return

            saved_paths = []
            for scope_name, camera_name in distinct_rigs:
                rig_entries = [e for e in self._plan_entries
                               if (e.get("scope", "") or "") == scope_name
                               and (e.get("camera", "") or "") == camera_name]
                # Filesystem-safe scope AND camera \u2014 both are needed so two
                # cameras sharing one scope don't collide on one filename.
                safe_scope  = re.sub(r'[<>:"/\\|?*]', '_', scope_name)  if scope_name  else "NoScope"
                safe_camera = re.sub(r'[<>:"/\\|?*]', '_', camera_name) if camera_name else "NoCamera"
                fname = f"{date_tag}_{safe_scope}_{safe_camera}.ninaTargetSet"
                fpath = os.path.join(out_dir, fname)

                xml, _ = self._build_nina_xml(rig_entries)
                try:
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(xml)
                    saved_paths.append(fpath)
                except OSError as exc:
                    messagebox.showerror("Export Failed",
                        f"Could not write file for '{scope_name} / {camera_name}'.\n\nDetail: {exc}")
                    return

            summary = "\n".join(os.path.basename(p) for p in saved_paths)
            messagebox.showinfo("Exported",
                f"Exported {len(saved_paths)} NINA target set(s) "
                f"to {out_dir}:\n\n{summary}")

    def _load_session(self):
        """Load a saved session file, prompting to save the current plan first."""
        if self._plan_entries:
            resp = messagebox.askyesnocancel(
                "Unsaved Plan",
                "Tonight's plan has entries that will be replaced.\n\n"
                "Save the current plan before loading?")
            if resp is None:        # Cancel
                return
            if resp:                # Yes — save first
                if not self._save_session_as():
                    return          # save canceled or failed — keep current plan

        path = filedialog.askopenfilename(
            title="Load Session",
            initialdir=str(self._get_sessions_dir()),
            filetypes=[("Session files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("not a session file")
            entries, skipped = self._validate_session_entries(
                self._migrate_session(data))
            if not entries:
                raise ValueError("no usable targets in this file")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError,
                ValueError, TypeError, AttributeError) as e:
            messagebox.showerror("Load Failed", f"Could not read session file.\n\nDetail: {e}")
            return

        previous = self._plan_entries
        try:
            self._plan_entries = entries
            self._register_plan_customs()     # custom sky-map targets aren't in the catalog
            # Pin every loaded target to the top of the browsing grid too —
            # same as a manually-added target (see _mark_grid_touched) —
            # so re-finding one of them right after loading never requires
            # a fresh search. Mark in REVERSE plan order: _mark_grid_touched
            # moves each id to the end of an insertion-ordered dict, and
            # _populate_visible_grid reads that dict newest-marked-first, so
            # marking the plan's LAST target first and its FIRST target last
            # makes the grid's pinned order match the plan's own top-to-
            # bottom order rather than reversing it. Dedup by target_id — a
            # multi-filter target has one plan row per filter.
            seen_ids = set()
            for e in reversed(self._plan_entries):
                tid = e.get("target_id")
                if tid and tid not in seen_ids:
                    seen_ids.add(tid)
                    self._mark_grid_touched(tid)
            self._refresh_plan_tree()
            self._refresh_visible_grid()
            name = data.get("name", Path(path).stem)
            note = (f"\n\n{skipped} damaged row(s) were skipped."
                    if skipped else "")
            messagebox.showinfo("Loaded", f"Session '{name}' loaded with "
                                f"{self._plan_target_count()} target(s).{note}")
        except Exception as e:      # noqa: BLE001 — roll back, never half-load
            self._plan_entries = previous
            try:
                self._refresh_plan_tree()
            except Exception:       # noqa: BLE001
                pass
            messagebox.showerror("Load Failed",
                "That session file could not be shown, so your current plan "
                f"was kept.\n\nDetail: {e}")

    @staticmethod
    def _validate_session_entries(entries):
        """Return (good_entries, n_skipped) for a loaded session's entry list.

        Keeps only dict rows that carry the fields the plan view needs
        (target id, coordinates, rig) with numeric values where numbers are
        expected, so one damaged row can't crash the Plan tab."""
        if not isinstance(entries, list):
            raise ValueError("session has no entry list")
        good, skipped = [], 0
        for e in entries:
            try:
                if not isinstance(e, dict) or not str(e.get("target_id") or "").strip():
                    raise ValueError
                for k in ("ra_deg", "dec_deg"):
                    e[k] = float(e[k])
                for k in ("allocated_hrs", "exp_s", "total_int_hrs"):
                    if e.get(k) is not None:
                        e[k] = float(e[k])
                if e.get("n_subs") is not None:
                    e["n_subs"] = int(e["n_subs"])
                for k in ("scope", "camera", "filter_mode"):
                    if e.get(k) is not None and not isinstance(e[k], str):
                        raise ValueError
                good.append(e)
            except (KeyError, TypeError, ValueError):
                skipped += 1
        return good, skipped

    # ═══════════════════════════════════════════════════════════════════
    # LOCATION & ALTITUDE-CHART HELPERS
    # ═══════════════════════════════════════════════════════════════════

    def _get_saved_location(self):
        """Return the observer's saved (lat, lon) in degrees, or (None, None) if unset."""
        loc = self.data.get("location", {})
        lat, lon = loc.get("lat"), loc.get("lon")
        if lat is not None and lon is not None:
            return float(lat), float(lon)
        return None, None

    # ── Named location profiles ───────────────────────────────────────────

    def _location_names(self):
        """Return saved location-profile names, in order."""
        return [p.get("name", "") for p in self.data.get("locations", []) if p.get("name")]

    def _find_location(self, name):
        """Return the saved location profile dict with this name (ignoring
        case and extra spaces, exact match preferred), or None."""
        locs = self.data.get("locations", [])
        for p in locs:
            if p.get("name") == name:
                return p
        want = _name_key(name)
        for p in locs:
            if _name_key(p.get("name")) == want:
                return p
        return None

    def _apply_location(self, name):
        """Make the named profile the active observer location.

        Copies the profile's lat/lon into ``data['location']`` — the single
        resolved location every calculation already reads — records it as the
        active profile, persists, and refreshes the twilight/moon headers.
        Keeps the Settings fields/dropdown in sync when that tab exists.
        Returns (lat, lon), or (None, None) if the name is unknown.
        """
        p = self._find_location(name)
        if p is None:
            return None, None
        lat, lon = p.get("lat"), p.get("lon")
        self.data["location"] = {"lat": lat, "lon": lon}
        self.data["active_location"] = p.get("name", name)
        # The site's own sky: older profiles start with the default Bortle
        if not p.get("bortle") or p["bortle"] not in BORTLE_FACTORS:
            p["bortle"] = self.data.get("settings", {}).get("default_bortle", "4 (Rural/Suburban)")
        self._persist_data()
        self.refresh_twilight_header()
        self.refresh_moon_header()
        if hasattr(self, "bortle_choice") and self.bortle_choice.get() != p["bortle"]:
            self.bortle_choice.set(p["bortle"])        # exposures follow (_on_bortle_changed)
        if hasattr(self, "_settings_lat_var") and lat is not None:
            self._settings_lat_var.set(f"{float(lat):.4f}")
            self._settings_lon_var.set(f"{float(lon):.4f}")
        if hasattr(self, "_settings_loc_choice"):
            self._settings_loc_choice.set(name)
        return (float(lat), float(lon)) if lat is not None else (None, None)

    def _refresh_location_dropdowns(self):
        """Repopulate the Settings tab's location dropdown."""
        names  = self._location_names()
        active = self.data.get("active_location", "")
        if hasattr(self, "_settings_loc_combo"):
            try:
                self._settings_loc_combo["values"] = names
                self._settings_loc_choice.set(active)
            except tk.TclError:
                pass

    def _on_settings_location_selected(self, event=None):
        """Settings location dropdown changed — activate the picked profile."""
        name = self._settings_loc_choice.get()
        if not name:
            return
        lat, lon = self._apply_location(name)
        if lat is not None:
            self._settings_loc_status.config(
                text=f"✅ Active location: {name}", foreground="#4caf50")
            self._refresh_visible_grid()
            self._refresh_plan_tree()          # strip + Inspector are about this site

    def _alt_canvas_motion(self, event):
        """Crosshair + tooltip showing time & altitude at the hovered chart position."""
        meta = getattr(self, "_chart_meta", None)
        if not self._chart_view_open():
            return

        # Remove previous crosshair and on-canvas tooltip
        self.alt_canvas.delete("_crosshair")
        self.alt_canvas.delete("_chtip")

        if meta is None:
            return

        lm = meta["lm"]; tm = meta["tm"]
        pw = meta["pw"]; ph = meta["ph"]
        x, y = event.x, event.y

        # Only act when inside the plot area
        if not (lm <= x <= lm + pw and tm <= y <= tm + ph):
            return

        # ── Crosshair lines ──────────────────────────────────────────────────
        nm = self.night_mode
        ch_col = "#880000" if nm else "#aabbcc"
        self.alt_canvas.create_line(x, tm, x, tm + ph,
                                    fill=ch_col, width=1, dash=(3, 3),
                                    tags="_crosshair")
        self.alt_canvas.create_line(lm, y, lm + pw, y,
                                    fill=ch_col, width=1, dash=(3, 3),
                                    tags="_crosshair")

        # ── Interpolate time and altitude ────────────────────────────────────
        frac     = (x - lm) / pw
        time_h   = (meta["scan_start_localh"] + frac * meta["total_jd_h"]) % 24.0
        time_str = f"{int(time_h):02d}:{int((time_h % 1) * 60):02d}"

        times_h = meta["times_h"]; alts = meta["alts"]
        idx     = max(0, min(len(times_h) - 1, int(round(frac * (len(times_h) - 1)))))
        alt_val = alts[idx]

        tip = f" {time_str}   {alt_val:.1f}° "

        # Check moon bars and prepend if near one
        for bar_x, moon_tip in self._moon_bar_hits:
            if abs(x - bar_x) <= 8:
                tip = moon_tip.replace("\n", "  |  ") + "\n" + tip
                break

        # ── Draw tooltip as canvas items (avoids Toplevel Leave interference) ─
        tip_x = x + 12
        tip_y = y - 14
        # Keep tooltip inside canvas bounds
        tip_x = min(tip_x, lm + pw - 80)
        tip_y = max(tip_y, tm + 4)

        # Shadow + background box, then text
        self.alt_canvas.create_text(tip_x + 1, tip_y + 1, text=tip,
                                    fill="#000000", anchor="nw",
                                    font=("Helvetica", 9, "bold"), tags="_chtip")
        self.alt_canvas.create_text(tip_x, tip_y, text=tip,
                                    fill="#ffee44", anchor="nw",
                                    font=("Helvetica", 9, "bold"), tags="_chtip")

    def _alt_canvas_leave(self, event=None):
        """Hide the chart crosshair and on-canvas tooltip."""
        if self._chart_view_open():
            self.alt_canvas.delete("_crosshair")
            self.alt_canvas.delete("_chtip")

    def _autodetect_location(self):
        """Try to get lat/lon from IP geolocation. Returns (lat, lon) or (None, None).

        Blocking (up to ~5 s per provider) — call it from a background
        thread (see _detect_location_async). Requests carry the app's own
        User-Agent: some providers refuse Python's default one, which made
        detection fail on some machines but not others."""
        headers = {"User-Agent": f"LightbucketAstroPlanner/{__version__}",
                   "Accept": "application/json"}

        def _get(url):
            req = urllib.request.Request(url, headers=headers)
            with _urlopen(req, 5) as resp:
                return json.loads(resp.read().decode())

        try:
            data = _get("https://ipapi.co/json/")
            return float(data["latitude"]), float(data["longitude"])
        except (urllib.error.URLError, OSError, json.JSONDecodeError,
                KeyError, ValueError, TypeError) as exc:
            # Unreachable, rate-limited ({"error": true, ...}) or malformed —
            # fall through to the second provider.
            sys.stderr.write(f"[location] ipapi.co failed: {exc!r}\n")
        try:
            data = _get("https://ipinfo.io/json")
            lat, lon = data["loc"].split(",")
            return float(lat), float(lon)
        except (urllib.error.URLError, OSError, json.JSONDecodeError,
                KeyError, ValueError, TypeError, AttributeError) as exc:
            # Both providers failed — callers ask the user to enter coordinates.
            sys.stderr.write(f"[location] ipinfo.io failed: {exc!r}\n")
            return None, None

    # ═══════════════════════════════════════════════════════════════════
    # CATALOG VISIBILITY SCAN (Plan tab browsing grid)
    # ═══════════════════════════════════════════════════════════════════

    def _scan_visible_targets(self, lat, lon, min_alt=20.0, obj_type="All Types",
                               mag_limit=None, use_surf_br=False, seasonal_only=True,
                               require_min_alt=True, progress_cb=None, inputs_out=None):
        """Scan the catalog, optionally gated on visibility above ``min_alt``.

        Used by the Tonight's Plan browsing grid (and for any target pinned
        there that the current scan didn't include).

        Also respects ``self.catalog_filter`` (the NGC/IC/Messier/Caldwell/
        Sharpless/Other toggle set edited in the Plan tab's ⚙ Filters
        popover) — same rule as the search suggestion popup: a
        candidate is kept only if its ``catalogs`` tag set overlaps the
        user's enabled catalogs, with no "rides along" exception. This is
        applied here, in the one scan both the grid and the popup share, so
        the catalog restriction is never missed by an individual caller.

        Args mirror the popup's filter controls: ``obj_type`` is a value from
        ``OBJECT_TYPE_FILTERS`` or "All Types"; ``mag_limit`` is a v-mag or
        surface-brightness ceiling (``use_surf_br`` picks which), or ``None``
        for no magnitude filter; ``seasonal_only`` restricts to the current
        season's target list (with an automatic full-catalog fallback if a
        type filter empties the seasonal list). ``require_min_alt`` (default
        True) is the Plan tab grid's "🌙 Tonight" / "🔭 All" mode switch —
        when False, every candidate that survives the type/magnitude/seasonal
        filters is included regardless of tonight's altitude, for browsing or
        planning ahead; ``min_alt`` is still passed to ``_alt_rise_tonight``
        either way, so ``rise_label`` stays meaningful ("rises above 20° at
        22:15") even when it isn't being used to exclude anything.
        ``progress_cb(i, total)``, if given, is called every 20 candidates
        during the (potentially slow, ~13,000-object) altitude scan — callers
        on the UI thread should run this whole method in a background
        thread, same as the popup does.

        Returns ``(results, fallback_note)`` where ``results`` is a list of
        ``(target_dict, max_alt, rise_label)`` tuples sorted by altitude
        descending, and ``fallback_note`` is a user-facing string (possibly
        empty) describing the seasonal-fallback case above. ``inputs_out``,
        a dict, is filled with each kept target's tonight-score inputs
        (see _tonight_inputs), keyed by id.
        """
        month = _planning_local_noon().month
        if month in [12, 1, 2]:
            season = "Winter"
        elif month in [3, 4, 5]:
            season = "Spring"
        elif month in [6, 7, 8]:
            season = "Summer"
        else:
            season = "Autumn"

        if seasonal_only:
            seasonal_ids = set()
            for sid in SEASONAL_TARGETS[season]:
                key = sid.replace(" ", "").upper()
                t = self.targets.get(key) or self.common_names_map.get(key)
                if t:
                    seasonal_ids.add(t["id"])
            candidates = [t for t in self.targets.values() if t["id"] in seasonal_ids]
            # deduplicate by id
            seen = set(); unique = []
            for t in candidates:
                if t["id"] not in seen:
                    seen.add(t["id"]); unique.append(t)
            candidates = unique
        else:
            # Use all targets with known RA/Dec and reasonable size
            seen = set(); candidates = []
            for t in self.targets.values():
                if t["id"] not in seen and t.get("ra_deg", 0) != 0 and t.get("size_maj", 0) > 0:
                    seen.add(t["id"]); candidates.append(t)

        # Apply type filter
        fallback_note = ""
        if obj_type != "All Types":
            filtered = [t for t in candidates if t.get("obj_type") == obj_type]
            # If seasonal mode + type filter yields nothing (e.g. Spring has no nebulae),
            # fall back to the full catalog for that type so results are never silently empty.
            if not filtered and seasonal_only:
                seen = set()
                filtered = []
                for t in self.targets.values():
                    if t["id"] not in seen and t.get("obj_type") == obj_type:
                        seen.add(t["id"])
                        filtered.append(t)
                fallback_note = f"ℹ️ No {obj_type} in seasonal list — searched full catalog.  "
            else:
                fallback_note = ""
            candidates = filtered

        # Apply catalog filter — same rule as the search suggestion popup
        # (_update_floating_suggestions): keep only targets whose catalog
        # tags overlap the user's enabled set. Untagged/unknown entries
        # carry an implicit "Other" tag, matching the popup's fallback.
        enabled_catalogs = {c for c, on in self.catalog_filter.items() if on}
        candidates = [t for t in candidates if (t.get("catalogs") or {"Other"}) & enabled_catalogs]

        if not candidates:
            return [], fallback_note

        dark_range = _dark_jd_range(lat, lon)
        results = []
        for i, t in enumerate(candidates):
            if progress_cb and i % 20 == 0:
                progress_cb(i, len(candidates))

            # Magnitude filter (applied before the expensive altitude calc)
            if mag_limit is not None:
                mag_val = t.get("surf_br") if use_surf_br else t.get("v_mag")
                if mag_val is None or mag_val > mag_limit:
                    continue

            max_alt, rise_label = _alt_rise_tonight(
                t["ra_deg"], t["dec_deg"], lat, lon, min_alt, dark_range)
            if not require_min_alt or max_alt >= min_alt:
                results.append((t, max_alt, rise_label))
                if inputs_out is not None:
                    inputs_out[t["id"]] = _tonight_inputs(
                        t["ra_deg"], t["dec_deg"], lat, lon, min_alt, dark_range)

        # Sort by altitude descending
        results.sort(key=lambda x: x[1], reverse=True)
        return results, fallback_note

    # ═══════════════════════════════════════════════════════════════════
    # FILTER CHOICES & NINA PROFILE IMPORT
    # ═══════════════════════════════════════════════════════════════════

    def _filter_mode_choices(self):
        """Return the filter_mode dropdown's current options: Mono Lum, then
        every user-managed Filter Set name (see the Filter Library panel /
        self.data["filter_sets"]), alphabetically.

        A rig no longer points at one specific filter or a generic "LRGB"
        preset — it points at a whole Filter Set (what's actually loaded in
        your filter wheel, e.g. Ha/OIII/SII/L/R/G/B all together), so
        "Add to Tonight" can fan out to every filter in it at once. Shared
        by every place that used to hardcode a filter list — the chips row,
        the equipment drawer, Explore's Rig Builder, and the Edit Rig
        dialog — so all of them always agree on what's selectable.
        """
        return ["Mono Lum"] + sorted(self.data.get("filter_sets", {}).keys())

    def _rf_for_filter_mode(self, mode):
        """Return the sky-background reduction factor for a given filter_mode value.

        Mono Lum:     1.0 (no filter wheel).
        A Filter Set: looked up in self.data["filter_sets"]. A set can mix
                      narrowband and LRGB channels in one wheel, but the app
                      only recommends ONE sub-exposure length for the whole
                      set (same simplification it already made for LRGB
                      alone) — so a set containing ANY narrowband member
                      uses that set's shared bandwidth (rf = 348 / nm; a
                      real astro session mixing NB and broadband usually
                      sizes subs for the narrowband requirement anyway,
                      since broadband tolerates shorter subs but narrowband
                      doesn't). A pure-LRGB set uses the flat 3.0 broadband
                      factor.
        Legacy:       a pre-Filter-Set bandwidth-only string (e.g.
                      "NB (7nm)") or a bare "LRGB" from before Filter Sets
                      existed still resolves, so old rigs/plan entries keep
                      working without a forced migration.
        Unknown:      falls back to 1.0 (no suppression)
        """
        if mode == "Mono Lum" or mode == "None (Luminance)":
            return 1.0
        fs = self.data.get("filter_sets", {}).get(mode)
        if fs:
            members = fs.get("members", [])
            has_nb = any(m.get("type") == "narrowband" for m in members)
            if has_nb and fs.get("bandwidth_nm"):
                return 348.0 / max(float(fs["bandwidth_nm"]), 0.1)
            if members:
                return 3.0   # pure-LRGB set
        if mode == "LRGB":
            return 3.0
        m = re.search(r'(\d+(?:\.\d+)?)\s*nm', mode, re.IGNORECASE)
        if m:
            nm = float(m.group(1))
            return 348.0 / max(nm, 0.1)
        return 1.0

    # Canonical narrowband filter names (upper-case for case-insensitive matching)
    _NARROWBAND_NAMES = {"HA", "H-A", "HALPHA", "H-ALPHA",
                         "O3", "OIII", "O-III",
                         "S2", "SII", "S-II",
                         "HB", "H-B", "HBETA", "H-BETA"}

    @staticmethod
    def _is_narrowband(name):
        """Return True if the filter name looks like a narrowband filter."""
        return name.strip().upper() in AstroApp._NARROWBAND_NAMES

    def _import_nina_profile(self):
        """Open a NINA .profile file, extract the filter wheel definitions and
        the configured telescope, then present a unified diff confirmation
        dialog before persisting either.

        The scope is read from ``<TelescopeSettings>``.  NINA does not store
        aperture, so we compute it from ``FocalLength / FocalRatio``.  If the
        scope name is blank or either numeric value is zero/missing we treat
        the profile as having no scope configured and skip it silently — only
        the filters are imported in that case.
        """

        # ── 1. File picker ────────────────────────────────────────────────────
        default_dir = ""
        if platform.system() == "Windows":
            local_app_data = os.getenv("LOCALAPPDATA", "")
            nina_dir = os.path.join(local_app_data, "NINA", "profiles")
            if os.path.isdir(nina_dir):
                default_dir = nina_dir

        path = filedialog.askopenfilename(
            title="Select NINA Profile",
            initialdir=default_dir or None,
            filetypes=[("NINA Profile", "*.profile"), ("All files", "*.*")]
        )
        if not path:
            return

        # ── 2. Read file ──────────────────────────────────────────────────────
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read()
        except OSError as exc:
            messagebox.showerror("Read Error", f"Could not read profile file.\n\n{exc}")
            return


        # ── 3. Parse FilterWheelSettings → filter names ──────────────────────
        fw_match = re.search(
            r'<FilterWheelSettings\b.*?</FilterWheelSettings>', content, re.DOTALL
        )
        search_text = fw_match.group() if fw_match else content
        filters = re.findall(r'<a:_name>(.*?)</a:_name>', search_text)

        # ── 4. Parse TelescopeSettings → scope_info | None ───────────────────
        # NINA always emits the <TelescopeSettings> block even when no scope
        # is configured.  We treat a blank Name or non-positive FL/FR as "no
        # scope" and skip it — only filters get imported in that case.
        scope_info = None
        ts_match = re.search(
            r'<TelescopeSettings\b.*?</TelescopeSettings>', content, re.DOTALL
        )
        if ts_match:
            ts = ts_match.group()
            name_m = re.search(r'<Name>([^<]*)</Name>', ts)
            fl_m   = re.search(r'<FocalLength>([^<]*)</FocalLength>', ts)
            fr_m   = re.search(r'<FocalRatio>([^<]*)</FocalRatio>', ts)
            nm = name_m.group(1).strip() if name_m else ""
            try:
                fl = float(fl_m.group(1)) if fl_m and fl_m.group(1).strip() else 0.0
            except (ValueError, TypeError):
                fl = 0.0
            try:
                fr = float(fr_m.group(1)) if fr_m and fr_m.group(1).strip() else 0.0
            except (ValueError, TypeError):
                fr = 0.0
            if nm and fl > 0 and fr > 0:
                scope_info = {
                    "name":          nm,
                    "focal_length":  fl,    # mm
                    "focal_ratio":   fr,
                    "aperture":      fl / fr,   # mm — derived
                }

        if not filters and scope_info is None:
            messagebox.showinfo(
                "Nothing to Import",
                "No filter definitions or telescope settings were found in "
                "the selected profile.\n\n"
                "Make sure the file is a valid NINA .profile."
            )
            return

        # ── 5. Bandwidth prompt for narrowband filters ───────────────────────
        nb_filters    = [f for f in filters if self._is_narrowband(f)]
        chosen_bw     = None

        if nb_filters:
            bw_dlg = tk.Toplevel(self.root)
            bw_dlg.title("Narrowband Filter Bandwidth")
            bw_dlg.resizable(False, False)
            bw_dlg.grab_set()

            nb_list = ", ".join(nb_filters)
            ttk.Label(bw_dlg,
                      text="Narrowband filter(s) detected:",
                      font=("Helvetica", 11, "bold")).pack(padx=24, pady=(18, 2))
            ttk.Label(bw_dlg,
                      text=nb_list,
                      font=("Helvetica", 11), foreground="#7eb8d4").pack(padx=24, pady=(0, 10))
            ttk.Label(bw_dlg,
                      text="What is the filter bandwidth (nm)?",
                      font=("Helvetica", 11)).pack(padx=24, pady=(0, 6))

            bw_var = tk.StringVar(value="7")
            bw_combo = ttk.Combobox(bw_dlg, textvariable=bw_var,
                                    values=["3", "5", "7", "10", "12", "15"],
                                    width=8, state="normal")
            bw_combo.pack(padx=24, pady=(0, 4))

            hint = ttk.Label(bw_dlg,
                             text="Common values: 3 nm (ultra-narrow), 7 nm (standard), 12 nm (wide)",
                             font=("Helvetica", 9), foreground="#aaaaaa")
            hint.pack(padx=24, pady=(0, 12))

            _bw_result = [None]

            def _bw_ok():
                raw = bw_var.get().strip()
                try:
                    val = float(raw)
                    if val <= 0:
                        raise ValueError
                except ValueError:
                    messagebox.showerror("Invalid", "Please enter a positive number.", parent=bw_dlg)
                    return
                _bw_result[0] = raw
                bw_dlg.destroy()

            def _bw_cancel():
                bw_dlg.destroy()

            bw_btn_row = ttk.Frame(bw_dlg)
            bw_btn_row.pack(pady=(0, 18))
            ttk.Button(bw_btn_row, text="OK",     command=_bw_ok).pack(side="left", padx=6)
            ttk.Button(bw_btn_row, text="Cancel", command=_bw_cancel).pack(side="left", padx=6)
            bw_dlg.bind("<Return>", lambda e: _bw_ok())
            bw_dlg.bind("<Escape>", lambda e: _bw_cancel())
            self._theme_popup(bw_dlg)

            bw_dlg.wait_window()

            if _bw_result[0] is None:
                return  # user canceled bandwidth prompt → abort entire import

            chosen_bw = _bw_result[0]

        # ── 6. Build display labels for narrowband filters ───────────────────
        def _fmt_bw(val):
            try:
                return str(int(float(val))) if float(val) == int(float(val)) else val
            except Exception:
                return val

        bw_display = _fmt_bw(chosen_bw) if chosen_bw else None

        # ── 7. Compute scope diff state (NEW / UPDATE / MATCH) ───────────────
        # Used by the dialog row + the success summary at the end.  MATCH means
        # the profile's scope is byte-for-byte identical to what we already
        # have in inventory — we still display it (so the user sees the import
        # was processed) but in muted gray, and the badge says EXISTS.
        scope_state = None
        scope_prev  = None
        if scope_info is not None:
            existing = self.data.get("scopes", {}).get(scope_info["name"])
            if existing is None:
                scope_state = "NEW"
            else:
                ex_ap = existing.get("aperture")
                ex_fl = existing.get("native_fl")
                ex_fr = existing.get("native_f_ratio")
                identical = (
                    ex_ap is not None and abs(ex_ap - scope_info["aperture"])    < 0.01 and
                    ex_fl is not None and abs(ex_fl - scope_info["focal_length"]) < 0.01 and
                    ex_fr is not None and abs(ex_fr - scope_info["focal_ratio"])  < 0.01
                )
                scope_state = "MATCH" if identical else "UPDATE"
                if scope_state == "UPDATE":
                    scope_prev = {"aperture": ex_ap, "native_fl": ex_fl,
                                  "native_f_ratio": ex_fr}

        # ── 7b. Compute per-filter diff state (NEW / UPDATE / MATCH) ─────────
        # Compares each incoming filter against the existing nina_filters
        # block.  MATCH = same name (and, for narrowband, same bandwidth) is
        # already in inventory.  UPDATE = narrowband filter name is already
        # in inventory but the bandwidth differs — we show the old bandwidth
        # inline on the row.  NEW = filter wasn't in inventory before.
        existing_nf       = self.data.get("nina_filters", {}) or {}
        existing_lrgb_set = set(existing_nf.get("lrgb")       or [])
        existing_nb_set   = set(existing_nf.get("narrowband") or [])
        existing_bw       = existing_nf.get("bandwidth_nm")

        def _bw_match(a, b):
            """Compare two bandwidths tolerantly (handles None and float dust)."""
            if a is None or b is None:
                return False
            try:
                return abs(float(a) - float(b)) < 0.01
            except (ValueError, TypeError):
                return False

        new_bw_val = float(chosen_bw) if chosen_bw is not None else None

        def _filter_state(name, is_nb):
            if is_nb:
                if name in existing_nb_set:
                    return "MATCH" if _bw_match(new_bw_val, existing_bw) else "UPDATE"
                return "NEW"
            return "MATCH" if name in existing_lrgb_set else "NEW"

        def _fmt_bw_simple(val):
            """Format a bandwidth float as '5' or '7.5' (no trailing .0)."""
            try:
                v = float(val)
                return str(int(v)) if v == int(v) else f"{v:g}"
            except (ValueError, TypeError):
                return str(val)

        # ── 8. Build the unified diff dialog ─────────────────────────────────
        # Palette (matches the rest of the app in day mode; falls back to the
        # night-mode red theme via the manual-color path below).
        if self.night_mode:
            DLG_BG     = "#1a0000"
            LIST_BG    = "#0d0000"
            HEAD_FG    = "#ff7878"
            BODY_FG    = "#ffb0b0"
            MUTED_FG   = "#a06060"
            SEP_COL    = "#3a0000"
            NB_FG      = "#ffa060"
            SCOPE_FG   = "#ff8080"
        else:
            DLG_BG     = "#1e2d3e"
            LIST_BG    = "#131f2e"
            HEAD_FG    = "#ffffff"
            BODY_FG    = "#e2e8f0"
            MUTED_FG   = "#94a3b8"
            SEP_COL    = "#2e4a63"
            NB_FG      = "#f0c060"
            SCOPE_FG   = "#7eb8d4"

        # State-badge colors — same in both modes; readable on the row bg
        BADGE = {
            "NEW":    ("#4ade80", "#062e1a"),
            "UPDATE": ("#fbbf24", "#3a2a08"),
            "MATCH":  ("#94a3b8", "#202833"),
        }

        dlg = tk.Toplevel(self.root)
        dlg.title("NINA Profile Import")
        dlg.configure(bg=DLG_BG)
        dlg.resizable(False, False)
        dlg.grab_set()

        body = tk.Frame(dlg, bg=DLG_BG)
        body.pack(padx=18, pady=14, fill="both", expand=True)

        # Header row — title + item count
        item_total = (1 if scope_info else 0) + len(filters)
        head = tk.Frame(body, bg=DLG_BG)
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text="NINA Profile Import", bg=DLG_BG, fg=HEAD_FG,
                 font=("Helvetica", 13, "bold")).pack(side="left")
        tk.Label(head, text=f"{item_total} item{'s' if item_total != 1 else ''}",
                 bg=DLG_BG, fg=MUTED_FG,
                 font=("Helvetica", 9)).pack(side="right")

        # List container (no ttk — we need exact bg control for the rows)
        list_outer = tk.Frame(body, bg=LIST_BG, padx=6, pady=4)
        list_outer.pack(fill="both", expand=True)

        def _add_row(icon, icon_color, name_text, detail_text, badge,
                     name_color=None, detail_color=None, is_last=False):
            """Build a single row inside list_outer."""
            row = tk.Frame(list_outer, bg=LIST_BG)
            row.pack(fill="x", pady=(2, 2))

            # icon column (fixed width)
            tk.Label(row, text=icon, bg=LIST_BG, fg=icon_color,
                     width=2, font=("Helvetica", 11, "bold")).pack(side="left", padx=(2, 6))

            # badge column (fixed) — packed BEFORE the expanding text column
            # so it gets its full width before the text column claims the rest
            if badge:
                fg, bg = BADGE.get(badge, BADGE["NEW"])
                tk.Label(row, text=f" {badge} ", bg=bg, fg=fg,
                         font=("Helvetica", 8, "bold"),
                         padx=4, pady=1).pack(side="right", padx=(6, 4))

            # name + detail column (expanding)
            text_col = tk.Frame(row, bg=LIST_BG)
            text_col.pack(side="left", fill="x", expand=True)
            tk.Label(text_col, text=name_text, bg=LIST_BG,
                     fg=name_color or BODY_FG,
                     font=("Helvetica", 11), anchor="w").pack(anchor="w", fill="x")
            if detail_text:
                tk.Label(text_col, text=detail_text, bg=LIST_BG,
                         fg=detail_color or MUTED_FG,
                         font=("Helvetica", 9), anchor="w").pack(anchor="w", fill="x")

            # row separator (skip after the last row)
            if not is_last:
                tk.Frame(list_outer, bg=SEP_COL, height=1).pack(fill="x")

        # Build row list — scope first, then filters
        rows_total = (1 if scope_info else 0) + len(filters)
        rows_drawn = 0

        if scope_info is not None:
            rows_drawn += 1
            ap = scope_info["aperture"]
            fl = scope_info["focal_length"]
            fr = scope_info["focal_ratio"]
            detail = f"{ap:.0f} mm aperture · {fl:.0f} mm FL · f/{fr:.1f}"
            if scope_state == "UPDATE" and scope_prev:
                detail += (f"   (was {scope_prev['aperture']:.0f} mm · "
                           f"{scope_prev['native_fl']:.0f} mm · "
                           f"f/{scope_prev['native_f_ratio']:.1f})")
            _add_row(
                icon="🔭", icon_color=SCOPE_FG,
                name_text=scope_info["name"],
                detail_text=detail,
                badge=scope_state,
                name_color=HEAD_FG,
                is_last=(rows_drawn == rows_total),
            )

        for f in filters:
            rows_drawn += 1
            is_nb = self._is_narrowband(f)
            if is_nb and bw_display:
                name_text = f"{f}  ({bw_display} nm)"
            else:
                name_text = f
            f_state = _filter_state(f, is_nb)
            # On UPDATE (narrowband bandwidth change) note the previous value
            f_detail = ""
            if f_state == "UPDATE" and existing_bw is not None:
                f_detail = f"previously {_fmt_bw_simple(existing_bw)} nm"
            _add_row(
                icon=("★" if is_nb else "✦"),
                icon_color=(NB_FG if is_nb else MUTED_FG),
                name_text=name_text, detail_text=f_detail,
                badge=f_state,
                name_color=(NB_FG if is_nb else BODY_FG),
                is_last=(rows_drawn == rows_total),
            )

        # Profile filename footer
        tk.Label(body, text="Profile: " + os.path.basename(path),
                 bg=DLG_BG, fg=MUTED_FG,
                 font=("Helvetica", 9)).pack(anchor="w", pady=(8, 0))

        # Optional informational line if a scope was found but is identical
        # to what's already in inventory (so the user understands the no-op).
        if scope_state == "MATCH":
            tk.Label(body,
                     text="Scope already in inventory — no change needed.",
                     bg=DLG_BG, fg=MUTED_FG,
                     font=("Helvetica", 9, "italic")).pack(anchor="w", pady=(2, 0))

        # ── classify the raw filter names into lrgb / narrowband buckets ─────
        lrgb_names = [f for f in filters if not self._is_narrowband(f)]
        nb_names   = [f for f in filters if self._is_narrowband(f)]

        def _do_import():
            # 1) Persist the scope first (if any) so the inventory refresh below
            #    picks it up.  We do NOT touch the active scope selection —
            #    the user keeps whatever was selected before the import.
            scope_written = False
            if scope_info is not None and scope_state in ("NEW", "UPDATE"):
                self.data.setdefault("scopes", {})[scope_info["name"]] = {
                    "aperture":       scope_info["aperture"],
                    "native_fl":      scope_info["focal_length"],
                    "native_f_ratio": scope_info["focal_ratio"],
                }
                scope_written = True

            # 2) Persist filters.  Always overwrites the previous nina_filters
            #    block — that's the historical behavior.  We also stash a
            #    scope summary inside the same block so the Settings status
            #    label can report it without a separate JSON section.
            scope_breadcrumb = None
            if scope_info is not None:
                scope_breadcrumb = {
                    "name":         scope_info["name"],
                    "aperture":     scope_info["aperture"],
                    "focal_length": scope_info["focal_length"],
                    "focal_ratio":  scope_info["focal_ratio"],
                }

            if filters:
                self.data["nina_filters"] = {
                    "lrgb":          lrgb_names  or None,
                    "narrowband":    nb_names    or None,
                    "bandwidth_nm":  float(chosen_bw) if chosen_bw is not None else None,
                    "imported_date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "scope":         scope_breadcrumb,
                }
            elif scope_breadcrumb is not None:
                # No filters in profile but we still want the scope reported
                # in the Settings status — merge into whatever's there now.
                nf = self.data.setdefault("nina_filters", {})
                nf["scope"]         = scope_breadcrumb
                nf["imported_date"] = datetime.now().strftime("%Y-%m-%d %H:%M")

            # 2b) Merge into the Filter Library (self.data["filter_sets"]) —
            # NINA exports a whole filter wheel in one profile, which maps
            # naturally onto one Filter Set. Named after the imported scope
            # when there is one (a wheel is normally tied to a specific
            # rig/scope), else a generic fallback name. Unlike nina_filters
            # above (a snapshot of the LAST import, wholly overwritten each
            # time), this only ADDS the names this import found — members
            # already in the set from elsewhere are left alone — and
            # refreshes the set's one shared bandwidth for its narrowband
            # members (all NB filters in a set share one bandwidth).
            if lrgb_names or nb_names:
                set_name = scope_info["name"] if scope_info is not None else "Imported Filters"
                filter_sets = self.data.setdefault("filter_sets", {})
                fs = filter_sets.setdefault(set_name, {"bandwidth_nm": None, "members": []})
                existing_member_names = {m["name"] for m in fs["members"]}
                for _name in lrgb_names:
                    if _name not in existing_member_names:
                        fs["members"].append({"name": _name, "type": "lrgb"})
                        existing_member_names.add(_name)
                for _name in nb_names:
                    if _name not in existing_member_names:
                        fs["members"].append({"name": _name, "type": "narrowband"})
                        existing_member_names.add(_name)
                if chosen_bw is not None:
                    fs["bandwidth_nm"] = float(chosen_bw)

            self._persist_data()

            # 3) Refresh UI — inventory tables pick up the new scope, dropdowns
            #    pick up the new filter bandwidth entry.
            self.refresh_inventory_tables()
            self.refresh_dropdowns()

            # We do NOT touch the active filter selection here — same rule as
            # the scope above. A NINA import is often run just to refresh
            # scope data, so it must never swap the live filter chip out
            # from under the active rig. Imported filters land in the Filter
            # Library, where the user can build a Filter Set from them.

            # Update the settings panel status label
            self._update_nina_profile_status()

            dlg.destroy()

            # Build the success summary
            parts = []
            if scope_written:
                verb = "Updated" if scope_state == "UPDATE" else "Added"
                parts.append(
                    f"{verb} scope: {scope_info['name']} "
                    f"({scope_info['aperture']:.0f} mm · "
                    f"{scope_info['focal_length']:.0f} mm FL · "
                    f"f/{scope_info['focal_ratio']:.1f})"
                )
            elif scope_info is not None and scope_state == "MATCH":
                parts.append(f"Scope unchanged: {scope_info['name']}")
            if lrgb_names:
                parts.append(f"LRGB filters: {', '.join(lrgb_names)}")
            if nb_names:
                bw_note = f" @ {bw_display} nm" if bw_display else ""
                parts.append(f"Narrowband filters: {', '.join(nb_names)}{bw_note}")

            messagebox.showinfo(
                "Profile Imported",
                "Import complete.\n\n" + "\n\n".join(parts)
            )

        # Action buttons — right-aligned
        btn_row = tk.Frame(body, bg=DLG_BG)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Import all", command=_do_import).pack(side="right")
        dlg.bind("<Return>", lambda e: _do_import())
        dlg.bind("<Escape>", lambda e: dlg.destroy())

    # ═══════════════════════════════════════════════════════════════════
    # FILTER ROW VISIBILITY
    # ═══════════════════════════════════════════════════════════════════
    def toggle_filter_visibility(self, *args):
        """Show the equipment drawer's Filter row only for mono cameras
        (if the drawer happens to be open)."""
        c = self.data["cameras"].get(self.camera_choice.get())
        show = bool(c and not c.get("is_color", True))

        drawer_row = getattr(self, "_drawer_filter_row", None)
        if drawer_row is not None and drawer_row.winfo_exists():
            if show:
                drawer_row.pack(fill="x", pady=(0, 6))
            else:
                drawer_row.pack_forget()

    # ═══════════════════════════════════════════════════════════════════
    # RIG PRESETS — named snapshots of the equipment chip combination
    # ═══════════════════════════════════════════════════════════════════

    def _camera_is_color(self, name):
        """Return True if the given camera name is a color sensor (default True if unknown).

        A camera missing from inventory is treated as color — this matches the
        ``cam.get('is_color', True)`` default used elsewhere and safely suppresses
        the filter field for rigs whose camera has been deleted.
        """
        cam = self.data.get("cameras", {}).get(name, {})
        return cam.get("is_color", True)

    def _current_rig_snapshot(self):
        """Capture current equipment-chip values as a rig-state dict (no name).

        The filter field is only populated when the current camera is mono,
        since the filter dropdown is hidden for color cameras and the retained
        StringVar value would otherwise be a stale leftover.
        """
        cam_name = self.camera_choice.get()
        is_mono  = not self._camera_is_color(cam_name)
        return {
            "scope":     self.scope_choice.get(),
            "reduction": self.reduction_factor.get(),
            "camera":    cam_name,
            "filter":    self.filter_mode.get() if is_mono else "",
        }

    def _chips_match_rig(self, rig):
        """Return True if current chip values match every key in the rig snapshot."""
        snap = self._current_rig_snapshot()
        keys = ("scope", "reduction", "camera") + (
            () if self._camera_is_color(snap["camera"]) else ("filter",))
        for key in keys:
            if snap.get(key) != rig.get(key):
                return False
        return True

    def _find_rig(self, name):
        """Return the rig dict with the given name (ignoring case and extra
        spaces, exact match preferred), or None if not found."""
        rigs = self.data.get("settings", {}).get("rigs", [])
        for rig in rigs:
            if rig.get("name") == name:
                return rig
        want = _name_key(name)
        for rig in rigs:
            if _name_key(rig.get("name")) == want:
                return rig
        return None

    def _refresh_rig_dropdown(self):
        """Repopulate the rig dropdown values from saved rigs and refresh the indicator."""
        rigs = self.data.get("settings", {}).get("rigs", [])
        names = [r.get("name", "") for r in rigs if r.get("name")]
        self._rig_names = names
        # Explore's saved-rig quick-add mirrors the same list
        if hasattr(self, "_explore_rig_pick"):
            self._explore_rig_pick["values"] = names
        # Equipment tab's inline Rig Library mirrors the same list
        if hasattr(self, "_equip_rig_refresh"):
            self._equip_rig_refresh(preserve_name=self.data.get("settings", {}).get("active_rig", ""))
        self._update_rig_indicator()
        # Explore cards flip between TRIAL and named-rig looks as rigs change
        if getattr(self, "_explore_rigs", None):
            self._explore_refresh_cards()

    def _update_rig_indicator(self):
        """Set the rig dropdown display text based on whether chips match the active rig.

        Shows the rig's name when chips are a clean match, 'Custom…' when chips
        diverge, and empty string when no rig is active or it no longer exists.
        No-op while ``_applying_rig`` is True so rig-selection doesn't fight itself.
        """
        if getattr(self, "_applying_rig", False):
            return
        if not hasattr(self, "rig_choice"):
            return   # Called before the equipment state was created
        active_name = self.data.get("settings", {}).get("active_rig", "")
        if not active_name:
            self.rig_choice.set("")
            return
        rig = self._find_rig(active_name)
        if rig is None:
            # Active rig was deleted or gear file is stale — clear the reference
            self.rig_choice.set("")
            return
        if self._chips_match_rig(rig):
            self.rig_choice.set(active_name)
        else:
            self.rig_choice.set("Custom…")

    def _on_rig_selected(self, event=None):
        """Dropdown selection changed — apply the picked rig's snapshot to the chips."""
        name = self.rig_choice.get()
        if not name or name == "Custom…":
            return
        rig = self._find_rig(name)
        if rig is None:
            return
        self._apply_rig(rig)

    def _apply_rig(self, rig):
        """Apply a rig snapshot to the equipment chips and mark it as active.

        Only applies values still valid against the current inventory (so a
        deleted scope/camera in the rig doesn't corrupt the chip state).
        """
        self._applying_rig = True
        try:
            if rig.get("scope") in self.data.get("scopes", {}):
                self.scope_choice.set(rig["scope"])
            if rig.get("camera") in self.data.get("cameras", {}):
                self.camera_choice.set(rig["camera"])
            if rig.get("reduction"):
                self.reduction_factor.set(rig["reduction"])
            if rig.get("filter") in self._filter_choices:
                self.filter_mode.set(rig["filter"])
        finally:
            self._applying_rig = False

        self.data.setdefault("settings", {})["active_rig"] = rig.get("name", "")
        self._persist_data()
        self._update_rig_indicator()

    # ── Rig identity helpers (Explore cards, sky map rig sync) ──────────

    @staticmethod
    def _red_float(red):
        """Reducer value ("0.8×", "1.0x", 0.8, None) → float, default 1.0."""
        if isinstance(red, (int, float)):
            return float(red) or 1.0
        try:
            return float(str(red or "1.0").strip().rstrip("×x")) or 1.0
        except ValueError:
            return 1.0

    @staticmethod
    def _same_reducer(row_red, red):
        """True when a plan row's reducer is ``red`` (compared numerically).
        Rows saved before reducers were stored (None) match any reducer."""
        if row_red is None or row_red == "":
            return True
        return abs(AstroApp._red_float(row_red) - AstroApp._red_float(red)) < 1e-6

    def _planned_on_chips(self, target_id):
        """True when ``target_id`` already has rows under the rig the chips
        show now — scope, camera, reducer and filter set."""
        scope, cam = self.scope_choice.get(), self.camera_choice.get()
        red, fm = self.reduction_factor.get(), self.filter_mode.get()
        return any(e["target_id"] == target_id and e.get("scope") == scope
                   and e.get("camera") == cam and e.get("filter_mode") == fm
                   and self._same_reducer(e.get("reduction"), red)
                   for e in self._plan_entries)

    @staticmethod
    def _red_str(red):
        """Reducer value → the chip's display string, e.g. 0.75 → "0.75×".

        A number maps to its entry in the reducer dropdown (0.8 → "0.80×",
        1 → "1.0×") so it never loses precision — rounding 0.75 to "0.8×"
        made a 0.75× rig unrecognizable. Other values keep two decimals.
        """
        if isinstance(red, str) and red.strip():
            return red.strip()
        v = AstroApp._red_float(red)
        for choice in REDUCTION_CHOICES:
            if abs(AstroApp._red_float(choice) - v) < 1e-6:
                return choice
        return f"{v:.2f}×"

    def _rig_matching(self, scope, camera, reduction, filt):
        """Saved rig whose scope, camera, reducer AND filter all match, else None.

        A color camera has no filter — None, "" and any leftover dropdown
        value (plan rows keep e.g. "Mono Lum") all compare as no filter — and
        the reducer compares numerically so "0.80×" and "0.8×" are the same rig.
        """
        want_red = self._red_float(reduction)
        want_f = "" if self._camera_is_color(camera or "") else (filt or "")
        for rig in self.data.get("settings", {}).get("rigs", []):
            if (rig.get("scope") == scope and rig.get("camera") == camera
                    and abs(self._red_float(rig.get("reduction")) - want_red) < 1e-6
                    and ("" if want_f == "" else (rig.get("filter") or "")) == want_f):
                return rig
        return None

    def _rig_fov(self, scope, camera, reduction):
        """(fov_w, fov_h) in degrees for a scope/camera/reducer, or None."""
        s = self.data.get("scopes", {}).get(scope)
        c = self.data.get("cameras", {}).get(camera)
        if not s or not c:
            return None
        try:
            eff_fl = float(s.get("native_fl", 1)) * self._red_float(reduction)
            sw, sh = float(c.get("sensor_w", 1)), float(c.get("sensor_h", 1))
            return (2 * math.degrees(math.atan(sw / (2 * eff_fl))),
                    2 * math.degrees(math.atan(sh / (2 * eff_fl))))
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    def _explore_rig_filter(self, r):
        """An Explore rig's filter in saved-rig terms ("" for color cameras)."""
        return "" if r.get("is_color", True) else (r.get("filter_mode") or "")

    def _explore_rig_saved(self, r):
        """Saved rig matching an Explore rig card exactly, else None."""
        return self._rig_matching(r["scope"], r["camera"], r["reduction"],
                                  self._explore_rig_filter(r))

    def _explore_rig_on_tonight(self, r):
        """True when an Explore rig card is the equipment Tonight's Plan is using."""
        if not hasattr(self, "scope_choice"):
            return False
        snap = self._current_rig_snapshot()
        return (snap["scope"] == r["scope"] and snap["camera"] == r["camera"]
                and abs(self._red_float(snap["reduction"]) - self._red_float(r["reduction"])) < 1e-6
                and (snap["filter"] or "") == self._explore_rig_filter(r))

    def _sync_rig_to_app(self, scope, camera, reduction, filt):
        """Make a setup the active equipment on Tonight's Plan.

        A saved rig is applied through _apply_rig (so the rig chip shows its
        name); an unsaved setup just sets the chips, which leaves the rig chip
        reading "Custom…". Existing plan rows keep their own equipment.
        Returns the label to show the user (rig name or "scope · camera").
        """
        saved = self._rig_matching(scope, camera, reduction, filt)
        if saved is not None:
            self._apply_rig(saved)
            return saved.get("name", "")
        if scope in self.data.get("scopes", {}):
            self.scope_choice.set(scope)
        if camera in self.data.get("cameras", {}):
            self.camera_choice.set(camera)
        self.reduction_factor.set(self._red_str(reduction))
        if filt and filt in self._filter_choices:
            self.filter_mode.set(filt)
        self._update_rig_indicator()
        return f"{scope} · {camera}"

    def _save_rig_snapshot(self, name, snap, parent=None):
        """Save (or, after confirming, overwrite) a named rig. Returns True if saved.

        Shared by Explore's "☆ Save as rig" chip and the sky map's Save as rig.
        ``parent=None`` skips the overwrite prompt and refuses duplicates
        instead (the sky map asks in its own window).
        """
        name = (name or "").strip()
        if not name or name == "Custom…":
            return False
        settings = self.data.setdefault("settings", {})
        rigs = settings.setdefault("rigs", [])
        existing = self._find_rig(name)
        if existing is not None:
            old = existing.get("name")
            if parent is None or not messagebox.askyesno(
                    "Overwrite rig?",
                    f"A rig named '{old}' already exists.\n\nOverwrite it with this setup?",
                    parent=parent):
                return False
            existing.update(snap)
            existing["name"] = name           # adopt the name as typed
            if settings.get("active_rig") == old:
                settings["active_rig"] = name
        else:
            rigs.append({"name": name, **snap})
        self._persist_data()
        self._refresh_rig_dropdown()
        return True

    def _build_rig_list_and_details(self, list_parent, details_parent, *, list_height=8, list_width=22):
        """Build a saved-rigs Listbox plus a Scope/Reducer/Camera/Filter
        details grid, wired together by a shared selection handler.

        Shared by the modal Manage Rigs dialog and the Equipment tab's inline
        Rig Library panel so both present identical widgets and behavior from
        one place, instead of two copies drifting apart. Neither widget is
        packed/gridded here — the caller places them (list_parent and
        details_parent may be the same frame, as in the inline panel, or two
        different frames side by side, as in the dialog). Returns
        ``(listbox, details, name_list, detail_labels, refresh_list)`` — call
        ``refresh_list()`` whenever the underlying rig data changes, and
        ``refresh_list(preserve_name=...)`` to keep a given rig selected
        across the rebuild.
        """
        lb = tk.Listbox(list_parent, height=list_height, width=list_width,
                        font=("Helvetica", 11),
                        bg="#1e2d3e", fg="#ffffff",
                        selectbackground="#1e3a5f", selectforeground="#aaddff",
                        relief="flat", borderwidth=1,
                        exportselection=False, activestyle="none")

        name_list = []   # parallel index → rig name (for reliable lookup)

        details = tk.Frame(details_parent, bg="#0e1a28")
        detail_labels = {}
        for i, k in enumerate(["Scope", "Reducer", "Camera", "Filter"]):
            tk.Label(details, text=f"{k}:", bg="#0e1a28", fg="#8a94a3",
                     font=("Helvetica", 10), anchor="w", width=8
                     ).grid(row=i, column=0, sticky="w", padx=(10, 4), pady=3)
            lbl = tk.Label(details, text="—", bg="#0e1a28", fg="#cfd4dc",
                           font=("Helvetica", 10), anchor="w")
            lbl.grid(row=i, column=1, sticky="w", padx=(0, 10), pady=3)
            detail_labels[k.lower()] = lbl

        def _on_select(event=None):
            sel = lb.curselection()
            if not sel or sel[0] >= len(name_list):
                for lbl in detail_labels.values():
                    lbl.configure(text="—")
                return
            rig = self._find_rig(name_list[sel[0]])
            if rig is None:
                return
            detail_labels["scope"].configure(text=rig.get("scope")     or "(none)")
            detail_labels["reducer"].configure(text=rig.get("reduction") or "1.0×")
            detail_labels["camera"].configure(text=rig.get("camera")    or "(none)")
            # Filter only applies to mono cameras; show em-dash for color rigs
            rig_cam = rig.get("camera", "")
            if rig_cam and self._camera_is_color(rig_cam):
                detail_labels["filter"].configure(text="— (color sensor)")
            else:
                filt_val = rig.get("filter") or ""
                fs = self.data.get("filter_sets", {}).get(filt_val)
                if fs:
                    n = len(fs.get("members", []))
                    detail_labels["filter"].configure(
                        text=f"{filt_val}  ({n} filter{'s' if n != 1 else ''})")
                else:
                    detail_labels["filter"].configure(text=filt_val or "(none)")

        def _refresh_list(preserve_name=None):
            rigs = self.data.get("settings", {}).get("rigs", [])
            active = self.data.get("settings", {}).get("active_rig", "")
            lb.delete(0, tk.END)
            name_list.clear()
            for r in rigs:
                name = r.get("name", "")
                if not name:
                    continue
                prefix = "★ " if name == active else "   "
                lb.insert(tk.END, f"{prefix}{name}")
                name_list.append(name)
            # Restore selection to the requested rig if still present
            if preserve_name and preserve_name in name_list:
                idx = name_list.index(preserve_name)
                lb.selection_set(idx)
                lb.see(idx)
            elif name_list:
                lb.selection_set(0)
            _on_select()

        lb.bind("<<ListboxSelect>>", _on_select)
        return lb, details, name_list, detail_labels, _refresh_list

    def _rig_manager_rename(self, name_list, lb, refresh_list, parent):
        """Rename the rig currently selected in ``lb``.

        Shared by the Manage Rigs dialog and the Equipment tab's inline Rig
        Library — ``parent`` is whichever window should own the rename
        prompt's modal grab (the dialog itself, or ``self.root`` for the
        inline panel).
        """
        sel = lb.curselection()
        if not sel or sel[0] >= len(name_list):
            return
        name = name_list[sel[0]]
        rig = self._find_rig(name)
        if not rig:
            return
        new_name = simpledialog.askstring("Rename Rig",
                                           f"Rename '{name}' to:",
                                           parent=parent, initialvalue=name)
        if new_name is None:
            return
        new_name = new_name.strip()
        if not new_name or new_name == name:
            return
        if new_name == "Custom…":
            messagebox.showerror("Reserved name",
                                 "\"Custom…\" is a reserved label.", parent=parent)
            return
        found = self._find_rig(new_name)
        if found is not None and found is not rig:
            messagebox.showerror("Name exists",
                                 f"A rig named '{found.get('name')}' already exists.",
                                 parent=parent)
            return
        rig["name"] = new_name
        settings = self.data.setdefault("settings", {})
        if settings.get("active_rig") == name:
            settings["active_rig"] = new_name
        self._persist_data()
        refresh_list(preserve_name=new_name)
        self._refresh_rig_dropdown()

    def _rig_manager_update(self, name_list, lb, refresh_list, parent):
        """Overwrite the rig selected in ``lb`` with the current chip values.

        Shared by the Manage Rigs dialog and the Equipment tab's inline Rig
        Library — see :meth:`_rig_manager_rename` for the ``parent`` argument.
        """
        sel = lb.curselection()
        if not sel or sel[0] >= len(name_list):
            return
        name = name_list[sel[0]]
        rig = self._find_rig(name)
        if not rig:
            return
        if not messagebox.askyesno("Update Rig",
                                    f"Overwrite '{name}' with the current equipment settings?\n\n"
                                    "This replaces the saved snapshot with the equipment "
                                    "currently selected.",
                                    parent=parent):
            return
        rig.update(self._current_rig_snapshot())
        # Rig now matches current chips → make it active
        self.data.setdefault("settings", {})["active_rig"] = name
        self._persist_data()
        refresh_list(preserve_name=name)
        self._refresh_rig_dropdown()
        self._show_toast(f"Updated rig: {name}")

    def _rig_manager_delete(self, name_list, lb, refresh_list, parent):
        """Delete the rig selected in ``lb`` after confirmation.

        Shared by the Manage Rigs dialog and the Equipment tab's inline Rig
        Library — see :meth:`_rig_manager_rename` for the ``parent`` argument.
        """
        sel = lb.curselection()
        if not sel or sel[0] >= len(name_list):
            return
        name = name_list[sel[0]]
        if not messagebox.askyesno("Delete Rig",
                                    f"Delete the rig '{name}'?\n\nThis cannot be undone.",
                                    parent=parent):
            return
        settings = self.data.setdefault("settings", {})
        rigs = settings.setdefault("rigs", [])
        rigs[:] = [r for r in rigs if r.get("name") != name]
        if settings.get("active_rig") == name:
            settings["active_rig"] = ""
        self._persist_data()
        refresh_list()
        self._refresh_rig_dropdown()
        self._show_toast(f"Deleted rig: {name}")

    def _rig_manager_edit(self, name_list, lb, refresh_list, parent):
        """Open a direct editor for the rig selected in ``lb``.

        Unlike :meth:`_rig_manager_update` (which overwrites the rig with
        whatever the live equipment chips currently hold — fine when those
        chips are right there in the same drawer, confusing on the
        Equipment tab where they aren't visible at all), this edits the
        rig's own stored scope/reducer/camera/filter values directly
        and only writes anything on an explicit Save.
        """
        sel = lb.curselection()
        if not sel or sel[0] >= len(name_list):
            return
        name = name_list[sel[0]]
        if not self._find_rig(name):
            return
        self._open_edit_rig_dialog(name, refresh_list, parent)

    def _open_edit_rig_dialog(self, name, refresh_list, parent):
        """Modal add/edit dialog for one saved rig's name/scope/reducer/camera/filter.

        ``name=None`` opens a blank "New Rig" form; otherwise pre-fills from
        that rig's own saved snapshot — never from the live equipment chips
        (self.scope_choice etc.), which the Plan tab's equipment drawer
        edits and which may not reflect this rig, so adding or editing a
        rig here shouldn't depend on their current state. The Name field is
        editable in BOTH modes — renaming is just "change the Name field and
        Save" here, no separate Rename button (Jerry: "move the rename
        function into the edit function ... remove the 'rename' button").
        Nothing is written until Save is clicked. Mirrors
        :meth:`_open_edit_filter_dialog`'s same add/edit-in-one-dialog shape.
        """
        is_new = name is None
        rig = None if is_new else self._find_rig(name)
        if not is_new and rig is None:
            return

        dlg = tk.Toplevel(parent)
        dlg.title("New Rig" if is_new else f"Edit Rig — {name}")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        ttk.Label(dlg, text=("New rig:" if is_new else f"Edit “{name}”:"),
                  font=("Helvetica", 11, "bold")).pack(padx=20, pady=(14, 10), anchor="w")

        form = ttk.Frame(dlg)
        form.pack(padx=20, pady=(0, 4), fill="x")

        _filter_values = self._filter_mode_choices()

        name_var = tk.StringVar(value="" if is_new else name)
        ttk.Label(form, text="Name:").grid(row=0, column=0, sticky="e", padx=(0, 8), pady=4)
        name_entry = ttk.Entry(form, textvariable=name_var, width=24)
        name_entry.grid(row=0, column=1, sticky="w", pady=4)
        next_row = 1

        scope_var  = tk.StringVar(value=rig.get("scope", "")     if rig else "")
        reduc_var  = tk.StringVar(value=(rig.get("reduction") if rig else None) or "1.0×")
        camera_var = tk.StringVar(value=rig.get("camera", "")    if rig else "")
        filter_var = tk.StringVar(value=(rig.get("filter") if rig else None) or "Mono Lum")

        rows = [
            ("Scope:",   scope_var,  sorted(self.data.get("scopes", {}).keys())),
            ("Reducer:", reduc_var,  REDUCTION_CHOICES),
            ("Camera:",  camera_var, sorted(self.data.get("cameras", {}).keys())),
        ]
        for i, (label, var, values) in enumerate(rows):
            r = next_row + i
            ttk.Label(form, text=label).grid(row=r, column=0, sticky="e", padx=(0, 8), pady=4)
            ttk.Combobox(form, textvariable=var, values=values,
                         state="readonly", width=22).grid(row=r, column=1, sticky="w", pady=4)

        # Filter row is shown/hidden based on whether the chosen camera is
        # mono — same rule used everywhere else a rig's filter is displayed.
        filter_row_idx = next_row + len(rows)
        filter_label = ttk.Label(form, text="Filter:")
        filter_dd = ttk.Combobox(form, textvariable=filter_var, values=_filter_values,
                                  state="readonly", width=22)

        def _sync_filter_visibility(*_a):
            if camera_var.get() and not self._camera_is_color(camera_var.get()):
                filter_label.grid(row=filter_row_idx, column=0, sticky="e", padx=(0, 8), pady=4)
                filter_dd.grid(row=filter_row_idx, column=1, sticky="w", pady=4)
            else:
                filter_label.grid_forget()
                filter_dd.grid_forget()
        camera_var.trace_add("write", _sync_filter_visibility)
        _sync_filter_visibility()

        btn_row = ttk.Frame(dlg)
        btn_row.pack(padx=20, pady=(10, 14), fill="x")

        def _do_save():
            is_mono = bool(camera_var.get()) and not self._camera_is_color(camera_var.get())

            new_name = name_var.get().strip()
            if not new_name:
                messagebox.showerror("Invalid name",
                                     "Please enter a name for this rig.", parent=dlg)
                return
            if new_name == "Custom…":
                messagebox.showerror("Reserved name",
                                     "\"Custom…\" is a reserved label — please choose another name.",
                                     parent=dlg)
                return
            found = self._find_rig(new_name)
            if found is not None and found is not rig:
                messagebox.showerror("Name exists",
                                     f"A rig named '{found.get('name')}' already exists.", parent=dlg)
                return

            if is_new:
                new_rig = {
                    "name":      new_name,
                    "scope":     scope_var.get(),
                    "reduction": reduc_var.get(),
                    "camera":    camera_var.get(),
                    "filter":    filter_var.get() if is_mono else "",
                }
                self.data.setdefault("settings", {}).setdefault("rigs", []).append(new_rig)
                self._persist_data()
                if refresh_list is not None:
                    refresh_list(preserve_name=new_name)
                self._refresh_rig_dropdown()
                self._show_toast(f"Added rig: {new_name}")
            else:
                renamed = new_name != name
                settings = self.data.setdefault("settings", {})
                was_active = settings.get("active_rig", "") == name
                rig["name"]      = new_name
                rig["scope"]     = scope_var.get()
                rig["reduction"] = reduc_var.get()
                rig["camera"]    = camera_var.get()
                rig["filter"]    = filter_var.get() if is_mono else ""
                if was_active and renamed:
                    settings["active_rig"] = new_name
                self._persist_data()
                if refresh_list is not None:
                    refresh_list(preserve_name=new_name)
                self._refresh_rig_dropdown()
                # If this rig is the currently-active one, push the edit into
                # the live equipment chips too, so "active" doesn't silently
                # drift from what's actually saved.
                if was_active:
                    self._apply_rig(rig)
                self._show_toast(f"Renamed to '{new_name}' and updated" if renamed
                                  else f"Updated rig: {new_name}")
            dlg.destroy()

        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Save",   command=_do_save   ).pack(side="right")
        dlg.bind("<Return>", lambda e: _do_save())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        name_entry.focus_set()
        if is_new:
            name_entry.select_range(0, tk.END)

        self._theme_popup(dlg)

    def _open_save_rig_dialog(self):
        """Open the modal 'Save as rig' dialog to name and save the current chip combination."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Save Rig")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        ttk.Label(dlg, text="Name this rig:",
                  font=("Helvetica", 11, "bold")).pack(padx=20, pady=(14, 4), anchor="w")

        # Default the entry to the active rig name if we're overwriting a
        # clean match; otherwise blank.
        current = self.rig_choice.get()
        default_name = current if current and current != "Custom…" else ""
        name_var = tk.StringVar(value=default_name)
        name_entry = ttk.Entry(dlg, textvariable=name_var, width=34, font=("Helvetica", 11))
        name_entry.pack(padx=20, pady=(0, 12), fill="x")
        name_entry.focus_set()
        name_entry.select_range(0, tk.END)

        # Snapshot preview — shows exactly what will be saved
        ttk.Label(dlg, text="Will snapshot:",
                  font=("Helvetica", 9, "bold"),
                  foreground="#778899").pack(padx=20, pady=(2, 4), anchor="w")

        snap = self._current_rig_snapshot()
        preview = tk.Frame(dlg, bg="#0e1a28")
        preview.pack(padx=20, pady=(0, 10), fill="x")
        # Filter is blank when camera is color — display "—" to make that clear
        filter_display = snap["filter"] if snap["filter"] else "— (color sensor)"
        rows = [
            ("Scope",   snap["scope"]     or "(none)"),
            ("Reducer", snap["reduction"] or "1.0×"),
            ("Camera",  snap["camera"]    or "(none)"),
            ("Filter",  filter_display),
        ]
        for i, (k, v) in enumerate(rows):
            tk.Label(preview, text=f"{k}:", bg="#0e1a28", fg="#8a94a3",
                     font=("Helvetica", 10), anchor="w", width=9
                     ).grid(row=i, column=0, sticky="w", padx=(8, 4), pady=1)
            tk.Label(preview, text=v, bg="#0e1a28", fg="#cfd4dc",
                     font=("Helvetica", 10), anchor="w"
                     ).grid(row=i, column=1, sticky="w", padx=(0, 8), pady=1)

        btn_row = ttk.Frame(dlg)
        btn_row.pack(padx=20, pady=(6, 14), fill="x")

        def _do_save():
            name = name_var.get().strip()
            if not name:
                messagebox.showerror("Invalid name",
                                     "Please enter a name for this rig.", parent=dlg)
                return
            if name == "Custom…":
                messagebox.showerror("Reserved name",
                                     "\"Custom…\" is a reserved label — please choose another name.",
                                     parent=dlg)
                return
            existed = self._find_rig(name) is not None
            if not self._save_rig_snapshot(name, self._current_rig_snapshot(), parent=dlg):
                return          # overwrite declined
            self.data["settings"]["active_rig"] = name
            self._persist_data()
            self._refresh_rig_dropdown()
            self._show_toast(f"{'Updated' if existed else 'Saved'} rig: {name}")
            dlg.destroy()

        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Save",   command=_do_save   ).pack(side="right")
        dlg.bind("<Return>", lambda e: _do_save())
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        self._theme_popup(dlg)

    # ── Filter Library (Filter Sets) ─────────────────────────────────────────
    # Mirrors the Rig Library's list+detail-card+New/Edit/Delete pattern
    # (_build_rig_list_and_details / _rig_manager_* / _open_edit_rig_dialog
    # above) so both "always-visible libraries" on the Equipment tab look
    # and behave the same way. self.data["filter_sets"] is the single
    # source of truth (schema 8+) — a rig points at a whole Filter Set
    # (its filter wheel's contents) rather than one filter at a time; see
    # _filter_mode_choices, _rf_for_filter_mode, _get_filter_names, and
    # _split_entry_into_plan for how a set is consumed.

    def _filter_row_color(self, name, ftype):
        """Text color for a filter member's row in the Filter Library —
        the same color its badge has on the plan cards (filter_colors)."""
        return filter_colors(name, ftype)[1] or _FILTER_COLOR_DEFAULT[1]

    def _build_filter_set_list_and_details(self, list_parent, details_parent, *, list_height=7, list_width=20):
        """Build a Filter Set Listbox plus a Name/Bandwidth/Members details
        grid, wired together by a shared selection handler — the Filter
        Library counterpart of :meth:`_build_rig_list_and_details`.

        Each row is one whole Filter Set (e.g. "Wheel A  (7)"), not one
        individual filter — a set is what a rig actually points at now, and
        its member filters (name + narrowband/LRGB type) are added/removed
        from inside the Set's own New/Edit dialog, not managed as a
        separate top-level list.

        Returns ``(listbox, details, name_list, detail_labels, refresh_list)``.
        """
        lb = tk.Listbox(list_parent, height=list_height, width=list_width,
                        font=("Helvetica", 11),
                        bg="#1e2d3e", fg="#ffffff",
                        selectbackground="#1e3a5f", selectforeground="#aaddff",
                        relief="flat", borderwidth=1,
                        exportselection=False, activestyle="none")

        name_list = []   # parallel index → set name, or None for the empty-state row

        details = tk.Frame(details_parent, bg="#0e1a28")
        detail_labels = {}
        for i, k in enumerate(["Name", "Bandwidth", "Members"]):
            tk.Label(details, text=f"{k}:", bg="#0e1a28", fg="#8a94a3",
                     font=("Helvetica", 10), anchor="w", width=8
                     ).grid(row=i, column=0, sticky="nw", padx=(10, 4), pady=3)
            lbl = tk.Label(details, text="—", bg="#0e1a28", fg="#cfd4dc",
                           font=("Helvetica", 10), anchor="w", justify="left", wraplength=170)
            lbl.grid(row=i, column=1, sticky="w", padx=(0, 10), pady=3)
            detail_labels[k.lower()] = lbl

        def _on_select(event=None):
            sel = lb.curselection()
            if not sel or sel[0] >= len(name_list) or name_list[sel[0]] is None:
                for lbl in detail_labels.values():
                    lbl.configure(text="—")
                return
            name = name_list[sel[0]]
            fs = self.data.get("filter_sets", {}).get(name)
            if fs is None:
                return
            members = fs.get("members", [])
            has_nb = any(m.get("type") == "narrowband" for m in members)
            bw = fs.get("bandwidth_nm")
            detail_labels["name"].configure(text=name)
            detail_labels["bandwidth"].configure(text=f"{bw:g} nm" if (has_nb and bw) else "—")
            detail_labels["members"].configure(
                text=", ".join(m["name"] for m in members) if members else "(empty)")

        def _refresh_list(preserve_name=None):
            filter_sets = self.data.get("filter_sets", {})
            lb.delete(0, tk.END)
            name_list.clear()
            for set_name in sorted(filter_sets.keys()):
                n = len(filter_sets[set_name].get("members", []))
                lb.insert(tk.END, f"{set_name}  ({n})")
                name_list.append(set_name)
            if not name_list:
                lb.insert(tk.END, "  (no filter sets yet — click + New)")
                name_list.append(None)
                lb.itemconfig(tk.END, fg="#556677")

            if preserve_name and preserve_name in name_list:
                idx = name_list.index(preserve_name)
                lb.selection_set(idx)
                lb.see(idx)
            else:
                for i, n in enumerate(name_list):
                    if n is not None:
                        lb.selection_set(i)
                        break
            _on_select()

        lb.bind("<<ListboxSelect>>", _on_select)
        return lb, details, name_list, detail_labels, _refresh_list

    def _filter_manager_edit(self, name_list, lb, refresh_list, parent):
        """Open the add/edit dialog for the filter set currently selected in ``lb``."""
        sel = lb.curselection()
        if not sel or sel[0] >= len(name_list) or name_list[sel[0]] is None:
            return
        name = name_list[sel[0]]
        self._open_edit_filter_dialog(name, refresh_list, parent)

    def _filter_manager_delete(self, name_list, lb, refresh_list, parent):
        """Delete the filter set selected in ``lb`` after confirmation.

        No "in use" check: existing rigs/plan entries that reference a
        deleted set's name degrade gracefully (see _rf_for_filter_mode /
        _get_filter_names' legacy fallbacks) — exactly like deleting a
        camera or scope that's still referenced elsewhere isn't blocked
        either.
        """
        sel = lb.curselection()
        if not sel or sel[0] >= len(name_list) or name_list[sel[0]] is None:
            return
        name = name_list[sel[0]]
        if not messagebox.askyesno(
                "Delete Filter Set",
                f"Delete the filter set '{name}'?\n\n"
                "This cannot be undone. Rigs or Tonight's Plan entries that "
                "already reference it keep working — they just won't offer "
                "it as a selectable option going forward.",
                parent=parent):
            return
        filter_sets = self.data.setdefault("filter_sets", {})
        filter_sets.pop(name, None)
        if self.filter_mode.get() == name:
            self.filter_mode.set("Mono Lum")
        self._persist_data()
        self.refresh_dropdowns()
        refresh_list()
        self._show_toast(f"Deleted filter set: {name}")

    def _open_edit_filter_dialog(self, name, refresh_list, parent):
        """Modal add/edit dialog for one Filter Set (Filter Library).

        ``name=None`` opens a blank "New Filter Set" form; otherwise
        pre-fills from ``self.data["filter_sets"][name]`` and allows
        renaming it — same editable-Name-field, no-separate-Rename-button
        pattern as the Rig Library's Edit dialog. Filters are added to and
        removed from the set directly here (name + type), "similar to the
        way you add components to a rig" — they aren't drawn from a
        separate global filter catalog, so the same filter name can appear
        independently in different sets. Nothing is written until Save is
        clicked.

        Adding filters is split into two modes via a segmented LRGB/
        Narrowband toggle (Jerry: adding narrowband filters "feels
        awkward" one at a time):
          • LRGB channel (the default for a new/pure-LRGB set) — a single
            name field + "+", same as before.
          • Narrowband — expands to three named slots (Hα / S2 / O3),
            each pre-filled with the conventional name but freely
            editable, with the set's shared bandwidth field right below
            them (Jerry: "to make it simple, all NB filters in a set must
            have the same bandwidth"). "+ Add narrowband filters" adds
            every non-blank slot at once, all using that one bandwidth.
        Editing a set that already has a narrowband member opens straight
        into Narrowband mode instead, so its shared bandwidth is visible
        (and editable via Save alone, with no new filters added) without
        having to hunt for the toggle first.
        """
        existing = self.data.get("filter_sets", {}).get(name) if name else None
        # Local working copy — nothing touches self.data until Save.
        members = [dict(m) for m in (existing.get("members", []) if existing else [])]
        has_existing_nb = any(m["type"] == "narrowband" for m in members)

        dlg = tk.Toplevel(parent)
        dlg.title(f"Edit Filter Set — {name}" if name else "New Filter Set")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        # A plain "hint text" placeholder for the LRGB add field — same
        # dedicated-style-swap pattern as the Plan tab's catalog search
        # box (see _plan_search_show_placeholder): a derived style only
        # ever gray while the placeholder itself is showing, so real typed
        # text keeps tracking the normal day/night Entry color instead of
        # getting stuck gray.
        style = ttk.Style()
        style.configure("FSAdd.TEntry")
        style.configure("FSAddPlaceholder.TEntry", foreground="#667788")
        style.map("FSAddPlaceholder.TEntry",
                  foreground=[("!disabled", "#667788"), ("focus", "#667788"), ("", "#667788")])

        ttk.Label(dlg, text=(f"Edit “{name}”:" if name else "New filter set:"),
                  font=("Helvetica", 11, "bold")).pack(padx=20, pady=(14, 10), anchor="w")

        name_row = ttk.Frame(dlg)
        name_row.pack(padx=20, fill="x")
        ttk.Label(name_row, text="Name:", width=9).pack(side="left")
        name_var = tk.StringVar(value=name or "")
        name_entry = ttk.Entry(name_row, textvariable=name_var, width=26)
        name_entry.pack(side="left", padx=(4, 0))

        ttk.Label(dlg, text="Filters in this set:",
                  font=("Helvetica", 9, "bold"), foreground="#778899"
                  ).pack(padx=20, pady=(14, 4), anchor="w")

        # Listbox + an always-visible Scrollbar (not just once content
        # overflows) — a list with no visible scrollbar reads as "this is
        # all there is" rather than "there's more, scroll for it".
        members_wrap = tk.Frame(dlg, bg="#1e2d3e")
        members_wrap.pack(padx=20, fill="x")
        # A monospace font, not Helvetica — the row text below pads the
        # filter name to a fixed CHARACTER width so the type column lines
        # up, which only actually lines up in pixels with a fixed-width
        # font. In a proportional font, "Ha" and "OIII" pad out to the same
        # character count but very different pixel widths, so the type
        # column reads as trailing a fixed gap after each name instead of
        # sitting in a real aligned column.
        members_lb = tk.Listbox(members_wrap, height=6, width=32, font=("Courier New", 10),
                                bg="#1e2d3e", fg="#ffffff",
                                selectbackground="#1e3a5f", selectforeground="#aaddff",
                                relief="flat", borderwidth=1,
                                exportselection=False, activestyle="none")
        members_lb.pack(side="left", fill="both", expand=True)
        members_scroll = ttk.Scrollbar(members_wrap, orient="vertical", command=members_lb.yview)
        members_scroll.pack(side="right", fill="y")
        members_lb.configure(yscrollcommand=members_scroll.set)

        def _refresh_members_lb():
            members_lb.delete(0, tk.END)
            for m in members:
                label = "LRGB channel" if m["type"] == "lrgb" else "Narrowband"
                members_lb.insert(tk.END, f"  {m['name']:<14}{label}")
                members_lb.itemconfig(tk.END, fg=self._filter_row_color(m["name"], m["type"]))

        def _do_remove_member():
            sel = members_lb.curselection()
            if not sel or sel[0] >= len(members):
                return
            del members[sel[0]]
            _refresh_members_lb()

        remove_row = ttk.Frame(dlg)
        remove_row.pack(padx=20, pady=(4, 0), fill="x")
        remove_btn = ttk.Button(remove_row, text="✕ Remove selected", command=_do_remove_member)
        remove_btn.pack(side="right")
        ToolTip(remove_btn, "Remove the selected filter from this set")

        # ── Segmented LRGB channel / Narrowband toggle ──────────────────
        ttk.Label(dlg, text="Add filters:",
                  font=("Helvetica", 9, "bold"), foreground="#778899"
                  ).pack(padx=20, pady=(10, 4), anchor="w")

        # _theme_popup (called once, at the very end, so night mode's red
        # overlay reaches this dialog's plain-tk backgrounds) repaints
        # EVERY plain tk.Frame/Label to the theme's flat background —
        # including the deliberately-custom-colored ones below (the toggle
        # pills, the narrowband trio's card and band chips). Each is
        # registered here so _reapply_custom_colors() can restore them
        # right after that walk runs.
        _custom_colored = []   # (widget, bg, fg-or-None) pairs

        SEG_ACTIVE_BG, SEG_ACTIVE_FG = "#38bdf8", "#04202e"
        SEG_INACTIVE_BG, SEG_INACTIVE_FG = "#263545", "#8a94a3"
        add_mode_var = tk.StringVar(value="narrowband" if has_existing_nb else "lrgb")

        seg_frame = tk.Frame(dlg, bg="#1e2d3e")
        seg_frame.pack(padx=20, fill="x")
        seg_lrgb = tk.Label(seg_frame, text="LRGB channel", font=("Helvetica", 10, "bold"),
                             padx=10, pady=6, cursor="hand2")
        seg_nb = tk.Label(seg_frame, text="Narrowband", font=("Helvetica", 10, "bold"),
                           padx=10, pady=6, cursor="hand2")
        seg_lrgb.pack(side="left", fill="x", expand=True, padx=(0, 1))
        seg_nb.pack(side="left", fill="x", expand=True)

        # Both add-mode frames are built regardless of which is showing —
        # only one is ever packed at a time via _refresh_add_block().
        lrgb_add_frame = ttk.Frame(dlg)
        nb_add_frame = ttk.Frame(dlg)

        # Created (and packed) here, ahead of the Save/Cancel buttons that
        # get added into it later, purely so _refresh_add_block() below has
        # something to anchor "before" on. Without an anchor, pack_forget()
        # followed by pack() moves a frame to the END of dlg's packing
        # order instead of back to its original spot — which is what made
        # toggling LRGB -> Narrowband -> LRGB walk the add block below the
        # Save/Cancel row (and push that row up) instead of leaving both
        # exactly where they started.
        btn_row = ttk.Frame(dlg)
        btn_row.pack(padx=20, pady=(14, 14), fill="x")

        def _refresh_add_block():
            if add_mode_var.get() == "lrgb":
                nb_add_frame.pack_forget()
                lrgb_add_frame.pack(padx=20, pady=(8, 0), fill="x", before=btn_row)
            else:
                lrgb_add_frame.pack_forget()
                nb_add_frame.pack(padx=20, pady=(8, 0), fill="x", before=btn_row)

        def _update_segmented():
            if add_mode_var.get() == "lrgb":
                seg_lrgb.configure(bg=SEG_ACTIVE_BG, fg=SEG_ACTIVE_FG)
                seg_nb.configure(bg=SEG_INACTIVE_BG, fg=SEG_INACTIVE_FG)
            else:
                seg_lrgb.configure(bg=SEG_INACTIVE_BG, fg=SEG_INACTIVE_FG)
                seg_nb.configure(bg=SEG_ACTIVE_BG, fg=SEG_ACTIVE_FG)

        def _set_add_mode(mode):
            add_mode_var.set(mode)
            _update_segmented()
            _refresh_add_block()

        seg_lrgb.bind("<Button-1>", lambda e: _set_add_mode("lrgb"))
        seg_nb.bind("<Button-1>", lambda e: _set_add_mode("narrowband"))

        # ── LRGB channel add block: one name field + "+" ────────────────
        add_name_var = tk.StringVar(value="")
        add_entry = ttk.Entry(lrgb_add_frame, textvariable=add_name_var, width=22,
                               style="FSAdd.TEntry")
        add_entry.pack(side="left", fill="x", expand=True)

        _FS_ADD_PLACEHOLDER = "Filter name"
        _placeholder_state = {"active": False}

        def _show_add_placeholder():
            if add_name_var.get():
                return
            _placeholder_state["active"] = True
            add_entry.configure(style="FSAddPlaceholder.TEntry")
            add_name_var.set(_FS_ADD_PLACEHOLDER)

        def _clear_add_placeholder(event=None):
            if _placeholder_state["active"]:
                _placeholder_state["active"] = False
                add_name_var.set("")
                add_entry.configure(style="FSAdd.TEntry")

        add_entry.bind("<FocusIn>", _clear_add_placeholder)
        add_entry.bind("<FocusOut>", lambda e: _show_add_placeholder())

        def _do_add_lrgb_member(event=None):
            nm = add_name_var.get().strip()
            if not nm or _placeholder_state["active"]:
                return "break"
            if any(m["name"].lower() == nm.lower() for m in members):
                messagebox.showerror("Already in set",
                                     f"'{nm}' is already in this set.", parent=dlg)
                return "break"
            members.append({"name": nm, "type": "lrgb"})
            add_name_var.set("")
            _refresh_members_lb()
            add_entry.focus_set()
            return "break"

        add_lrgb_btn = ttk.Button(lrgb_add_frame, text="+", width=3, command=_do_add_lrgb_member)
        add_lrgb_btn.pack(side="left", padx=(4, 0))
        ToolTip(add_lrgb_btn, "Add this filter to the set")
        add_entry.bind("<Return>", _do_add_lrgb_member)
        _show_add_placeholder()

        # ── Narrowband add block: Hα / S2 / O3 slots + shared bandwidth ─
        existing_bw = existing.get("bandwidth_nm") if existing else None
        bw_var = tk.StringVar(value=f"{existing_bw:g}" if existing_bw else "7")
        ha_var, s2_var, o3_var = tk.StringVar(value="Ha"), tk.StringVar(value="SII"), tk.StringVar(value="OIII")

        TRIO_BG = "#1a2b3c"
        trio_card = tk.Frame(nb_add_frame, bg=TRIO_BG,
                              highlightbackground="#2e4a63", highlightthickness=1)
        trio_card.pack(fill="x")
        _custom_colored.append((trio_card, TRIO_BG, None))

        def _trio_slot(label_text, chip_bg, chip_fg, var):
            row = tk.Frame(trio_card, bg=TRIO_BG)
            row.pack(fill="x", padx=10, pady=(8, 0))
            _custom_colored.append((row, TRIO_BG, None))
            chip = tk.Label(row, text=label_text, bg=chip_bg, fg=chip_fg, font=("Helvetica", 9, "bold"),
                             width=3, padx=2, pady=2)
            chip.pack(side="left")
            _custom_colored.append((chip, chip_bg, chip_fg))
            e = ttk.Entry(row, textvariable=var, width=16)
            e.pack(side="left", padx=(8, 0), fill="x", expand=True)
            return e

        ha_entry = _trio_slot("Hα", "#3a1a1a", "#ff6b6b", ha_var)
        s2_entry = _trio_slot("S2", "#2a1a3a", "#b98bff", s2_var)
        o3_entry = _trio_slot("O3", "#1a2e3a", "#5fd0e8", o3_var)

        nb_bw_row = tk.Frame(trio_card, bg=TRIO_BG)
        nb_bw_row.pack(fill="x", padx=10, pady=(10, 4))
        _custom_colored.append((nb_bw_row, TRIO_BG, None))
        bw_label = tk.Label(nb_bw_row, text="NB Bandwidth (nm):", bg=TRIO_BG, fg="#8a94a3",
                             font=("Helvetica", 9))
        bw_label.pack(side="left")
        _custom_colored.append((bw_label, TRIO_BG, "#8a94a3"))
        bw_entry = ttk.Entry(nb_bw_row, textvariable=bw_var, width=8)
        bw_entry.pack(side="left", padx=(6, 0))
        trio_note = tk.Label(trio_card, text="Shared by every narrowband filter in this set. Leave any\n"
                                              "slot blank to skip it — you don't have to add all three.",
                              bg=TRIO_BG, fg="#556677", font=("Helvetica", 8), justify="left")
        trio_note.pack(fill="x", padx=10, pady=(0, 8), anchor="w")
        _custom_colored.append((trio_note, TRIO_BG, "#556677"))

        def _do_add_nb_members(event=None):
            slots = [("Hα", ha_var), ("S2", s2_var), ("O3", o3_var)]
            non_blank = [(label, var.get().strip()) for label, var in slots if var.get().strip()]
            if not non_blank:
                return "break"
            dupes = [nm for _, nm in non_blank if any(m["name"].lower() == nm.lower() for m in members)]
            if dupes:
                messagebox.showerror(
                    "Already in set",
                    f"{', '.join(dupes)} {'is' if len(dupes) == 1 else 'are'} already in this set.",
                    parent=dlg)
                return "break"
            for _, nm in non_blank:
                members.append({"name": nm, "type": "narrowband"})
            _refresh_members_lb()
            # Reset to the conventional defaults, ready for another wheel's worth.
            ha_var.set("Ha"); s2_var.set("SII"); o3_var.set("OIII")
            return "break"

        add_nb_btn = ttk.Button(nb_add_frame, text="+ Add narrowband filters", command=_do_add_nb_members)
        add_nb_btn.pack(fill="x", pady=(8, 0))
        for _e in (ha_entry, s2_entry, o3_entry, bw_entry):
            _e.bind("<Return>", _do_add_nb_members)

        _refresh_members_lb()
        _update_segmented()
        _refresh_add_block()

        # btn_row itself was already created and packed above (see the
        # comment by _refresh_add_block) — its Cancel/Save buttons are
        # added into it here, once _do_save is ready to be wired up.

        def _do_save():
            new_name = name_var.get().strip()
            if not new_name:
                messagebox.showerror("Invalid name",
                                     "Please enter a name for this filter set.", parent=dlg)
                return
            if new_name == "Mono Lum":
                messagebox.showerror("Reserved name",
                                     "\"Mono Lum\" is a reserved built-in option — "
                                     "please choose another name.", parent=dlg)
                return
            clash = _find_name_key(self.data.get("filter_sets", {}), new_name)
            if clash is not None and clash != name:
                messagebox.showerror("Name exists",
                                     f"A filter set named '{clash}' already exists.", parent=dlg)
                return
            has_nb = any(m["type"] == "narrowband" for m in members)
            bw_val = None
            if has_nb:
                try:
                    bw_val = float(bw_var.get().strip())
                except ValueError:
                    bw_val = None
                if bw_val is None or bw_val <= 0:
                    messagebox.showerror("Invalid bandwidth",
                                         "Please enter a positive bandwidth in nm for "
                                         "this set's narrowband filters.", parent=dlg)
                    return

            filter_sets = self.data.setdefault("filter_sets", {})
            if name and name in filter_sets and name != new_name:
                del filter_sets[name]
            filter_sets[new_name] = {"bandwidth_nm": bw_val, "members": [dict(m) for m in members]}

            # A rename must follow the set everywhere it's referenced —
            # saved rigs, plan rows, the last session and the live chips —
            # or those rows silently fall back to Mono Lum exposures.
            renamed_refs = 0
            if name and name != new_name:
                renamed_refs = self._rename_gear_refs("filter", name, new_name)

            self._persist_data()
            self.refresh_dropdowns()
            if renamed_refs:
                self._refresh_plan_tree()
            if refresh_list is not None:
                refresh_list(preserve_name=new_name)
            self._show_toast(f"{'Updated' if name else 'Added'} filter set: {new_name}")
            dlg.destroy()

        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Save",   command=_do_save   ).pack(side="right")
        dlg.bind("<Return>", lambda e: _do_save())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        name_entry.focus_set()
        if not name:
            name_entry.select_range(0, tk.END)

        self._theme_popup(dlg)
        # _theme_popup just flattened every plain tk widget above (including
        # the toggle pills and narrowband trio) to the theme's plain
        # background — put their deliberate colors back, and re-highlight
        # whichever toggle pill is actually active.
        for _widget, _bg, _fg in _custom_colored:
            _kwargs = {}
            if _bg is not None:
                _kwargs["bg"] = _bg
            if _fg is not None:
                _kwargs["fg"] = _fg
            if _kwargs:
                _widget.configure(**_kwargs)
        _update_segmented()

    def _open_manage_rigs_dialog(self):
        """Open the modal 'Manage Rigs' dialog for rename/update/delete operations."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Manage Rigs")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        main = ttk.Frame(dlg)
        main.pack(padx=16, pady=14, fill="both", expand=True)

        # ── Left column: list of saved rigs ───────────────────────────────────
        left = ttk.Frame(main)
        left.pack(side="left", fill="y", padx=(0, 14))

        ttk.Label(left, text="Saved rigs:",
                  font=("Helvetica", 9, "bold"),
                  foreground="#778899").pack(anchor="w", pady=(0, 4))

        # ── Right column: details of selected rig ─────────────────────
        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True)

        ttk.Label(right, text="Details:",
                  font=("Helvetica", 9, "bold"),
                  foreground="#778899").pack(anchor="w", pady=(0, 4))

        lb, details, name_list, detail_labels, refresh_list = \
            self._build_rig_list_and_details(left, right, list_height=8, list_width=22)
        lb.pack(fill="y")
        details.configure(width=220, height=150)
        details.pack(fill="both", expand=True)
        details.pack_propagate(False)

        # ── Button row ───────────────────────────────────
        btn_row = ttk.Frame(dlg)
        btn_row.pack(padx=16, pady=(0, 14), fill="x")

        ttk.Button(btn_row, text="Rename", command=lambda: self._rig_manager_rename(name_list, lb, refresh_list, dlg)).pack(side="left")
        ttk.Button(btn_row, text="Update", command=lambda: self._rig_manager_update(name_list, lb, refresh_list, dlg)).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Delete", command=lambda: self._rig_manager_delete(name_list, lb, refresh_list, dlg)).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Close",  command=dlg.destroy).pack(side="right")
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        # Initial populate — select the active rig if any, else the first
        active = self.data.get("settings", {}).get("active_rig", "")
        refresh_list(preserve_name=active if active else None)

        self._theme_popup(dlg)

    def _open_save_location_dialog(self):
        """Modal 'Save Location' dialog — name the current coordinates as a profile."""
        try:
            lat = float(self._settings_lat_var.get())
            lon = float(self._settings_lon_var.get())
        except (ValueError, AttributeError):
            messagebox.showerror(
                "No coordinates",
                "Enter a latitude and longitude (or use Auto-detect) before saving a location.")
            return

        dlg = tk.Toplevel(self.root)
        dlg.title("Save Location")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        ttk.Label(dlg, text="Name this location:",
                  font=("Helvetica", 11, "bold")).pack(padx=20, pady=(14, 4), anchor="w")

        name_var = tk.StringVar(value=self.data.get("active_location", ""))
        name_entry = ttk.Entry(dlg, textvariable=name_var, width=34, font=("Helvetica", 11))
        name_entry.pack(padx=20, pady=(0, 12), fill="x")
        name_entry.focus_set()
        name_entry.select_range(0, tk.END)

        ttk.Label(dlg, text="Will save:", font=("Helvetica", 9, "bold"),
                  foreground="#778899").pack(padx=20, pady=(2, 4), anchor="w")
        preview = tk.Frame(dlg, bg="#0e1a28")
        preview.pack(padx=20, pady=(0, 10), fill="x")
        for i, (k, vv) in enumerate([("Latitude", f"{lat:.4f}"), ("Longitude", f"{lon:.4f}")]):
            tk.Label(preview, text=f"{k}:", bg="#0e1a28", fg="#8a94a3",
                     font=("Helvetica", 10), anchor="w", width=9
                     ).grid(row=i, column=0, sticky="w", padx=(8, 4), pady=1)
            tk.Label(preview, text=vv, bg="#0e1a28", fg="#cfd4dc",
                     font=("Helvetica", 10), anchor="w"
                     ).grid(row=i, column=1, sticky="w", padx=(0, 8), pady=1)

        btn_row = ttk.Frame(dlg)
        btn_row.pack(padx=20, pady=(6, 14), fill="x")

        def _do_save():
            name = name_var.get().strip()
            if not name:
                messagebox.showerror("Invalid name",
                                     "Please enter a name for this location.", parent=dlg)
                return
            locations = self.data.setdefault("locations", [])
            existing = self._find_location(name)
            if existing is not None:
                if not messagebox.askyesno(
                        "Overwrite location?",
                        f"A location named '{existing.get('name')}' already exists.\n\n"
                        "Overwrite its coordinates with the current values?",
                        parent=dlg):
                    return
                existing["lat"], existing["lon"] = lat, lon
                toast_msg = f"Updated location: {name}"
            else:
                locations.append({"name": name, "lat": lat, "lon": lon})
                toast_msg = f"Saved location: {name}"
            self.data["active_location"] = name
            self.data["location"] = {"lat": lat, "lon": lon}
            self._persist_data()
            self.refresh_twilight_header()
            self.refresh_moon_header()
            self._refresh_location_dropdowns()
            if hasattr(self, "_settings_loc_status"):
                self._settings_loc_status.config(
                    text=f"✅ Active location: {name}", foreground="#4caf50")
            self._show_toast(toast_msg)
            dlg.destroy()

        ttk.Button(btn_row, text="Cancel", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Save",   command=_do_save   ).pack(side="right")
        dlg.bind("<Return>", lambda e: _do_save())
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        self._theme_popup(dlg)

    def _open_manage_locations_dialog(self):
        """Modal 'Manage Locations' dialog — set active / rename / update / delete."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Manage Locations")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        main = ttk.Frame(dlg)
        main.pack(padx=16, pady=14, fill="both", expand=True)

        left = ttk.Frame(main)
        left.pack(side="left", fill="y", padx=(0, 14))
        ttk.Label(left, text="Saved locations:", font=("Helvetica", 9, "bold"),
                  foreground="#778899").pack(anchor="w", pady=(0, 4))
        lb = tk.Listbox(left, height=8, width=24, font=("Helvetica", 11),
                        bg="#1e2d3e", fg="#ffffff",
                        selectbackground="#1e3a5f", selectforeground="#aaddff",
                        relief="flat", borderwidth=1, exportselection=False, activestyle="none")
        lb.pack(fill="y")
        name_list = []

        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True)
        ttk.Label(right, text="Coordinates:", font=("Helvetica", 9, "bold"),
                  foreground="#778899").pack(anchor="w", pady=(0, 4))
        details = tk.Frame(right, bg="#0e1a28", width=200, height=90)
        details.pack(fill="both", expand=True)
        details.pack_propagate(False)
        detail_labels = {}
        for i, k in enumerate(["Latitude", "Longitude"]):
            tk.Label(details, text=f"{k}:", bg="#0e1a28", fg="#8a94a3",
                     font=("Helvetica", 10), anchor="w", width=9
                     ).grid(row=i, column=0, sticky="w", padx=(10, 4), pady=4)
            lbl = tk.Label(details, text="—", bg="#0e1a28", fg="#cfd4dc",
                           font=("Helvetica", 10), anchor="w")
            lbl.grid(row=i, column=1, sticky="w", padx=(0, 10), pady=4)
            detail_labels[k.lower()] = lbl

        btn_row = ttk.Frame(dlg)
        btn_row.pack(padx=16, pady=(0, 14), fill="x")

        def _selected_name():
            sel = lb.curselection()
            if not sel or sel[0] >= len(name_list):
                return None
            return name_list[sel[0]]

        def _refresh_list(preserve_name=None):
            active = self.data.get("active_location", "")
            lb.delete(0, tk.END)
            name_list.clear()
            for p in self.data.get("locations", []):
                name = p.get("name", "")
                if not name:
                    continue
                prefix = "★ " if name == active else "   "
                lb.insert(tk.END, f"{prefix}{name}")
                name_list.append(name)
            if preserve_name and preserve_name in name_list:
                idx = name_list.index(preserve_name)
                lb.selection_set(idx)
                lb.see(idx)
            elif name_list:
                lb.selection_set(0)
            _on_select()

        def _on_select(event=None):
            sel = lb.curselection()
            if not sel or sel[0] >= len(name_list):
                for lbl in detail_labels.values():
                    lbl.configure(text="—")
                return
            p = self._find_location(name_list[sel[0]])
            if p is None:
                return
            lat, lon = p.get("lat"), p.get("lon")
            detail_labels["latitude"].configure(text=f"{float(lat):.4f}" if lat is not None else "—")
            detail_labels["longitude"].configure(text=f"{float(lon):.4f}" if lon is not None else "—")

        lb.bind("<<ListboxSelect>>", _on_select)

        def _do_set_active():
            name = _selected_name()
            if not name:
                return
            self._apply_location(name)
            self._refresh_location_dropdowns()
            _refresh_list(preserve_name=name)
            self._show_toast(f"Active location: {name}")

        def _do_rename():
            name = _selected_name()
            if not name:
                return
            new_name = simpledialog.askstring("Rename Location",
                                              f"Rename '{name}' to:",
                                              parent=dlg, initialvalue=name)
            if new_name is None:
                return
            new_name = new_name.strip()
            if not new_name or new_name == name:
                return
            p = self._find_location(name)
            found = self._find_location(new_name)
            if found is not None and found is not p:
                messagebox.showerror("Name exists",
                                     f"A location named '{found.get('name')}' already exists.",
                                     parent=dlg)
                return
            p["name"] = new_name
            if self.data.get("active_location") == name:
                self.data["active_location"] = new_name
            self._persist_data()
            _refresh_list(preserve_name=new_name)
            self._refresh_location_dropdowns()

        def _do_update():
            name = _selected_name()
            if not name:
                return
            try:
                lat = float(self._settings_lat_var.get())
                lon = float(self._settings_lon_var.get())
            except (ValueError, AttributeError):
                messagebox.showerror(
                    "No coordinates",
                    "The Settings latitude/longitude fields don't contain valid numbers to save.",
                    parent=dlg)
                return
            if not messagebox.askyesno(
                    "Update Location",
                    f"Overwrite '{name}' with the coordinates currently in Settings "
                    f"({lat:.4f}, {lon:.4f})?", parent=dlg):
                return
            p = self._find_location(name)
            p["lat"], p["lon"] = lat, lon
            if self.data.get("active_location") == name:
                self.data["location"] = {"lat": lat, "lon": lon}
                self.refresh_twilight_header()
                self.refresh_moon_header()
            self._persist_data()
            _refresh_list(preserve_name=name)
            self._show_toast(f"Updated location: {name}")

        def _do_delete():
            name = _selected_name()
            if not name:
                return
            if not messagebox.askyesno(
                    "Delete Location",
                    f"Delete the location '{name}'?\n\nThis cannot be undone.", parent=dlg):
                return
            locations = self.data.setdefault("locations", [])
            locations[:] = [p for p in locations if p.get("name") != name]
            if self.data.get("active_location") == name:
                self.data["active_location"] = ""
            self._persist_data()
            _refresh_list()
            self._refresh_location_dropdowns()
            self._show_toast(f"Deleted location: {name}")

        ttk.Button(btn_row, text="Set Active", command=_do_set_active).pack(side="left")
        ttk.Button(btn_row, text="Rename",     command=_do_rename    ).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Update",     command=_do_update    ).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Delete",     command=_do_delete    ).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Close",      command=dlg.destroy   ).pack(side="right")
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        active = self.data.get("active_location", "")
        _refresh_list(preserve_name=active if active else None)

        self._theme_popup(dlg)

    def on_parameter_change(self, *args):
        """Called whenever an equipment selection (scope/camera/filter/reducer) changes."""
        # Update the rig chip indicator (shows "Custom…" if chips diverge from
        # the active rig's saved snapshot)
        self._update_rig_indicator()
        # A browsing-grid card's ✓/✚ icon is rig-aware now (see
        # _build_target_card) -- it reflects whether THIS target already
        # has a plan entry under the CURRENTLY selected scope/camera/
        # filter mode. So switching rigs has to re-render the grid, or a
        # stale checkmark from the old rig sticks around and makes an
        # addable target look already-planned.
        self._schedule_grid_rig_refresh()

    def _schedule_grid_rig_refresh(self):
        """Debounced rescan of the Plan tab's browsing grid after an
        equipment change.

        Switching rigs via the rig chip fires several StringVar writes
        back to back (scope, camera, filter mode, reduction all change in
        one go), each landing here via on_parameter_change. Collapsing
        those into a single rescan shortly after the last one avoids
        kicking off a full rescan per write.
        """
        if getattr(self, "_grid_rig_refresh_after_id", None) is not None:
            return  # already scheduled -- don't stack
        self._grid_rig_refresh_after_id = self.root.after(150, self._run_grid_rig_refresh)

    def _run_grid_rig_refresh(self):
        """Fire the debounced rescan scheduled by _schedule_grid_rig_refresh."""
        self._grid_rig_refresh_after_id = None
        self._refresh_visible_grid()
        self._insp_on_rig_change()
        # Explore's legend cards show which rig is "● ON TONIGHT" — follow
        # the equipment chips (same debounce, one redraw per rig switch).
        if getattr(self, "_explore_rigs", None):
            self._explore_refresh_cards()

    def _on_bortle_changed(self, *args):
        """Sky darkness (Bortle) changed — unconditionally refresh everything
        that depends on it.

        Bortle lives at the top of the screen as a standalone "sky
        conditions" setting now, decoupled from rig presets entirely (it's
        an environmental fact, not equipment). Per Jerry: changing it should
        always recalculate everything that uses it, regardless of which tab
        is currently showing.

        So this calls the analysis pipeline directly (which also saves the
        new Bortle as part of the session). suppress_incomplete_warning=True
        keeps this silent when no
        target/scope/camera is loaded yet -- it fires on every dropdown
        change, so popping a blocking "Incomplete" dialog just because
        nothing happens to be selected would be intrusive, not helpful.

        The Plan tab's browsing grid is NOT rescanned here — its visibility
        filter runs off each catalog target's static magnitude/surface-
        brightness fields, not the live sky-darkness setting, so there's
        nothing there for a Bortle change to invalidate.

        Explore's Rig Builder also has no Bortle control of its own anymore
        (removed — every analyzed rig now reads this same global value), so
        its currently-shown report is refreshed here too, whether or not the
        Explore tab happens to be the one on screen right now.

        Tonight's Plan is different from those two: its rows aren't a live
        view recomputed from scratch on every render — each row's
        recommended exposure/sub-count was baked in once, at the moment it
        was added, using whatever Bortle setting was active then. Left
        alone, a later Bortle change would make every already-added row
        silently stale (Jerry: "refresh the exposure times on the list of
        targets when I change the sky/bortle setting"), so every row gets
        rescaled here too.
        """
        p = self._find_location(self.data.get("active_location", "") or "")
        b = self.bortle_choice.get()
        if p is not None and b in BORTLE_FACTORS and p.get("bortle") != b:
            p["bortle"] = b                        # the site remembers its sky
            self._persist_data()
        self.analyze_framing(suppress_incomplete_warning=True)
        if hasattr(self, "_explore_report_txt"):
            self._explore_refresh_report()
        self._rescale_plan_exposures_for_bortle(self.bortle_choice.get())

    def _rescale_plan_exposures_for_bortle(self, new_bortle_key):
        """Rescale every Tonight's Plan row's exp_s/n_subs/total_int_hrs for
        a change in the global sky-darkness (Bortle) setting, then redraw
        the plan list.

        A full from-scratch recompute (like the one _split_entry_into_plan
        does when a target is first added) would need each row's original
        scope geometry and reduction factor — neither of which is stored on
        the row, only its scope/camera NAMES are. Re-deriving isn't needed
        though: exp_s is directly proportional to the Bortle sky-background
        factor and nothing else about a row changes, so each row's new
        exposure is just its OLD exposure scaled by
        (its own old Bortle factor ÷ the new one) — exact, using only what's
        already on the row (its stored "bortle" key from when it was added,
        its camera, its exp_s, and its allocated_hrs share).
        """
        new_b_data = BORTLE_FACTORS.get(new_bortle_key)
        if new_b_data is None or not self._plan_entries:
            return
        changed = False
        for e in self._plan_entries:
            old_bortle_key = e.get("bortle") or new_bortle_key
            if old_bortle_key == new_bortle_key:
                continue
            old_b_data = BORTLE_FACTORS.get(old_bortle_key)
            e["bortle"] = new_bortle_key   # keep this row's own record current either way
            if old_b_data is None:
                continue
            cam = self.data["cameras"].get(e.get("camera", ""), {})
            key = "color" if cam.get("is_color", True) else "mono"
            old_val, new_val = old_b_data.get(key), new_b_data.get(key)
            if not old_val or not new_val:
                continue
            new_exp_s = e.get("exp_s", 0.0) * (old_val / new_val)
            alloc_hrs_this = e.get("allocated_hrs", 0.0)
            n_subs = int(alloc_hrs_this * 3600.0 / max(new_exp_s, 0.1))
            e["exp_s"]         = round(new_exp_s, 1)
            e["n_subs"]        = n_subs
            e["total_int_hrs"] = round((n_subs * new_exp_s) / 3600.0, 2)
            changed = True
        if changed:
            self._refresh_plan_tree()

    # ═══════════════════════════════════════════════════════════════════
    # MAIN ANALYSIS — framing, exposure, imaging window, altitude chart
    # ═══════════════════════════════════════════════════════════════════

    @staticmethod
    def _moon_condition(ra_deg, dec_deg):
        """Categorize how much the Moon interferes with imaging a target
        right now.

        Shared by Explore's report panel and the target-card
        moon-interference line, so both use identical thresholds:
        negligible illumination, then separation bands at 45° and 20°.

        Returns ``(tag, icon, note, impact, illum_pct, sep_deg)`` — ``tag``
        is one of "optimal"/"highlight"/"warning" (matches the report
        panel's text-tag names so callers there don't need translating).
        """
        _, illum_pct, _, _, _, _ = _calc_moon_phase()
        sep_deg, _, _ = _calc_moon_separation(ra_deg, dec_deg)
        if illum_pct <= 10:
            return ("optimal", "🟢", f"Moon {illum_pct}% — negligible",
                     "Negligible interference", illum_pct, sep_deg)
        elif sep_deg >= 45:
            return ("optimal", "🟢", f"Moon {sep_deg:.0f}° away ({illum_pct}%)",
                     "Minimal interference", illum_pct, sep_deg)
        elif sep_deg >= 20:
            return ("highlight", "🟡", f"Moon {sep_deg:.0f}° away ({illum_pct}%)",
                     "Moderate — consider NB filters", illum_pct, sep_deg)
        else:
            return ("warning", "🔴", f"Moon {sep_deg:.0f}° away ({illum_pct}%)",
                     "Significant interference", illum_pct, sep_deg)

    def analyze_framing(self, **kwargs):
        """Public entry point for the main analysis pipeline (re-entrancy-guarded wrapper)."""
        # Re-entrancy guard — if update_idletasks() flushes a stacked call,
        # this prevents a second run from resetting the framing mid-draw.
        if getattr(self, "_analyzing", False):
            return
        self._analyzing = True
        try:
            self._analyze_framing_impl(**kwargs)
        finally:
            self._analyzing = False

    def _analyze_framing_impl(self, suppress_incomplete_warning=False,
                              restore_saved_framing=False):
        """Analyze the active target for the Frame dialog.

        Resolves the target and rig, saves them as the session to restore at
        next launch, computes the sensor FOV and tonight's imaging window,
        then (only while the Frame dialog is open) draws the altitude chart
        and the DSS framing view — restoring any saved plan framing.
        Exposure figures are not computed here: the plan rows, Explore's
        report and NINA export each compute their own.

        ``suppress_incomplete_warning`` skips the blocking "Incomplete" dialog
        when no target/scope/camera is resolved yet — used by
        :meth:`_on_bortle_changed`, which forces this to run on every sky-
        darkness change regardless of what else is loaded, and shouldn't pop
        a dialog just because nothing happens to be selected right now.
        """
        raw = self.active_target_id.upper().replace(" ", "")
        raw = self._normalize_catalog_key(raw)

        t = self.targets.get(raw) or self.common_names_map.get(raw)
        s_name, c_name = self.scope_choice.get(), self.camera_choice.get()
        s, c = self.data["scopes"].get(s_name), self.data["cameras"].get(c_name)
        
        try:
            dynamic_reduction = float(self.reduction_factor.get().rstrip("×x"))
        except ValueError:
            dynamic_reduction = 1.0

        if not t or not s or not c:
            if not suppress_incomplete_warning:
                messagebox.showwarning("Incomplete", "Please select Scope, Camera, and a valid Target.")
            return

        self.current_target_info = t
        # Persist session so it's restored on next launch
        self.data["session"] = {
            "scope":       s_name,
            "camera":      c_name,
            "bortle":      self.bortle_choice.get(),
            "reduction":   self.reduction_factor.get(),
            "target":      self.active_target_id,
            "filter_mode": self.filter_mode.get(),
        }
        self._persist_data()

        native_fl = float(s.get("native_fl", 1))
        eff_fl = native_fl * dynamic_reduction
        sw, sh = float(c.get("sensor_w", 1)), float(c.get("sensor_h", 1))
        fw, fh = 2*math.degrees(math.atan(sw/(2*eff_fl))), 2*math.degrees(math.atan(sh/(2*eff_fl)))
        t_maj = t['size_maj']/60.0
        t_min = (t['size_min'] or t['size_maj'])/60.0

        # ── Tonight's imaging window → start/end markers on the chart ─────
        self._last_win_start = self._last_win_end = None
        lat, lon = self._get_saved_location()
        if lat is not None:
            _min_alt = self._min_alt()
            win_start, win_end, _win_hrs, _peak_t, _peak_a, _ = _calc_best_imaging_window(
                t["ra_deg"], t["dec_deg"], lat, lon, min_alt=_min_alt)
            self._last_win_start = win_start
            self._last_win_end   = win_end
            # Draw altitude chart (skips itself when no Frame dialog is open)
            self.root.after(10, lambda tgt=t, la=lat, lo=lon: self._draw_altitude_chart(tgt, la, lo))

        # Store FOV params so the image callback can draw the overlay
        self._fov_params = (fw, fh, t_maj, t_min)

        needed_survey = _dss_survey_size_deg(fw, fh)

        # Tonight's-plan framing for this target on this rig, if any (see the
        # reset branch below for why it matters).
        existing_framed = self._saved_plan_framing(t['id'], s_name, c_name)

        cached_ok = (self._cached_dss_img is not None
                     and self._cached_dss_target == t['id']
                     and self._cached_dss_survey_deg is not None
                     and 0.5 <= needed_survey / self._cached_dss_survey_deg <= 2.0)

        if not self._frame_view_open():
            # No Frame dialog open (e.g. a Bortle change re-ran this
            # analysis): the headless numbers above are still refreshed,
            # but there's no framing view to reset, restore or fetch for.
            pass
        elif cached_ok:
            # Opening the Frame dialog on a planned target shows the PLAN's
            # framing even when the DSS image is still cached from an earlier
            # look — otherwise it showed whatever pan/rotation was left in
            # memory, so a framing changed since (e.g. sent from the sky
            # map's frame composer) didn't appear.  Only on dialog open
            # (restore_saved_framing): other re-analyses keep in-progress,
            # not-yet-confirmed edits.
            if restore_saved_framing and existing_framed is not None:
                self._fov_offset_x = 0.0
                self._fov_offset_y = 0.0
                self._fov_angle    = 0.0
                self._zoom_level   = 1.0
                self._set_frame_label("zoom", "1.0×")
                self._pending_frame_restore = self._frame_restore_from(t, existing_framed)
                self._apply_pending_frame_restore(t['id'], self._cached_dss_survey_deg)
                self._skymap_log(f"Frame dialog {t['id']}: restored PA "
                                 f"{existing_framed.get('rotation_angle')} (cached DSS)")
            self._draw_fov_overlay(self._cached_dss_img, self._cached_dss_survey_deg, t['id'])
        else:
            # New target or FOV scale changed significantly — reset framing and fetch fresh DSS.
            #
            # If this exact target/rig/filter is already on tonight's plan
            # with a real framing (a pan and/or a rotation), that framing is
            # what NINA will actually use on export — reopening the Frame
            # dialog on it (e.g. right after loading a saved session, when
            # the DSS cache is always empty so this branch always runs)
            # should show THAT framing, not a blank reset, and "Update
            # Framing" should never silently overwrite a good saved framing
            # with a fresh 0°/centered one just because the dialog was
            # reopened to look at it (Jerry: "saving a session that has
            # been framed and re-loading it causes the framing to reset").
            # The pixel pan can't be computed here — it depends on the DSS
            # image's fetched survey size and the canvas width, neither
            # known until the fetch below completes — so it's only STAGED
            # here; _show_dss_result applies it once those are known.
            self._fov_offset_x = 0.0
            self._fov_offset_y = 0.0
            self._fov_angle    = 0.0
            self._zoom_level   = 1.0
            self._pending_frame_restore = (self._frame_restore_from(t, existing_framed)
                                           if existing_framed is not None else None)
            self._restored_framing = None
            self._set_frame_label("rot", f"{self._screen_to_sky_pa(0.0):.1f}°")
            if self._pending_frame_restore is not None:
                # Apply the saved framing NOW (rotation exactly, pan at the
                # expected survey scale) rather than only when the DSS image
                # lands: if the download is slow or fails — far more common
                # on Windows — the dialog still shows, and Update keeps, the
                # saved framing.  The landing image re-applies it at its
                # true scale.
                self._apply_pending_frame_restore(t['id'], needed_survey, consume=False)
                self._skymap_log(
                    f"Frame dialog {t['id']}: restored PA {self._pending_frame_restore['rotation_angle']} "
                    f"center {self._pending_frame_restore['framed_ra_deg']}, "
                    f"{self._pending_frame_restore['framed_dec_deg']} (before DSS)")
            self._set_frame_label("zoom", "1.0×")
            self.preview_canvas.delete("all")
            _lw, _lh = self._preview_size()
            self.preview_canvas.create_text(_lw//2, _lh//2, text="Loading DSS image…", fill="yellow", font=("Helvetica", 9))
            self.root.after(50, lambda: self.fetch_thumbnail(t, fw, fh))

    def _sample_altitude_series(self, t, lat, lon):
        """Sample a target's altitude across tonight's astronomical-dark window.

        Shared by ``_draw_altitude_chart`` (the Frame dialog's chart)
        and the target-card sparkline, so both draw from identical astronomy
        math instead of duplicating the dark-window scan.

        Returns a dict:
          dark_start_jd, dark_end_jd: JD bounds of astronomical dark (None if no
              dark window tonight at this location — other keys are then
              empty/None and callers should bail out early, same as the old
              inline "No astronomical dark window" message).
          scan_start, scan_end, total_jd: JD bounds of the padded (±30 min)
              sample window used for times_h/alts below.
          n_steps: number of samples in times_h/alts.
          times_h: local hour-of-day (float, wraps 0-24) per sample.
          alts: target altitude in degrees per sample, same length/order.
          moon_rise_frac, moon_set_frac: fractional position (0..1) of moon
              rise/set within the scan window, or None if it doesn't occur
              in-window. Convert back to local time via
              ``scan_start + frac * total_jd`` -> the usual jd-to-local-hour
              formula, same as the chart does for its rise/set labels.
          utc_offset_h: local UTC offset used for all the hour conversions
              above, so callers don't need to recompute it.
        """
        utc_offset_h = _utc_offset_hours()
        dark_start_jd, dark_end_jd, _ = _dark_jd_range(lat, lon)

        if dark_start_jd is None:
            return {
                "dark_start_jd": None, "dark_end_jd": None,
                "scan_start": None, "scan_end": None, "total_jd": None,
                "n_steps": 0, "times_h": [], "alts": [],
                "moon_rise_frac": None, "moon_set_frac": None,
                "utc_offset_h": utc_offset_h,
            }

        # Add 30-min padding on each side so curve doesn't clip at edges
        pad_jd = 30.0 / 1440.0
        scan_start = dark_start_jd - pad_jd
        scan_end   = dark_end_jd   + pad_jd
        total_jd   = scan_end - scan_start

        # Sample the target altitude across this window
        n_steps = max(120, int(total_jd * 1440 / 5))
        step    = total_jd / (n_steps - 1)

        times_h, alts = [], []
        for i in range(n_steps):
            jd      = scan_start + i * step
            local_h = (((jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
            alt     = _ra_dec_to_altaz(t["ra_deg"], t["dec_deg"], lat, lon, jd)
            times_h.append(local_h)
            alts.append(alt)

        # ── Moon rise/set within the scan window ────────────────────────────
        moon_rise_frac = moon_set_frac = None
        prev_moon_alt = None
        for i in range(n_steps):
            jd = scan_start + i * step
            m_ra, m_dec = _calc_moon_position(jd)
            m_alt = _ra_dec_to_altaz(m_ra, m_dec, lat, lon, jd)
            if prev_moon_alt is not None:
                frac_x = i / (n_steps - 1)
                if prev_moon_alt < 0 <= m_alt and moon_rise_frac is None:
                    moon_rise_frac = frac_x
                elif prev_moon_alt >= 0 > m_alt and moon_set_frac is None:
                    moon_set_frac = frac_x
            prev_moon_alt = m_alt

        return {
            "dark_start_jd": dark_start_jd, "dark_end_jd": dark_end_jd,
            "scan_start": scan_start, "scan_end": scan_end, "total_jd": total_jd,
            "n_steps": n_steps, "times_h": times_h, "alts": alts,
            "moon_rise_frac": moon_rise_frac, "moon_set_frac": moon_set_frac,
            "utc_offset_h": utc_offset_h,
        }

    def _draw_altitude_chart(self, t, lat, lon):
        """Draw an altitude-vs-time chart covering tonight's astronomical dark window."""
        if not self._chart_view_open():
            return   # no Frame dialog open — nothing to draw into
        canvas = self.alt_canvas
        canvas.update_idletasks()
        cw = canvas.winfo_width() or 860
        ch = canvas.winfo_height() or 180
        canvas.delete("all")
        self._moon_bar_hits = []   # reset for this draw

        # Text colors depend on night mode
        nm = self.night_mode
        fg_main   = "#cc0000" if nm else "#ffffff"
        fg_dim    = "#880000" if nm else "#aabbcc"
        fg_label  = "#aa0000" if nm else "#ccaa00"

        # ── Sample tonight's dark window + target altitude (shared helper) ──
        real_now = datetime.now()   # kept for the "Now" marker below

        series = self._sample_altitude_series(t, lat, lon)
        if series["dark_start_jd"] is None:
            # No dark window — draw message
            canvas.create_text(cw // 2, ch // 2,
                text="No astronomical dark window tonight at this location",
                fill=fg_main, font=("Helvetica", 9))
            return

        utc_offset_h  = series["utc_offset_h"]
        dark_start_jd = series["dark_start_jd"]
        dark_end_jd   = series["dark_end_jd"]
        scan_start    = series["scan_start"]
        total_jd      = series["total_jd"]
        n_steps       = series["n_steps"]
        times_h       = series["times_h"]
        alts          = series["alts"]

        # ── Moon rise/set within the scan window ────────────────────────────
        moon_rise_x = moon_set_x = None
        moon_rise_label = moon_set_label = ""
        if series["moon_rise_frac"] is not None:
            moon_rise_x = series["moon_rise_frac"]
            jd = scan_start + moon_rise_x * total_jd
            lh = (((jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
            moon_rise_label = f"🌕 {int(lh):02d}:{int((lh%1)*60):02d}"
        if series["moon_set_frac"] is not None:
            moon_set_x = series["moon_set_frac"]
            jd = scan_start + moon_set_x * total_jd
            lh = (((jd + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
            moon_set_label = f"🌑 {int(lh):02d}:{int((lh%1)*60):02d}"

        # ── Layout ─────────────────────────────────────────────────────────
        lm, rm, tm, bm = 46, 16, 26, 28
        pw = cw - lm - rm
        ph = ch - tm - bm

        y_min = max(-10, min(alts) - 5)
        y_max = min(90,  max(alts) + 8)
        y_range = y_max - y_min or 1

        def ix(i):   return lm + (i / (n_steps - 1)) * pw
        def iy(alt): return tm + ph - ((alt - y_min) / y_range) * ph
        def clamp_y(y): return max(tm - 2, min(tm + ph + 2, y))
        def fx(frac): return lm + frac * pw

        # ── Dark window shading ─────────────────────────────────────────────
        dark_x0 = lm + ((dark_start_jd - scan_start) / total_jd) * pw
        dark_x1 = lm + ((dark_end_jd   - scan_start) / total_jd) * pw
        canvas.create_rectangle(dark_x0, tm, dark_x1, tm + ph, fill="#0a1020", outline="")
        canvas.create_rectangle(lm, tm, dark_x0, tm + ph, fill="#1a2638", outline="")
        canvas.create_rectangle(dark_x1, tm, lm + pw, tm + ph, fill="#1a2638", outline="")

        # ── Moon rise/set bars (drawn over background, under the curve) ─────
        for mx, mlabel, side in [
            (moon_rise_x, moon_rise_label, "rise"),
            (moon_set_x,  moon_set_label,  "set"),
        ]:
            if mx is not None:
                x = fx(mx)
                # Translucent yellow bar spanning full plot height
                canvas.create_rectangle(x - 2, tm, x + 2, tm + ph,
                                        fill="#aaaa00", outline="")
                # Label above the bar
                anchor = "sw" if side == "rise" else "se"
                ox = 5 if side == "rise" else -5
                canvas.create_text(x + ox + 1, tm + 2, text=mlabel,
                                   fill="#000000", font=("Helvetica", 8, "bold"),
                                   anchor=anchor)
                canvas.create_text(x + ox, tm + 1, text=mlabel,
                                   fill="#ffee00", font=("Helvetica", 8, "bold"),
                                   anchor=anchor)
                # Store for hover tooltip
                action = "rises above" if side == "rise" else "sets below"
                time_str = mlabel.split(" ", 1)[-1] if " " in mlabel else mlabel
                tip = f"🌕 Moon {action} the horizon\n    at {time_str} local time"
                self._moon_bar_hits.append((x, tip))

        # ── Grid lines ─────────────────────────────────────────────────────
        tick_alts = [a for a in range(0, 91, 15) if y_min <= a <= y_max]
        for a in tick_alts:
            y = iy(a)
            canvas.create_line(lm, y, lm + pw, y, fill="#1e2e40", width=1)
            canvas.create_text(lm - 5, y, text=f"{a}°", fill=fg_main,
                               font=("Helvetica", 10, "bold"), anchor="e")

        # ── Min-altitude line (from Settings → min_alt) ──────────────────
        _min_alt = int(self._min_alt())
        if y_min <= _min_alt <= y_max:
            y_ma = iy(_min_alt)
            canvas.create_line(lm, y_ma, lm + pw, y_ma,
                               fill="#887700", width=1, dash=(4, 5))
            canvas.create_text(lm + 4, y_ma - 3, text=f"{_min_alt}° min",
                               fill=fg_label, font=("Helvetica", 9, "bold"), anchor="sw")

        # ── Horizon line ────────────────────────────────────────────────────
        if y_min <= 0 <= y_max:
            yh = iy(0)
            canvas.create_line(lm, yh, lm + pw, yh,
                               fill="#993333", width=1, dash=(5, 4))

        # ── X-axis time labels ───────────────────────────────────────────────
        dark_span_h = (dark_end_jd - dark_start_jd) * 24.0
        label_step_h = 1 if dark_span_h <= 8 else 2
        scan_start_localh = (((scan_start + 0.5) % 1.0) * 24.0 + utc_offset_h) % 24.0
        first_label_h = math.ceil(scan_start_localh / label_step_h) * label_step_h
        h = first_label_h
        while True:
            h_frac = ((h - scan_start_localh) % 24) / (total_jd * 24.0)
            if h_frac > 1.0:
                break
            x = lm + h_frac * pw
            canvas.create_line(x, tm, x, tm + ph, fill="#1a2a3a", width=1)
            canvas.create_text(x, tm + ph + 4, text=f"{int(h) % 24:02d}:00",
                               fill=fg_main, font=("Helvetica", 10, "bold"), anchor="n")
            h = (h + label_step_h) % 24
            if h_frac > 0.98:
                break

        # ── "Now" marker (only shown when viewing today's date) ─────────────
        if _PLANNING_DATE is None:
            now_h_local = (real_now.hour + real_now.minute / 60.0)
            now_frac    = ((now_h_local - scan_start_localh) % 24) / (total_jd * 24.0)
            if 0.0 <= now_frac <= 1.0:
                now_x = lm + now_frac * pw
                canvas.create_line(now_x, tm, now_x, tm + ph,
                                   fill=fg_main, width=1, dash=(2, 3))
                canvas.create_text(now_x, tm - 3, text="Now", fill=fg_dim,
                                   font=("Helvetica", 9, "bold"), anchor="s")

        # ── Altitude line ────────────────────────────────────────────────────
        line_col  = "#cc2200" if nm else "#00ccff"
        line_col2 = "#551100" if nm else "#336688"
        fill_col  = "#220500" if nm else "#002838"   # soft fill under curve

        # ── Blue fill under the curve (polygon from curve down to baseline) ─
        baseline_y = clamp_y(iy(0)) if y_min <= 0 <= y_max else tm + ph
        fill_pts = []
        for i in range(n_steps):
            x = ix(i)
            alt = alts[i]
            if alt >= 0:
                y = clamp_y(iy(alt))
                fill_pts.extend([x, y])
        if len(fill_pts) >= 4:
            # Close the polygon down to the baseline
            first_x = fill_pts[0]
            last_x  = fill_pts[-2]
            fill_poly = list(fill_pts) + [last_x, baseline_y, first_x, baseline_y]
            canvas.create_polygon(fill_poly, fill=fill_col, outline="", smooth=True)

        # ── Imaging window dashed vertical lines ─────────────────────────
        if self._last_win_start and self._last_win_end:
            for win_time_str in (self._last_win_start, self._last_win_end):
                try:
                    parts = win_time_str.split(":")
                    win_h = float(parts[0]) + float(parts[1]) / 60.0
                    win_frac = ((win_h - scan_start_localh) % 24) / (total_jd * 24.0)
                    if 0.0 <= win_frac <= 1.0:
                        wx = lm + win_frac * pw
                        win_line_col = "#661100" if nm else "#4caf50"
                        canvas.create_line(wx, tm, wx, tm + ph,
                                           fill=win_line_col, width=1, dash=(4, 4))
                except (ValueError, IndexError):
                    pass

        # ── Altitude curve lines ─────────────────────────────────────────
        above, below = [], []
        for i in range(n_steps):
            x = ix(i)
            y = clamp_y(iy(alts[i]))
            if alts[i] >= 0:
                above.extend([x, y])
                if len(below) >= 4:
                    canvas.create_line(below, fill=line_col2, width=1.5, smooth=True)
                below = []
            else:
                below.extend([x, y])
                if len(above) >= 4:
                    canvas.create_line(above, fill=line_col, width=2, smooth=True)
                above = []
        if len(above) >= 4:
            canvas.create_line(above, fill=line_col, width=2, smooth=True)
        if len(below) >= 4:
            canvas.create_line(below, fill=line_col2, width=1.5, smooth=True)

        # ── Peak marker ──────────────────────────────────────────────────────
        peak_i   = max(range(n_steps), key=lambda i: alts[i])
        peak_alt = alts[peak_i]
        peak_x   = ix(peak_i)
        peak_y   = clamp_y(iy(peak_alt))
        ph_val   = int(times_h[peak_i]) % 24
        pm_val   = int((times_h[peak_i] % 1) * 60)

        ref_y = iy(_min_alt) if y_min <= _min_alt <= y_max else iy(0)
        canvas.create_line(peak_x, peak_y, peak_x, ref_y,
                           fill="#886600", width=1, dash=(2, 4))
        canvas.create_oval(peak_x - 6, peak_y - 6, peak_x + 6, peak_y + 6,
                           fill="#332200", outline="#ffcc00", width=2)
        canvas.create_oval(peak_x - 3, peak_y - 3, peak_x + 3, peak_y + 3,
                           fill="#ffff00", outline="")

        label  = f"▲ {peak_alt:.0f}°  @  {ph_val:02d}:{pm_val:02d}"
        left_half = peak_x < lm + pw * 0.65
        ox     = 9 if left_half else -9
        # A label drawn above the marker needs ~14px; when the peak is
        # that close to the plot top it would ride up into the chart title
        # (high-altitude targets), so put it below the marker instead.
        if peak_y - 8 - 14 < tm:
            anchor = "nw" if left_half else "ne"
            ly = peak_y + 8
        else:
            anchor = "sw" if left_half else "se"
            ly = peak_y - 8
        canvas.create_text(peak_x + ox + 1, ly + 1, text=label,
                           fill="#000000", font=("Helvetica", 9, "bold"), anchor=anchor)
        canvas.create_text(peak_x + ox,     ly,     text=label,
                           fill="#ffee44",  font=("Helvetica", 9, "bold"), anchor=anchor)

        # ── Border & title ───────────────────────────────────────────────────
        canvas.create_rectangle(lm, tm, lm + pw, tm + ph, outline="#334455", width=1)
        common = t['common'].split(';')[0].strip() if t.get('common') else ""
        title  = f"{t['id']}" + (f"  —  {common}" if common else "") + "  │  Tonight's Imaging Window"
        canvas.create_text(lm + pw // 2, 4, text=title,
                           fill=fg_main, font=("Helvetica", 10, "bold"), anchor="n")
        canvas.create_text(10, tm + ph // 2, text="Alt\n(°)",
                           fill=fg_main, font=("Helvetica", 9, "bold"), anchor="center", justify="center")

        # Store chart geometry so the hover handler can interpolate time/altitude
        self._chart_meta = {
            "lm": lm, "tm": tm, "pw": pw, "ph": ph,
            "y_min": y_min, "y_range": y_range,
            "times_h": times_h, "alts": alts,
            "scan_start_localh": scan_start_localh,
            "total_jd_h": total_jd * 24.0,
        }

    # ═══════════════════════════════════════════════════════════════════
    # FOV OVERLAY — DSS thumbnail with draggable sensor frame
    # ═══════════════════════════════════════════════════════════════════

    def _dss_wait_begin(self, w):
        """Start a new fetch on wait-state ``w``; returns its token."""
        w.token += 1
        self._dss_wait_stop(w)
        w.fast_ready = None
        w.canceled = False
        return w.token

    def _dss_wait_stop(self, w):
        """Stop ``w``'s spinner/elapsed-timer redraw loop. Idempotent."""
        if w.after_id is not None:
            try:
                self.root.after_cancel(w.after_id)
            except Exception:
                pass
            w.after_id = None

    def _dss_run_lanes(self, t, fast_lane, slow_lane, w, token, show, fail):
        """Start the DSS fetch lanes for one request (see _dss_fetch_plan).

        Narrow field (``slow_lane`` is None): one lane, ``show(img, deg)``
        or ``fail()`` when it finishes. Wide field: the fast and slow lanes
        run CONCURRENTLY — the slow lane is the real request, the fast lane
        is what "Show 5° field instead" (and a slow-lane failure) falls back
        to. ``show``/``fail`` do their own staleness checks."""
        if slow_lane is None:
            threading.Thread(target=self._fetch_dss_lane,
                             args=(t, fast_lane, show, fail), daemon=True).start()
            return

        def _fast_success(img, deg):
            if token != w.token:
                return  # superseded by a newer fetch
            w.fast_ready = (img, deg)
            if w.canceled:
                show(img, deg)

        def _fast_failed():
            if token == w.token and w.canceled:
                fail()  # user asked for the small field and even that failed

        def _slow_failed():
            if w.fast_ready is not None:
                show(*w.fast_ready)
            else:
                fail()

        threading.Thread(target=self._fetch_dss_lane,
                         args=(t, fast_lane, _fast_success, _fast_failed), daemon=True).start()
        threading.Thread(target=self._fetch_dss_lane,
                         args=(t, [slow_lane], show, _slow_failed), daemon=True).start()

    def _dss_wait_draw(self, w, cv, cw, ch, on_cancel):
        """Draw one frame of the wide-field wait screen on canvas ``cv``:
        spinner, message, elapsed timer and — unless already canceled — a
        'Show 5° field instead' pill that calls ``on_cancel``."""
        cv.delete("all")
        cv.create_rectangle(0, 0, cw, ch, fill="#0a1420", outline="")

        cx, cy = cw // 2, ch // 2 - 22
        r = 17
        w.angle = (w.angle + 24) % 360
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#1e2d3e", width=3)
        cv.create_arc(cx - r, cy - r, cx + r, cy + r, start=w.angle, extent=100,
                      style="arc", outline="#38bdf8", width=3)

        if w.canceled:
            msg = "Fetching 5° field…"
            sub1 = "showing that instead of the full"
            sub2 = f"{w.survey_deg:.1f}° field"
        else:
            msg = "Fetching wide field…"
            sub1 = f"{w.target_id} needs a {w.survey_deg:.1f}° image —"
            sub2 = "this can take up to 90s"

        cv.create_text(cx, cy + 32, text=msg, fill="#ffffff", font=("Helvetica", 10, "bold"))
        cv.create_text(cx, cy + 49, text=sub1, fill="#7f93a6", font=("Helvetica", 8))
        cv.create_text(cx, cy + 62, text=sub2, fill="#7f93a6", font=("Helvetica", 8))
        elapsed = int(time.monotonic() - w.start_ts)
        cv.create_text(cx, cy + 79, text=f"{elapsed}s elapsed", fill="#4a6478", font=("Helvetica", 8))

        if not w.canceled:
            pill_id = cv.create_text(cx, cy + 101, text="Show 5° field instead",
                                     fill="#aaddff", font=("Helvetica", 8, "bold"))
            bbox = cv.bbox(pill_id)
            if bbox:
                pad = 6
                bg_id = cv.create_rectangle(bbox[0] - pad, bbox[1] - 4, bbox[2] + pad, bbox[3] + 4,
                                            fill="#182636", outline="#2a3f55")
                cv.tag_lower(bg_id, pill_id)
                for item in (bg_id, pill_id):
                    cv.tag_bind(item, "<Button-1>", lambda e: on_cancel())
                    cv.tag_bind(item, "<Enter>", lambda e: cv.configure(cursor="hand2"))
                    cv.tag_bind(item, "<Leave>", lambda e: cv.configure(cursor=""))

    def _dss_wait_cancel(self, w, token, show):
        """'Show 5° field instead': stop waiting on the slow lane and show
        the fast lane's image as soon as it's available (now, if it already
        landed; otherwise the fast lane shows it on arrival)."""
        if token != w.token:
            return
        w.canceled = True
        if w.fast_ready is not None:
            show(*w.fast_ready)

    def fetch_thumbnail(self, target_info, fov_w_deg, fov_h_deg):
        """Fetch a DSS image sized to show the FOV in context, then overlay the sensor frame.

        Stale-result guard: the image is fetched on a background thread, and
        the user may switch targets before the download completes.
        ``_show_dss_result``/``_show_fov_error`` check that
        ``self.current_target_info`` still matches the fetched target, AND
        that ``self._fov_wait.token`` still matches this call's token, before
        touching the canvas.

        A wide FOV that needs the slow lane gets an explicit wait screen
        (spinner, elapsed time, "Show 5° field instead") rather than the small
        fast-lane image, which could be mistaken for a clipped final result.
        """
        if not self._frame_view_open():
            return   # the Frame dialog closed before this deferred fetch fired
        target_id = target_info['id']
        self._fov_widen_wait.token += 1      # a wider-field fetch for the old view is moot
        self._fov_widen_busy = None
        if self._fov_widen_pill is not None:
            self._fov_widen_pill.place_forget()

        # Survey size: show enough sky so the FOV fits with some padding.
        survey_size = _dss_survey_size_deg(fov_w_deg, fov_h_deg)
        fast_lane, slow_lane = _dss_fetch_plan(survey_size)

        w = self._fov_wait
        token = self._dss_wait_begin(w)
        self._fov_offline = False
        if slow_lane is not None:
            w.target_id = target_id
            w.survey_deg = survey_size
            w.start_ts = time.monotonic()
            w.angle = 0
            self._draw_fov_wait_frame(token)
        self._dss_run_lanes(
            target_info, fast_lane, slow_lane, w, token,
            lambda img, deg: self._show_dss_result(target_id, img, deg, token),
            lambda: self._show_fov_error(target_id, token))

    def _fetch_dss_lane(self, target, lane_attempts, on_success, on_all_failed):
        """Run one DSS fetch lane (an ordered list of (size_deg, timeout_s)
        attempts) on a background thread, trying each size until one
        succeeds. Pure I/O + Tk-safe callback scheduling — does no direct
        Tk calls itself, so it's safe to run from any thread.

        ``target`` is the target record.  SkyView is asked for the image by
        its J2000 coordinates, not its name: a name makes SkyView resolve it
        through SIMBAD/NED, which fails outright for custom targets (sky-map
        fields like "Field J0536-0513" come back as an HTML error page) and,
        for catalog objects, can center the image on SIMBAD's position rather
        than the catalog position the framing overlay and NINA export use.

        ``on_success(img, fetched_deg)`` / ``on_all_failed()`` are invoked
        on the main thread via ``root.after(0, ...)``.
        """
        target_id = target["id"]
        position = f"{float(target['ra_deg']) % 360.0:.6f},{float(target['dec_deg']):.6f}"
        for size_deg, timeout_s in lane_attempts:
            try:
                pixels = 600  # fetch high-res, we'll downscale
                url = (
                    f"https://skyview.gsfc.nasa.gov/current/cgi/runquery.pl"
                    f"?Survey=DSS2+Red&Position={urllib.request.quote(position)}"
                    f"&Coordinates=J2000"
                    f"&Size={size_deg:.4f}&Pixels={pixels}&Return=GIF&Catalog=none"
                )
                req = urllib.request.Request(url, headers={"User-Agent": f"LightbucketAstroPlanner/{__version__}"})
                with _urlopen(req, timeout_s, insecure_fallback=True) as resp:
                    raw = resp.read()

                # SkyView returns HTTP 200 with an HTML error/warning page
                # (not a GIF) for a request it can't honor — e.g. a size it
                # won't build, or a malformed query — so a successful HTTP
                # fetch does NOT by itself mean we got a real image.
                # Image.open() is what actually proves it, and its
                # exception (below) is what tells us which case this was.
                img = Image.open(io.BytesIO(raw)).convert("RGB")
                print(f"[DSS fetch] {target_id}: {size_deg:.2f}° request OK "
                      f"— {len(raw)} bytes → {img.size[0]}x{img.size[1]}px image")
                self.root.after(0, lambda img=img, deg=size_deg: on_success(img, deg))
                return
            except Exception as exc:
                # Diagnostic only — printed to the console (visible when
                # running the .py directly) so a report like "still
                # clipped" can be tied to a concrete cause (timeout vs.
                # SkyView rejecting the size vs. something else) instead of
                # guessed at again.
                print(f"[DSS fetch] {target_id}: {size_deg:.2f}° request FAILED "
                      f"(timeout={timeout_s}s): {exc!r}")
                continue  # slow/failed — fall through to this lane's next size
        self.root.after(0, on_all_failed)

    def _show_dss_result(self, target_id, img, fetched_deg, token):
        """Cache and display a fetched DSS image — the shared landing
        point for every fetch_thumbnail() path (narrow-FOV single lane,
        wide-FOV fast lane, wide-FOV slow lane, and the post-cancel
        fast-lane fallback)."""
        cur = self.current_target_info
        if cur is None or cur.get("id") != target_id:
            return  # user moved to a different target while this was in flight
        if token != self._fov_wait.token:
            return  # superseded by a newer fetch_thumbnail() call
        # The fast and slow lanes race — don't let a smaller result that
        # happens to land SECOND clobber a bigger one already on screen
        # (matters if the slow lane wins the race, then the fast lane's
        # own late callback still fires). Scoped to THIS token only: once
        # token == self._fov_wait.token (checked above), any result here
        # belongs to the current fetch_thumbnail() call, but the currently
        # cached image may be a leftover from an EARLIER call (a different
        # rig/FOV) — comparing sizes against that stale image would wrongly
        # suppress a legitimately smaller new result (e.g. switching from a
        # wide rig to a narrow one), which looked like the fetch hanging.
        cur_deg = self._cached_dss_survey_deg
        if (self._fov_result_token == token and cur_deg is not None
                and fetched_deg < cur_deg):
            return
        self._dss_wait_stop(self._fov_wait)
        self._cached_dss_img = img
        self._cached_dss_target = target_id
        self._cached_dss_survey_deg = fetched_deg
        self._fov_result_token = token
        if not self._frame_view_open():
            # Dialog closed while this was downloading: keep the image
            # cached (reopening the same target shows it instantly) but
            # leave any staged framing restore for the next open.
            return
        self._apply_pending_frame_restore(target_id, fetched_deg)
        self._draw_fov_overlay(img, fetched_deg, target_id)

    def _preview_size(self):
        """(width, height) of the FOV preview canvas, safe before it's on
        screen.  Tk reports 1×1 for a widget that isn't mapped yet (1, not 0,
        so the old ``winfo_width() or 240`` never fell back).  On Windows the
        Frame dialog is often not mapped yet when its first analysis runs,
        which turned a restored pan into a near-zero pixel offset.  Falls
        back to the canvas's configured size, then 240."""
        c = self.preview_canvas
        if not self._frame_view_open():
            return self._FRAME_FOV_PX, self._FRAME_FOV_PX
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 1 or h <= 1:
            try:
                if w <= 1:
                    w = int(float(c.cget("width")))
                if h <= 1:
                    h = int(float(c.cget("height")))
            except (tk.TclError, ValueError):
                pass
        return (w if w > 1 else 240), (h if h > 1 else 240)

    def _skymap_log(self, msg):
        """Append a line to skymap.log in the app's data folder — the trail
        of sky-map hand-offs and Frame-dialog restores.  The packaged Windows
        build has no console, so this is where those events can be checked."""
        try:
            path = self.data_path.parent / "skymap.log"
            if path.exists() and path.stat().st_size > 256 * 1024:
                path.write_text("", encoding="utf-8")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n")
        except Exception:
            pass

    def _saved_plan_framing(self, target_id, scope, camera):
        """The plan row holding this target's saved framing (a pan and/or a
        rotation), or None.  Prefers this rig + the active filter mode, then
        any filter on this rig (an LRGB row and an Ha row of one target point
        the same way), then the most recent framed row on ANY rig — a
        framing's center and PA are sky positions, valid whatever rig opens
        the dialog (e.g. the sky map was opened with a different active rig
        than the Frame dialog uses)."""
        framed = [pe for pe in self._plan_entries
                  if pe["target_id"] == target_id
                  and (pe.get("rotation_angle") or pe.get("framed_ra_deg") is not None)]
        if not framed:
            return None
        fm = self.filter_mode.get()
        same_rig = [pe for pe in framed if pe.get("scope") == scope and pe.get("camera") == camera]
        if same_rig:
            return next((pe for pe in same_rig if pe.get("filter_mode") == fm), same_rig[0])
        return framed[-1]

    @staticmethod
    def _frame_restore_from(t, pe):
        """Staged-restore dict for _apply_pending_frame_restore from a plan row."""
        return {
            "target_id":      t['id'],
            "ra0_deg":        t['ra_deg'],
            "dec0_deg":       t['dec_deg'],
            "framed_ra_deg":  pe.get("framed_ra_deg"),
            "framed_dec_deg": pe.get("framed_dec_deg"),
            "rotation_angle": pe.get("rotation_angle", 0.0) or 0.0,
        }

    def _apply_pending_frame_restore(self, target_id, survey_deg, consume=True):
        """Restore a previously-saved pan/rotation staged by
        _analyze_framing_impl's reset branch, now that the DSS fetch has
        landed and the survey size (needed to convert the saved RA/Dec back
        into pixels) is finally known. Consumes (clears) the staged restore
        either way, so it's never mistakenly reapplied to a later, unrelated
        fetch for a different target.  ``consume=False`` applies it early
        (at an estimated survey size) and leaves it staged for the image.

        Also remembers the restore in ``_restored_framing`` together with the
        pixel pan it produced: while the pan is untouched, _framed_center
        returns the saved center exactly — no pixel round trip, and no
        dependence on a DSS image having loaded."""
        pending = getattr(self, "_pending_frame_restore", None)
        if consume:
            self._pending_frame_restore = None
        if pending is None or pending["target_id"] != target_id:
            return
        self._restored_framing = dict(pending, off_x=0.0, off_y=0.0, survey_deg=survey_deg)

        self._fov_angle = self._screen_to_sky_pa(pending["rotation_angle"])
        self._set_frame_label("rot", f"{pending['rotation_angle']:.1f}°")

        framed_ra, framed_dec = pending["framed_ra_deg"], pending["framed_dec_deg"]
        if framed_ra is None or framed_dec is None:
            return  # rotation-only framing — no pan to restore

        # Inverse of _framed_center: recover the pixel pan that would have
        # produced this saved (framed_ra, framed_dec) from the catalog
        # center, using the now-known survey size and current canvas/zoom —
        # same px_per_deg source of truth _framed_center/_draw_fov_overlay
        # already share.
        zoom       = getattr(self, "_zoom_level", 1.0) or 1.0
        canvas_w   = self._preview_size()[0]
        deg_per_px = survey_deg / (canvas_w * zoom)
        if deg_per_px <= 0:
            return

        ra0_deg, dec0_deg = pending["ra0_deg"], pending["dec0_deg"]
        d_north_deg = framed_dec - dec0_deg
        d_ra_deg    = ((framed_ra - ra0_deg + 540.0) % 360.0) - 180.0  # shortest signed delta
        cos_dec     = math.cos(math.radians(dec0_deg))
        d_east_deg  = d_ra_deg * cos_dec

        self._fov_offset_x = -d_east_deg / deg_per_px
        self._fov_offset_y = -d_north_deg / deg_per_px
        self._restored_framing.update(off_x=self._fov_offset_x, off_y=self._fov_offset_y)

    def _show_fov_error(self, target_id, token):
        """Show the geometric-ellipse fallback — every lane relevant to
        this fetch has now failed with nothing to show."""
        cur = self.current_target_info
        if cur is None or cur.get("id") != target_id:
            return
        if token != self._fov_wait.token:
            return
        self._dss_wait_stop(self._fov_wait)
        if self._frame_view_open():
            self._fov_image_error()

    def _draw_fov_wait_frame(self, token):
        """Draw one wait-screen frame on the Frame dialog's canvas and
        reschedule itself; stops once superseded or the dialog closes."""
        w = self._fov_wait
        if token != w.token:
            return
        cur = self.current_target_info
        if cur is None or cur.get("id") != w.target_id:
            return
        if not self._frame_view_open():
            self._dss_wait_stop(w)
            return
        cw, ch = self._preview_size()[0], self._preview_size()[1]
        self._dss_wait_draw(w, self.preview_canvas, cw, ch,
                            lambda t=token: self._fov_wait_cancel(t))
        w.after_id = self.root.after(90, lambda: self._draw_fov_wait_frame(token))

    def _fov_wait_cancel(self, token):
        """'Show 5° field instead' on the Frame dialog's wait screen."""
        w = self._fov_wait
        self._dss_wait_cancel(
            w, token, lambda img, deg: self._show_dss_result(w.target_id, img, deg, token))

    def _draw_fov_overlay(self, dss_img, survey_deg, target_id):
        """Scale DSS image to the canvas and draw the sensor FOV rectangle (with pan/rotate) on top."""
        if not self._frame_view_open():
            return
        cw = self._preview_size()[0]
        ch = self._preview_size()[1]

        # Zoom ≥ 1 crops into the image; below 1 the whole image shrinks
        # onto a dark backdrop (see _zoom_compose).
        zoom = _clamp_zoom(self._zoom_level)
        dss_resized, img_box = _zoom_compose(dss_img, zoom, cw, ch)
        if getattr(self, "night_mode", False):
            dss_resized = self._night_sky_image(dss_resized)
        photo = ImageTk.PhotoImage(dss_resized)
        self._fov_photo = photo

        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(0, 0, anchor="nw", image=photo)
        if zoom < 1.0:
            self._draw_image_edge(self.preview_canvas, img_box, survey_deg)

        px_per_deg = cw / survey_deg * zoom

        if self._fov_params:
            fw, fh, t_maj, t_min = self._fov_params
            rw = fw * px_per_deg / 2
            rh = fh * px_per_deg / 2

            cx = cw / 2 + self._fov_offset_x
            cy = ch / 2 + self._fov_offset_y

            angle_rad = math.radians(self._fov_angle)
            cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)

            def rot(dx, dy):
                return cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a

            corners = [rot(-rw, -rh), rot(+rw, -rh), rot(+rw, +rh), rot(-rw, +rh)]
            self._fov_corners = corners  # save for hit-testing

            flat = [coord for pt in corners for coord in pt]
            self.preview_canvas.create_polygon(flat, outline="white", fill="", width=2, dash=(6, 3))

            # Corner grab handles — filled circles
            hr = 6  # handle radius
            for px, py in corners:
                self.preview_canvas.create_oval(px-hr, py-hr, px+hr, py+hr,
                                                outline="yellow", fill="#333300", width=2)

            # Crosshair at FOV center
            arm = 8
            self.preview_canvas.create_line(cx-arm, cy, cx+arm, cy, fill="yellow", width=1)
            self.preview_canvas.create_line(cx, cy-arm, cx, cy+arm, fill="yellow", width=1)

        fits = self._fov_params and self._fov_params[0] >= self._fov_params[2] and self._fov_params[1] >= self._fov_params[3]
        # "img N.N°" is the actual sky field the DISPLAYED picture covers —
        # separate from the ✅/❌ above, which is about whether the sensor
        # frame contains the TARGET's own angular size. When the frame
        # overlay itself runs off the edge of the picture, this number is
        # what to check: if it's smaller than expected, a large request
        # fell back to a smaller one (see the [DSS fetch] console log for
        # why) rather than the frame math being wrong.
        fit_txt = '✅ fits' if fits else '❌ too big'
        t_cur = self.current_target_info
        if self._fov_params and t_cur is not None and t_cur.get("id") == target_id:
            fr = self._target_framing(t_cur, self._fov_params[0], self._fov_params[1])
            fit_txt = (f"✅ fits · {fr['span_pct']:.0f}% span" if fr["fits"]
                       else "❌ too big")
        view_txt = f" · view {survey_deg / zoom:.1f}°" if zoom < 1.0 else ""
        label = (f"{target_id}  {fit_txt}  ·  "
                 f"PA {self._screen_to_sky_pa(self._fov_angle):.1f}°  ·  img {survey_deg:.1f}°{view_txt}")
        self.preview_canvas.create_text(cw//2+1, ch-9,  text=label, fill="black", font=("Helvetica", 8, "bold"))
        self.preview_canvas.create_text(cw//2,   ch-10, text=label, fill="white", font=("Helvetica", 8, "bold"))
        self._fov_update_widen_pill(px_per_deg, survey_deg)

    def _draw_image_edge(self, cv, box, deg):
        """Dashed outline + small label marking where a shrunken (zoom < 1)
        sky image ends, so the empty margin isn't mistaken for dark sky."""
        nm = getattr(self, "night_mode", False)
        col = "#992211" if nm else "#38bdf8"
        x0, y0, x1, y1 = box
        cv.create_rectangle(x0, y0, x1 - 1, y1 - 1, outline=col, dash=(3, 4), width=1)
        cv.create_text(x0 + 4, y1 + 3, text=f"image edge · {deg:.1f}°", anchor="nw",
                       fill=col, font=("Helvetica", 8))

    def _style_widen_pill(self, pill, text, busy=False):
        """Show the "⤢ Load N° field" pill with day/night colors."""
        nm = getattr(self, "night_mode", False)
        if nm:
            bg, fg, edge = "#1a0000", "#cc0000", "#661111"
        else:
            bg, fg, edge = "#0d1620", ("#7eb8d4" if busy else "#e8eef4"), "#38bdf8"
        pill.config(text=text, bg=bg, fg=fg, highlightbackground=edge,
                    highlightcolor=edge, cursor="watch" if busy else "hand2")

    def _fov_widen_needed(self, px_per_deg=None, survey_deg=None):
        """Span (deg) a wider image needs to cover the Frame view and the
        whole frame, or None when the current image already does."""
        if not self._frame_view_open() or getattr(self, "_fov_offline", False):
            return None
        survey_deg = survey_deg or self._cached_dss_survey_deg
        if not survey_deg or self._cached_dss_img is None or not self._fov_corners:
            return None
        cw, ch = self._preview_size()
        ppd = px_per_deg or cw / survey_deg * _clamp_zoom(self._zoom_level)
        span = _widen_span(self._fov_corners, cw / 2, ch / 2, cw / 2, ppd)
        if span <= survey_deg * 1.01 or survey_deg >= WIDEN_CAP * 0.99:
            return None
        return min(WIDEN_CAP, span * WIDEN_PAD)

    def _fov_update_widen_pill(self, px_per_deg=None, survey_deg=None):
        """Show / hide the Frame dialog's widen pill for the current view."""
        pill = self._fov_widen_pill
        if pill is None:
            return
        if getattr(self, "_fov_widen_busy", None) == self._fov_widen_wait.token:
            return                                   # a fetch is running — leave "loading…"
        span = self._fov_widen_needed(px_per_deg, survey_deg)
        cw, ch = self._preview_size()
        if span is not None:
            self._fov_pill_mode = "widen"
            self._style_widen_pill(pill, f"⤢ Load {span:.1f}° field")
        elif self._fov_corners and _points_off_view(self._fov_corners, cw, ch):
            self._fov_pill_mode = "fit"           # off screen, still on the image
            self._style_widen_pill(pill, "⊡ Fit to frame")
        else:
            self._fov_pill_mode = None
            pill.place_forget()
            return
        pill.place(in_=self.preview_canvas, relx=1.0, x=-8, y=8, anchor="ne")

    def _fov_pill_click(self):
        """The Frame pill: Fit when the frame is just off screen, else load
        a wider field."""
        if getattr(self, "_fov_pill_mode", None) == "fit":
            self._fov_fit()
        else:
            self._fov_widen()

    def _fov_widen(self):
        """Fetch a wider image for the Frame dialog in the background and
        swap it in at the same on-screen scale."""
        span = self._fov_widen_needed()
        pill = self._fov_widen_pill
        t = self.current_target_info
        if span is None or pill is None or t is None:
            return
        w = self._fov_widen_wait
        token = self._dss_wait_begin(w)
        self._dss_wait_begin(self._fov_wait)      # a slower original fetch can't land on top
        self._fov_widen_busy = token
        self._style_widen_pill(pill, f"⟳ loading {span:.1f}° field…", busy=True)
        fast_lane, slow_lane = _dss_fetch_plan(span)
        target_id = t["id"]
        w.target_id, w.survey_deg = target_id, span
        self._dss_run_lanes(t, fast_lane, slow_lane, w, token,
                            lambda img, deg: self._fov_widen_landed(target_id, token, img, deg),
                            lambda: self._fov_widen_failed(token))

    def _fov_widen_landed(self, target_id, token, img, deg):
        """A wider Frame image arrived: show it whole (zoom 1.0×). Pixels
        per degree go from width/old×zoom to width/new, so the pan scales
        by old/(new×zoom) and the frame stays on the same stars."""
        if token != self._fov_widen_wait.token or not self._frame_view_open():
            return
        cur = self.current_target_info
        if cur is None or cur.get("id") != target_id:
            return
        old = self._cached_dss_survey_deg
        self._fov_widen_busy = None
        if not old or deg <= old * 1.01:
            self._fov_widen_failed(token, "⚠ no wider field available")
            return
        k = old / (deg * (self._zoom_level or 1.0))
        self._zoom_level = 1.0
        self._fov_offset_x *= k
        self._fov_offset_y *= k
        r = getattr(self, "_restored_framing", None)
        if r:
            r["off_x"] *= k
            r["off_y"] *= k
        self._cached_dss_img = img
        self._cached_dss_target = target_id
        self._cached_dss_survey_deg = deg
        self._fov_result_token = None
        self._set_frame_label("zoom", _zoom_text(self._zoom_level))
        self._redraw_fov_overlay()

    def _fov_widen_failed(self, token, text="⚠ wider field failed — retry"):
        """The wider-field fetch came back empty: say so on the pill."""
        if token != self._fov_widen_wait.token or self._fov_widen_pill is None:
            return
        self._fov_widen_busy = None
        self._style_widen_pill(self._fov_widen_pill, text)

    def _fov_fit(self):
        """⊡ Fit — zoom so the whole frame is on screen."""
        if not self._frame_view_open() or not self._fov_corners:
            return
        cw, ch = self._preview_size()
        z = _fit_zoom(self._fov_corners, cw / 2, ch / 2, self._zoom_level, cw / 2, ch / 2)
        self._apply_zoom(z / self._zoom_level)

    # --- Pan / rotate helpers ---

    def _fov_corner_hit(self, x, y, radius=12):
        """Return index of corner within radius of (x,y), or None."""
        for i, (cx, cy) in enumerate(self._fov_corners):
            if math.hypot(x - cx, y - cy) <= radius:
                return i
        return None

    def _fov_center(self):
        """Return the current (x, y) center of the FOV overlay on the preview canvas."""
        cw = self._preview_size()[0]
        ch = self._preview_size()[1]
        return cw / 2 + self._fov_offset_x, ch / 2 + self._fov_offset_y

    @staticmethod
    def _screen_to_sky_pa(screen_angle):
        """Convert the FOV box's on-screen rotation to NINA's sky position angle.

        The framing box is drawn with a standard rotation matrix on a y-down
        canvas, so a positive ``_fov_angle`` rotates the box *clockwise* on the
        North-up / East-left DSS preview.  NINA — like the IAU position-angle
        convention — measures PA *counter-clockwise*, from North through East,
        starting from 0 with the frame upright (North up).

        Our box is also upright at ``_fov_angle == 0``, so the two conventions
        share a zero and differ only in handedness: ``(360 - angle) % 360``
        (equivalently ``-angle`` mod 360) flips the direction while keeping the
        zeros aligned.  An earlier calibration used ``180 - angle``, which fit a
        single eyeballed test (app 55 ~ NINA 125) only because a rectangular
        sensor frames identically at PA and PA+180 — so visual matching could
        not distinguish 125 from 305 (= 360 - 55).  The upright zero point is
        what actually pins it down: both tools read 0 there.

        This is the single place the conversion lives; the mapping is its own
        inverse, so the same call converts a sky PA back to the screen angle.
        """
        return (360.0 - screen_angle) % 360.0

    def _framed_center(self, ra0_deg, dec0_deg):
        """Return (ra_deg, dec_deg) of the FOV box center after any pan.

        The preview maps sky to canvas as px_per_deg = canvas_width / survey_deg
        * zoom, and the pan is accumulated in canvas pixels (self._fov_offset_x/y).
        Reads the Frame dialog's live canvas width (_preview_size) — same
        source of truth
        ``_draw_fov_overlay``/``_fov_center`` use, so all three always agree on
        the same pixel scale.  SkyView DSS2 images are North-up / East-left, so
        screen +x is West and screen +y is South.  The box center is positioned
        before the box rotation is applied, so the rotation angle is not needed
        here.

        Falls back to the catalog center when there is no pan or the survey
        scale is unknown.
        """
        offset_x   = getattr(self, "_fov_offset_x", 0.0) or 0.0
        offset_y   = getattr(self, "_fov_offset_y", 0.0) or 0.0
        survey_deg = getattr(self, "_cached_dss_survey_deg", None)
        zoom       = getattr(self, "_zoom_level", 1.0) or 1.0

        # A saved framing was restored for this target and the pan hasn't
        # been touched since: that saved center, exactly.  (Independent of
        # whether — or at what scale — a DSS image loaded.)
        r = getattr(self, "_restored_framing", None)
        if (r and r.get("framed_ra_deg") is not None
                and abs(r["ra0_deg"] - ra0_deg) < 1e-9 and abs(r["dec0_deg"] - dec0_deg) < 1e-9):
            if abs(offset_x - r["off_x"]) < 0.5 and abs(offset_y - r["off_y"]) < 0.5:
                return r["framed_ra_deg"], r["framed_dec_deg"]
            if not survey_deg or self._cached_dss_target != r["target_id"]:
                survey_deg = r["survey_deg"]      # panned before any image landed

        # No pan, or no scale to convert pixels to degrees -> catalog center.
        if (offset_x == 0.0 and offset_y == 0.0) or not survey_deg:
            return ra0_deg, dec0_deg

        canvas_w    = self._preview_size()[0]
        deg_per_px  = survey_deg / (canvas_w * zoom)
        d_east_deg  = -offset_x * deg_per_px   # screen +x (right) = West  = -East
        d_north_deg = -offset_y * deg_per_px   # screen +y (down)  = South = -North

        framed_dec = max(-90.0, min(90.0, dec0_deg + d_north_deg))
        cos_dec    = math.cos(math.radians(dec0_deg))
        if abs(cos_dec) < 1e-6:                # guard near the poles
            framed_ra = ra0_deg % 360.0
        else:
            framed_ra = (ra0_deg + d_east_deg / cos_dec) % 360.0
        return framed_ra, framed_dec

    def _fov_mouse_down(self, event):
        """Begin a pan or rotate drag — picks rotate if the mouse is over a corner handle."""
        if self._fov_corners and self._fov_corner_hit(event.x, event.y) is not None:
            # Rotate mode: record the angle from FOV center to mouse at drag start
            cx, cy = self._fov_center()
            self._drag_mode = 'rotate'
            self._rotate_start_angle = math.degrees(math.atan2(event.y - cy, event.x - cx))
            self._rotate_fov_start = self._fov_angle
        else:
            # Pan mode
            self._drag_mode = 'pan'
            self._drag_start = (event.x, event.y)

    def _fov_mouse_drag(self, event):
        """Update pan offset or rotation angle based on the current drag mode."""
        if self._drag_mode == 'pan' and self._drag_start:
            dx = event.x - self._drag_start[0]
            dy = event.y - self._drag_start[1]
            self._fov_offset_x += dx
            self._fov_offset_y += dy
            self._drag_start = (event.x, event.y)
            self._redraw_fov_overlay()
        elif self._drag_mode == 'rotate':
            cx, cy = self._fov_center()
            current_angle = math.degrees(math.atan2(event.y - cy, event.x - cx))
            delta = current_angle - self._rotate_start_angle
            self._fov_angle = (self._rotate_fov_start + delta) % 360
            self._set_frame_label("rot", f"{self._screen_to_sky_pa(self._fov_angle):.1f}°")
            self._redraw_fov_overlay()

    def _fov_mouse_up(self, event):
        """End the current pan/rotate drag."""
        self._drag_mode = None
        self._drag_start = None

    def _fov_mouse_hover(self, event):
        """Change cursor to indicate grab handles."""
        if not self._frame_view_open():
            return
        if self._fov_corners and self._fov_corner_hit(event.x, event.y) is not None:
            self.preview_canvas.config(cursor="exchange")
        else:
            self.preview_canvas.config(cursor="fleur")

    def _apply_zoom(self, factor):
        """Multiply zoom by factor, clamp to ZOOM_MIN–ZOOM_MAX, then redraw.

        The pan scales with the zoom (about the preview center), so a
        dragged frame stays on the same patch of sky — before, the pan
        stayed in pixels and zooming slid the frame across the stars."""
        old = self._zoom_level or 1.0
        self._zoom_level = _clamp_zoom(old * factor)
        k = self._zoom_level / old
        self._fov_offset_x *= k
        self._fov_offset_y *= k
        r = getattr(self, "_restored_framing", None)
        if r:          # keep "pan untouched since the restore" recognizable
            r["off_x"] *= k
            r["off_y"] *= k
        self._set_frame_label("zoom", _zoom_text(self._zoom_level))
        self._redraw_fov_overlay()

    def _fov_mousewheel(self, event):
        """Zoom on scroll wheel (cross-platform)."""
        if event.num == 4 or (hasattr(event, 'delta') and event.delta > 0):
            self._apply_zoom(1.25)
        else:
            self._apply_zoom(1 / 1.25)

    def _reset_fov_framing(self):
        """Reset the FOV overlay to centered, no rotation, 1× zoom."""
        self._fov_offset_x = 0.0
        self._fov_offset_y = 0.0
        self._fov_angle    = 0.0
        self._zoom_level   = 1.0
        self._set_frame_label("rot", f"{self._screen_to_sky_pa(0.0):.1f}°")
        self._set_frame_label("zoom", "1.0×")
        self._redraw_fov_overlay()

    def _redraw_fov_overlay(self):
        """Redraw the overlay using the cached DSS image (no network call),
        or the geometric view when the image couldn't be fetched."""
        if getattr(self, "_fov_offline", False) and self._frame_view_open():
            self._draw_fov_geometric()
            return
        if self._cached_dss_img is not None and self._cached_dss_target is not None:
            self._draw_fov_overlay(self._cached_dss_img, self._cached_dss_survey_deg,
                                   self._cached_dss_target)

    def _fov_image_error(self):
        """Display 'DSS image unavailable' fallback on the preview canvas."""
        if not self._frame_view_open():
            return
        self._fov_offline = True
        self._draw_fov_geometric()

    def _draw_fov_geometric(self):
        """Offline Frame view: the target outline at its catalog angle and
        the sensor frame at the current rotation, at true relative scale.
        Corner handles are kept so rotating still works without an image."""
        cv = self.preview_canvas
        cw, ch = self._preview_size()
        nm = self.night_mode
        cv.delete("all")
        cv.configure(bg="#0b0000" if nm else "black")
        if self._fov_widen_pill is not None:
            self._fov_widen_pill.place_forget()     # re-shown below for Fit if needed
        dim = "#661111" if nm else "gray"
        cv.create_text(cw // 2, 14, text="DSS image unavailable — geometric view (check network)",
                       fill=dim, font=("Helvetica", 8))
        if not self._fov_params:
            return
        fw, fh, t_maj, t_min = self._fov_params
        px = (min(cw, ch) * 0.8) / max(fw, fh, t_maj, t_min) * self._zoom_level
        t = self.current_target_info or {}
        cv.create_polygon(ellipse_points(cw / 2.0, ch / 2.0, t_maj * px, t_min * px, t.get("pos_ang")),
                          outline="#992211" if nm else "cyan", fill="", width=2, smooth=True)
        a = math.radians(self._fov_angle)
        ca, sa = math.cos(a), math.sin(a)
        rw, rh = fw * px / 2, fh * px / 2
        cx, cy = self._fov_center()          # follows pan, so corner drags pivot here
        rot = lambda dx, dy: (cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)
        corners = [rot(-rw, -rh), rot(rw, -rh), rot(rw, rh), rot(-rw, rh)]
        self._fov_corners = corners
        cv.create_polygon([c for p in corners for c in p], outline="#cc2200" if nm else "white",
                          fill="", width=2, dash=(6, 3))
        for hx, hy in corners:
            cv.create_rectangle(hx - 5, hy - 5, hx + 5, hy + 5,
                                outline="#aa4400" if nm else "yellow",
                                fill="#2a0000" if nm else "#333300", width=2)
        cv.create_text(cw // 2, ch - 12, text=f"PA {self._screen_to_sky_pa(self._fov_angle):.1f}°",
                       fill="#cc0000" if nm else "#e6edf5", font=("Helvetica", 9, "bold"))
        self._fov_update_widen_pill()

    # ═══════════════════════════════════════════════════════════════════
    # EXPLORE TAB — compare sensor FOVs of multiple rigs over one target
    # ═══════════════════════════════════════════════════════════════════
    #
    # Each press of Analyze adds the current scope/camera/reduction combo
    # as a color-coded sensor frame over a shared DSS image, all centered
    # on the target at PA 0°.  A legend card per rig doubles as the
    # visibility/remove control.  Switching targets keeps the rig stack
    # and re-frames it over the new object; when the DSS fetch fails
    # (offline), the same geometric-ellipse fallback as the Frame dialog is
    # drawn and the frames overlay it at true angular scale.

    # (color, canvas dash pattern) per slot — dash doubles as a
    # color-blind-safe secondary distinguisher.
    _EXPLORE_PALETTE = [
        ("#4ade80", None),
        ("#f59e0b", (6, 3)),
        ("#f472b6", (2, 3)),
        ("#38bdf8", None),
        ("#a78bfa", (6, 3)),
        ("#fb7185", (2, 3)),
    ]
    _EXPLORE_MAX_RIGS = 6
    _EXPLORE_CANVAS_PX = 560   # square canvas edge, px

    @staticmethod
    def _dim_hex(color, factor=0.45):
        """Return ``color`` (#rrggbb) darkened by ``factor`` — used to dim
        non-highlighted frames while hovering a legend card."""
        try:
            r = int(color[1:3], 16)
            g = int(color[3:5], 16)
            b = int(color[5:7], 16)
            return f"#{int(r*factor):02x}{int(g*factor):02x}{int(b*factor):02x}"
        except Exception:
            return color

    def setup_explore_tab(self):
        """Build the Explore tab — rig-comparison rail on the left, shared FOV canvas on the right."""
        self._explore_rigs = []          # analyzed rigs, draw order = insertion order
        self._explore_target = None      # target info dict (same shape as current_target_info)
        self._explore_view = None        # {"img": PIL|None, "deg": span, "target_id": id}
        self._explore_fetch_seq = 0      # stale-fetch guard (monotonic counter)
        self._explore_hilite = None      # key of hover-highlighted rig, or None
        self._explore_active_rig_key = None  # key of the rig whose report shows on the right
        self._explore_photo = None       # keep PhotoImage alive
        self._explore_photo_cache = None # (img ref, deg, zoom, photo, night) → avoid re-resizing per hover
        self._explore_pa_deg = 0.0       # shared NINA-style sky PA (CCW N→E); applied to every visible rig frame
        self._explore_zoom   = 1.0       # shared zoom (ZOOM_MIN–ZOOM_MAX), see _zoom_compose
        self._explore_redraw_after_id = None  # throttle guard — see _explore_schedule_redraw

        # Wide-field wait state — same idea as the Frame dialog's
        # fetch_thumbnail/_draw_fov_wait_frame: shown instead of a picture
        # while a DSS request big enough to need the "slow lane" is still
        # in flight, with a live elapsed timer and a "Show 5° field
        # instead" cancel pill drawn on the Explore canvas.
        self._explore_wait = _DssWait()
        self._explore_widen_wait = _DssWait()  # "⤢ Load wider field" fetches
        self._explore_widen_busy = None
        self._explore_frame_pts = []           # every visible frame corner (Fit / widen)
        self._explore_result_token = None  # token that produced the currently cached/
                                            # displayed image — see _explore_show_result's
                                            # size tie-break, which must only compare
                                            # results racing within the SAME _explore_fetch()
                                            # call, never against a stale image left over
                                            # from an earlier call for a different rig set
        self._explore_pan_x  = 0.0       # shared pixel pan — moves every visible frame together,
        self._explore_pan_y  = 0.0       # same as _explore_pa_deg, while the DSS image stays fixed
        self._explore_dragging = False   # click-drag on the canvas pans; rotation stays on the slider

        RAIL_BG = "#131f2e"

        outer = tk.Frame(self.tab_explore, bg="#0e1a28")
        outer.pack(fill="both", expand=True)

        # ── Left rail ─────────────────────────────────────────────────────
        rail = tk.Frame(outer, bg=RAIL_BG, width=330)   # 330: room for rig names on Windows fonts
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)

        tk.Label(rail, text="TARGET", bg=RAIL_BG, fg="#cc8833",
                 font=("Helvetica", 9, "bold")).pack(anchor="w", padx=12, pady=(12, 2))
        self.explore_search = ttk.Entry(rail, font=("Helvetica", 11))
        self.explore_search.pack(fill="x", padx=12)
        ToolTip(self.explore_search,
                "Search by catalog ID (M42, NGC 224)\nor common name (Orion Nebula).\n"
                "Respects the Plan tab's catalog filter.")
        self.explore_search.bind("<KeyRelease>", self._explore_on_search_key)
        self.explore_search.bind("<Return>",
                                 lambda e: (self._hide_suggestions(), self._explore_load_target()))
        self.explore_search.bind("<Escape>",   lambda e: self._hide_suggestions())
        self.explore_search.bind("<FocusOut>", lambda e: self.root.after(150, self._hide_suggestions))

        self._explore_target_lbl = tk.Label(rail, text="No target selected", bg=RAIL_BG,
                                            fg="#778899", font=("Helvetica", 9),
                                            anchor="w", justify="left", wraplength=302)
        self._explore_target_lbl.pack(fill="x", padx=12, pady=(3, 6))

        tk.Frame(rail, bg="#2a3642", height=1).pack(fill="x", padx=12)

        tk.Label(rail, text="RIG BUILDER", bg=RAIL_BG, fg="#cc8833",
                 font=("Helvetica", 9, "bold")).pack(anchor="w", padx=12, pady=(8, 2))
        self.explore_scope_var     = tk.StringVar()
        self.explore_camera_var    = tk.StringVar()
        self.explore_reduction_var = tk.StringVar(value="1.0×")

        self.explore_scope_dropdown = ttk.Combobox(rail, textvariable=self.explore_scope_var,
                                                   state="readonly")
        self.explore_scope_dropdown.pack(fill="x", padx=12, pady=(0, 4))
        self.explore_camera_dropdown = ttk.Combobox(rail, textvariable=self.explore_camera_var,
                                                    state="readonly")
        self.explore_camera_dropdown.pack(fill="x", padx=12, pady=(0, 4))
        self.explore_reduction_dropdown = ttk.Combobox(
            rail, textvariable=self.explore_reduction_var,
            values=REDUCTION_CHOICES,
            state="readonly")
        self.explore_reduction_dropdown.pack(fill="x", padx=12, pady=(0, 6))

        # Bortle (sky darkness) isn't part of the Rig Builder anymore — it's
        # a single global "sky conditions" setting that lives in the header
        # (see setup_header / _on_bortle_changed), and every analyzed rig's
        # report here reads that live value rather than a per-rig snapshot.

        # Filter-mode combo — only shown once a mono camera is selected
        # (mirrors the equipment drawer's filter_mode row/toggle_filter_visibility,
        # but as a separate StringVar/widget since Explore can hold several
        # rigs with different filter sets analyzed at once).
        self.explore_filter_var = tk.StringVar(value="Mono Lum")
        self.explore_filter_dropdown = ttk.Combobox(
            rail, textvariable=self.explore_filter_var,
            values=self._filter_mode_choices(), state="readonly")
        ToolTip(self.explore_filter_dropdown,
                "Filter set for this rig — narrows the\nsky-flux estimate for narrowband/LRGB")
        self.explore_camera_var.trace_add('write', self._explore_toggle_filter_visibility)

        analyze_row = tk.Frame(rail, bg=RAIL_BG)
        analyze_row.pack(fill="x", padx=12, pady=(0, 4))
        explore_analyze_btn = ttk.Button(analyze_row, text="⊕ Analyze",
                                         command=self._explore_analyze)
        explore_analyze_btn.pack(side="left", fill="x", expand=True)
        ToolTip(explore_analyze_btn,
                "Overlay this scope/camera/reducer\ncombination's sensor frame on the\n"
                "target image (max 6 rigs)")

        self._explore_rig_pick = ttk.Combobox(rail, state="readonly")
        self._explore_rig_pick.set("Add saved rig…")
        self._explore_rig_pick.pack(fill="x", padx=12, pady=(0, 8))
        self._explore_rig_pick.bind("<<ComboboxSelected>>", self._explore_saved_rig_picked)
        ToolTip(self._explore_rig_pick,
                "One-click add: applies a saved rig's\nscope/camera/reducer and analyzes it")

        tk.Frame(rail, bg="#2a3642", height=1).pack(fill="x", padx=12)

        hdr_row = tk.Frame(rail, bg=RAIL_BG)
        hdr_row.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(hdr_row, text="ANALYZED RIGS", bg=RAIL_BG, fg="#cc8833",
                 font=("Helvetica", 9, "bold")).pack(side="left")
        self._explore_clear_lbl = tk.Label(hdr_row, text="✕ clear all", bg=RAIL_BG,
                                           fg="#556677", font=("Helvetica", 8),
                                           cursor="hand2")
        self._explore_clear_lbl.pack(side="right")
        self._explore_clear_lbl.bind("<Button-1>", lambda e: self._explore_clear())
        ToolTip(self._explore_clear_lbl, "Remove all analyzed rigs")

        self._explore_cards_frame = tk.Frame(rail, bg=RAIL_BG)
        self._explore_cards_frame.pack(fill="both", expand=True, padx=10, pady=(2, 8))

        # ── Right: status row + FOV canvas ────────────────────────────────
        right = tk.Frame(outer, bg="#0e1a28")
        right.pack(side="left", fill="both", expand=True)

        status_row = tk.Frame(right, bg="#0e1a28")
        status_row.pack(fill="x", padx=14, pady=(10, 4))
        self._explore_span_lbl = tk.Label(status_row, text="", bg="#0e1a28",
                                          fg="#7eb8d4", font=("Helvetica", 9))
        self._explore_span_lbl.pack(side="left")
        # "Show Sky Map" — above the FOV image, using Explore's own
        # target/active-rig/rotation state (see _explore_open_sky_map)
        # rather than the Frame dialog's separate framing state.
        explore_skymap_btn = ttk.Button(status_row, text="Show Sky Map",
                                        command=self._explore_open_sky_map)
        explore_skymap_btn.pack(side="left", padx=(12, 0))
        ToolTip(explore_skymap_btn, "Open the interactive sky map centered\n"
                                    "on the current target and active rig")
        explore_reload_btn = ttk.Button(status_row, text="⟳", width=3,
                                        command=lambda: self._explore_ensure_image(force=True))
        explore_reload_btn.pack(side="right")
        ToolTip(explore_reload_btn, "Re-download the DSS image\n(sized to the largest analyzed FOV)")
        tk.Label(status_row, text="frames centered on target · N up / E left",
                 bg="#0e1a28", fg="#556677", font=("Helvetica", 8)).pack(side="right", padx=(0, 10))

        cpx = self._EXPLORE_CANVAS_PX

        content_row = tk.Frame(right, bg="#0e1a28")
        content_row.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        canvas_col = tk.Frame(content_row, bg="#0e1a28")
        canvas_col.pack(side="left", anchor="n")

        self.explore_canvas = tk.Canvas(canvas_col, width=cpx, height=cpx, bg="black",
                                        highlightthickness=1, highlightbackground="#2e4a63")
        self.explore_canvas.pack()
        self.explore_canvas.bind("<MouseWheel>", self._explore_mousewheel)   # Windows / macOS
        self.explore_canvas.bind("<Button-4>",   self._explore_mousewheel)   # Linux scroll up
        self.explore_canvas.bind("<Button-5>",   self._explore_mousewheel)   # Linux scroll down
        # Click-drag pans every visible rig frame together over the fixed
        # DSS image; grabbing a frame corner rotates them all together (one
        # shared PA, also on the rotator tape below).
        self.explore_canvas.bind("<Motion>",          self._explore_fov_hover)
        self.explore_canvas.bind("<ButtonPress-1>",   self._explore_fov_mouse_down)
        self.explore_canvas.bind("<B1-Motion>",       self._explore_fov_mouse_drag)
        self.explore_canvas.bind("<ButtonRelease-1>", self._explore_fov_mouse_up)

        # Zoom pill — floats on the canvas's own top-right corner via
        # .place(), so it's a real ttk.Button pair (not a canvas item) and
        # is completely untouched by _explore_redraw's cv.delete("all").
        # Each click steps by the same ×1.25 factor the mousewheel uses,
        # clamped to 1.0–16.0, reusing the identical crop/resize redraw —
        # no continuous-drag path left to desync from the mouse.
        zoom_pill = tk.Frame(self.explore_canvas, bg="#131f2e",
                             highlightthickness=1, highlightbackground="#3a5a7a")
        zoom_plus_btn = ttk.Button(zoom_pill, text="+", width=2,
                                   style="ExploreZoom.TButton",
                                   command=lambda: self._explore_apply_zoom(1.25))
        zoom_plus_btn.pack(fill="x")
        tk.Frame(zoom_pill, bg="#3a5a7a", height=1).pack(fill="x")
        zoom_minus_btn = ttk.Button(zoom_pill, text="−", width=2,
                                    style="ExploreZoom.TButton",
                                    command=lambda: self._explore_apply_zoom(1 / 1.25))
        zoom_minus_btn.pack(fill="x")
        tk.Frame(zoom_pill, bg="#3a5a7a", height=1).pack(fill="x")
        self._explore_zoom_label = tk.Label(zoom_pill, text="1.0×", bg="#131f2e", fg="#cc8833",
                                            font=("Helvetica", 8, "bold"))
        self._explore_zoom_label.pack(fill="x", pady=(2, 3))
        tk.Frame(zoom_pill, bg="#3a5a7a", height=1).pack(fill="x")
        zoom_fit_btn = ttk.Button(zoom_pill, text="⊡", width=2,
                                  style="ExploreZoom.TButton", command=self._explore_fit)
        zoom_fit_btn.pack(fill="x")
        zoom_pill.place(in_=self.explore_canvas, relx=1.0, x=-10, y=10, anchor="ne")
        ToolTip(zoom_pill, "Zoom in/out (scroll wheel over the image works too)")
        ToolTip(zoom_fit_btn, "Fit — zoom so every frame is visible")

        # "⤢ Load N° field" — floats left of the zoom pill, shown only when
        # a frame or the view runs past the downloaded image.
        self._explore_widen_pill = tk.Label(self.explore_canvas, text="", font=("Helvetica", 9),
                                            padx=10, pady=3, cursor="hand2", highlightthickness=1)
        self._explore_widen_pill.bind("<Button-1>", lambda e: self._explore_pill_click())

        # Rotator tape — one shared PA spins every visible rig frame
        # together; the DSS image itself stays fixed North-up, same
        # convention as the Frame dialog's FOV preview.
        rotate_bar = tk.Frame(canvas_col, bg="#131f2e")
        rotate_bar.pack(fill="x", pady=(6, 0))
        self._explore_pa_tape = PaTape(rotate_bar, on_change=self._explore_on_rotate,
                                       is_night=lambda: self.night_mode, value=0.0)
        self._explore_pa_tape.pack(side="left", fill="x", expand=True, padx=(8, 8), pady=6)
        explore_reset_lbl = tk.Label(rotate_bar, text="reset", bg="#131f2e", fg="#7eb8d4",
                                     font=("Helvetica", 8), cursor="hand2")
        explore_reset_lbl.pack(side="left", padx=(0, 8), anchor="n", pady=(16, 0))
        explore_reset_lbl.bind("<Button-1>", lambda e: self._explore_reset_view())
        ToolTip(explore_reset_lbl, "Reset rotation, zoom, and pan\nto 0° / 1.0× / centered")

        tk.Label(canvas_col, text="drag the image to pan every frame",
                 bg="#0e1a28", fg="#556677", font=("Helvetica", 8)).pack(pady=(2, 0))

        # ── Report column — the framing/exposure/window/moon report,
        # beside the shared image. Explore can hold up to 6 analyzed rigs at once,
        # so a row of rig chips picks which one's report is showing; clicking
        # a rig's legend card in the rail (see _explore_refresh_cards) does
        # the same thing. ────────────────────────────────────────────────
        report_col = tk.Frame(content_row, bg="#131f2e",
                              highlightthickness=1, highlightbackground="#2e4a63")
        report_col.pack(side="left", fill="both", expand=True, padx=(14, 0))

        self._explore_chip_frame = tk.Frame(report_col, bg="#131f2e")
        self._explore_chip_frame.pack(fill="x", padx=10, pady=(10, 0))

        report_body = tk.Frame(report_col, bg="#131f2e")
        report_body.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        self._explore_report_txt = tk.Text(report_body, font=("Helvetica", 11), wrap="word",
                                           width=32, height=14, padx=6, pady=4,
                                           relief="flat", borderwidth=0,
                                           bg="#263545", fg="#ffffff", insertbackground="#ffffff")
        report_sb = ttk.Scrollbar(report_body, orient="vertical",
                                  command=self._explore_report_txt.yview)
        self._explore_report_txt.configure(yscrollcommand=report_sb.set)
        self._explore_report_txt.pack(side="left", fill="both", expand=True)
        report_sb.pack(side="right", fill="y")
        self._explore_report_txt.tag_configure("optimal",   foreground="#4caf50", font=("Helvetica", 11, "bold"))
        self._explore_report_txt.tag_configure("warning",   foreground="#ef5350", font=("Helvetica", 11, "bold"))
        self._explore_report_txt.tag_configure("highlight", foreground="#38bdf8", font=("Helvetica", 11, "bold"))
        self._explore_report_txt.tag_configure("header",    foreground="#ffffff", font=("Helvetica", 13, "bold"))
        self._explore_report_txt.tag_configure("sec_framing",  foreground="#38bdf8", font=("Helvetica", 10, "bold"))
        self._explore_report_txt.tag_configure("sec_exposure", foreground="#f59e0b", font=("Helvetica", 10, "bold"))
        self._explore_report_txt.tag_configure("sec_window",   foreground="#4caf50", font=("Helvetica", 10, "bold"))
        self._explore_report_txt.tag_configure("sec_moon",     foreground="#ef5350", font=("Helvetica", 10, "bold"))
        self._explore_report_txt.tag_configure("dim",          foreground="#778899", font=("Helvetica", 11))
        self._explore_report_txt.tag_configure("amber",        foreground="#f59e0b", font=("Helvetica", 11, "bold"))

        # Animated idle graphic shown until the first real target is
        # loaded (see _start_startup_bloom's docstring) -- replaces the
        # plain "Explore — compare rigs on a target" text just for this
        # initial, from-launch empty state; clearing a search later still
        # falls back to that plain text via _explore_draw_empty as before.
        self._start_startup_bloom()
        self._explore_refresh_report()

    # ── Search plumbing (shared floating suggestion popup) ──

    def _explore_on_search_key(self, event):
        """Key release in the Explore search — drive the shared suggestion popup."""
        if event.keysym in ("Up", "Down", "Return", "Escape", "Tab"):
            return
        self._update_floating_suggestions(entry=self.explore_search,
                                          on_select=self._explore_select_suggestion)

    def _explore_select_suggestion(self, target_id):
        """Suggestion clicked — fill the Explore search entry and load the target."""
        self._hide_suggestions()
        self.explore_search.delete(0, tk.END)
        self.explore_search.insert(0, target_id)
        self._explore_load_target()

    def _explore_resolve_target(self):
        """Resolve the Explore search entry to a target dict, or None."""
        raw = self.explore_search.get().strip().upper().replace(" ", "")
        if not raw:
            return None
        raw = self._normalize_catalog_key(raw)
        return self.targets.get(raw) or self.common_names_map.get(raw)

    def _explore_load_target(self, warn=True, fetch=True):
        """Load the searched target: update the info label, re-frame the rig
        stack over the new object, and (re)fetch the DSS image if needed.

        ``fetch=False`` defers the image fetch — used by _explore_analyze,
        which is about to change the needed span (new rig) and will call
        _explore_ensure_image itself, avoiding a wasted double-download."""
        t = self._explore_resolve_target()
        if t is None:
            if warn and self.explore_search.get().strip():
                messagebox.showwarning("Not Found",
                                       "No catalog object matches that search.")
            return
        changed = (self._explore_target is None
                   or self._explore_target.get("id") != t.get("id"))
        self._explore_target = t
        # A real target is loaded -- permanently stop the startup bloom
        # animation (see _start_startup_bloom's docstring; one-way flag).
        self._bloom_active = False
        common = t['common'].split(';')[0].strip() if t.get('common') else ""
        size_str = ""
        if t.get("size_maj"):
            size_str = f"  ·  {t['size_maj']:.0f}′×{(t.get('size_min') or t['size_maj']):.0f}′"
        self._explore_target_lbl.config(
            text=f"{t['id']}{('  —  ' + common) if common else ''}\n"
                 f"{t.get('obj_type', 'Object')}{size_str}")
        self._explore_refresh_cards()
        self._explore_refresh_report()
        if fetch:
            self._explore_ensure_image(force=changed)

    def _explore_toggle_filter_visibility(self, *args):
        """Show or hide the Rig Builder's filter-mode dropdown based on
        whether the currently selected camera is mono — mirrors
        toggle_filter_visibility, but for Explore's own
        separate explore_camera_var/explore_filter_var pair."""
        c = self.data["cameras"].get(self.explore_camera_var.get())
        show = bool(c and not c.get("is_color", True))
        if show:
            if not self.explore_filter_dropdown.winfo_ismapped():
                self.explore_filter_dropdown.pack(fill="x", padx=12, pady=(0, 6),
                                                  after=self.explore_reduction_dropdown)
        else:
            self.explore_filter_dropdown.pack_forget()

    # ── Analysis ──────────────────────────────────────────────────────────

    def _explore_analyze(self):
        """Add the current scope/camera/reduction combo as a color-coded frame."""
        # Make sure the searched target is loaded (user may have typed it
        # manually without pressing Return).
        t = self._explore_resolve_target()
        if t is not None and (self._explore_target is None
                              or self._explore_target.get("id") != t.get("id")):
            # Load the new target but defer the image fetch — the rig we're
            # about to add may enlarge the needed span, and the finally
            # block below reconciles the image exactly once either way.
            self._explore_load_target(warn=False, fetch=False)
        if self._explore_target is None:
            messagebox.showwarning("No Target",
                                   "Select a target first — search by catalog ID or name.")
            return

        try:
            s_name = self.explore_scope_var.get()
            c_name = self.explore_camera_var.get()
            red_str = self.explore_reduction_var.get() or "1.0×"
            s = self.data["scopes"].get(s_name)
            c = self.data["cameras"].get(c_name)
            if not s or not c:
                messagebox.showwarning("Incomplete", "Please select a Scope and a Camera.")
                return

            key = (s_name, c_name, red_str)
            for r in self._explore_rigs:
                if r["key"] == key:
                    self._show_toast("Rig already analyzed — see its legend card")
                    return
            if len(self._explore_rigs) >= self._EXPLORE_MAX_RIGS:
                self._show_toast(f"Limit of {self._EXPLORE_MAX_RIGS} rigs — remove one first")
                return

            try:
                reduction = float(red_str.rstrip("×x"))
            except ValueError:
                reduction = 1.0
            native_fl = float(s.get("native_fl", 1))
            aperture  = float(s.get("aperture", 1)) or 1.0
            eff_fl    = native_fl * reduction
            ps        = float(c.get("pixel_size", 1))
            sw, sh    = float(c.get("sensor_w", 1)), float(c.get("sensor_h", 1))
            fov_w = 2 * math.degrees(math.atan(sw / (2 * eff_fl)))
            fov_h = 2 * math.degrees(math.atan(sh / (2 * eff_fl)))
            scale = (ps / eff_fl) * 206.265

            used = {r["slot"] for r in self._explore_rigs}
            slot = next(i for i in range(self._EXPLORE_MAX_RIGS) if i not in used)
            color, dash = self._EXPLORE_PALETTE[slot]

            is_color = c.get("is_color", True)
            filter_mode = None if is_color else (self.explore_filter_var.get() or "Mono Lum")

            self._explore_rigs.append({
                "key": key, "scope": s_name, "camera": c_name, "reduction": red_str,
                "fov_w": fov_w, "fov_h": fov_h, "scale": scale,
                "eff_fl": eff_fl, "f_ratio": eff_fl / aperture,
                "slot": slot, "color": color, "dash": dash, "visible": True,
                # Filter mode is still captured per-rig at analyze time (not
                # re-read live later) so a rig's report stays put even if the
                # filter chip changes while comparing — only re-analyzing
                # that combo updates its own report. Bortle is NOT captured
                # here anymore — it's a single global sky-conditions setting
                # now, so every rig's report always reads it live (see
                # _explore_compute_report / _on_bortle_changed).
                "filter_mode": filter_mode,
                "is_color": is_color,
            })
            # Newest rig becomes the one shown in the report panel.
            self._explore_active_rig_key = key
            self._explore_refresh_cards()
            self._explore_refresh_report()
        finally:
            # Runs on success AND on every early return above, so the canvas
            # never shows a stale target after a deferred-fetch load.
            self._explore_ensure_image()

    def _explore_saved_rig_picked(self, event=None):
        """Saved-rig quick add — apply its scope/camera/reducer and analyze."""
        name = self._explore_rig_pick.get()
        self._explore_rig_pick.set("Add saved rig…")
        rig = self._find_rig(name)
        if rig is None:
            return
        if rig.get("scope") in self.data.get("scopes", {}):
            self.explore_scope_var.set(rig["scope"])
        if rig.get("camera") in self.data.get("cameras", {}):
            self.explore_camera_var.set(rig["camera"])
        if rig.get("reduction"):
            self.explore_reduction_var.set(rig["reduction"])
        # Carry the rig's filter too, so the analyzed card matches the saved
        # rig exactly (and shows its name rather than TRIAL)
        if rig.get("filter"):
            self.explore_filter_var.set(rig["filter"])
        self._explore_analyze()

    # ── Image management ──────────────────────────────────────────────────

    def _explore_target_span_deg(self):
        """Target's larger angular dimension in degrees (10′ floor for point-ish objects)."""
        t = self._explore_target
        maj = (t.get("size_maj") or 10.0) / 60.0
        mnr = (t.get("size_min") or t.get("size_maj") or 10.0) / 60.0
        return max(maj, mnr, 10.0 / 60.0)

    def _explore_needed_span(self):
        """Sky span (deg) the image should cover: the largest visible FOV or
        the target itself, plus padding.

        No longer capped at a flat 5deg — a wide-FOV rig (or several
        stacked rigs) can legitimately need more sky than that, and
        capping the REQUEST just guaranteed the frames wouldn't fit the
        picture (see _dss_fetch_plan, which is what actually protects
        against a wide request being slow: a fast fallback lane runs
        alongside the real one instead of a request being shrunk
        up front).

        Uses each rig's diagonal (not its raw width/height) so the frame
        still fits the fetched image at any rotation — the rotate slider
        spins frames in screen space without changing the fetched span.
        """
        dims = [math.hypot(r["fov_w"], r["fov_h"]) for r in self._explore_rigs if r["visible"]]
        base = max(dims + [self._explore_target_span_deg() * 1.2, 0.2])
        return base * 1.35

    def _explore_ensure_image(self, force=False):
        """Fetch a DSS image if the current one is missing, for the wrong
        target, too small (frames would clip), or absurdly oversized."""
        t = self._explore_target
        if t is None:
            self._explore_draw_empty()
            return
        span = self._explore_needed_span()
        v = self._explore_view
        if (not force and v is not None
                and v.get("target_id") == t["id"] and v.get("deg")
                and v["deg"] * 0.45 <= span <= v["deg"] * 1.02):
            self._explore_redraw()
            return
        self._explore_fetch(t, span)

    def _explore_fetch(self, t, span_deg):
        """Fetch a DSS image sized to show every visible rig frame — same
        two-lane fetch and wait screen as the Frame dialog (_dss_run_lanes,
        _dss_wait_draw).

        Stale-result guard: self._explore_fetch_seq is bumped on every call;
        a late result whose captured ``seq`` no longer matches (the user
        picked another target or rig set meanwhile) is discarded.
        """
        self._explore_fetch_seq += 1
        seq = self._explore_fetch_seq
        target_id = t["id"]
        fast_lane, slow_lane = _dss_fetch_plan(span_deg)
        self._explore_widen_wait.token += 1   # a wider-field fetch for the old view is moot
        self._explore_widen_busy = None
        if getattr(self, "_explore_widen_pill", None) is not None:
            self._explore_widen_pill.place_forget()

        w = self._explore_wait
        token = self._dss_wait_begin(w)
        if slow_lane is None:
            self._explore_view = None          # marks "loading" for _explore_redraw
            self._explore_redraw()
        else:
            w.target_id = target_id
            w.survey_deg = span_deg
            w.start_ts = time.monotonic()
            w.angle = 0
            self._draw_explore_wait_frame(token, seq)
        self._dss_run_lanes(
            t, fast_lane, slow_lane, w, token,
            lambda img, deg: self._explore_show_result(target_id, seq, img, deg, token),
            lambda: self._explore_show_error(target_id, seq, token))

    def _explore_show_result(self, target_id, seq, img, fetched_deg, token):
        """Cache and display a fetched DSS image — the shared landing
        point for every _explore_fetch() path (narrow-span single lane,
        wide-span fast lane, wide-span slow lane, and the post-cancel
        fast-lane fallback)."""
        if seq != self._explore_fetch_seq:
            return  # user moved on to a different target/rig set
        if token != self._explore_wait.token:
            return  # superseded by a newer _explore_fetch() call
        t = self._explore_target
        if t is None or t.get("id") != target_id:
            return
        # The fast and slow lanes race — don't let a smaller result that
        # happens to land SECOND clobber a bigger one already on screen.
        # Scoped to THIS token only — see _show_dss_result's matching
        # comment: the currently displayed image may be a leftover from an
        # EARLIER _explore_fetch() call (a wider rig set that's since been
        # swapped for a narrower one), and comparing against that stale
        # image would wrongly suppress a legitimately smaller new result.
        v = self._explore_view
        if (self._explore_result_token == token and v is not None
                and v.get("target_id") == target_id
                and v.get("deg") is not None and fetched_deg < v["deg"]):
            return
        self._dss_wait_stop(self._explore_wait)
        self._explore_view = {"img": img, "deg": fetched_deg, "target_id": target_id}
        self._explore_result_token = token
        self._explore_redraw()

    def _explore_show_error(self, target_id, seq, token):
        """Show the geometric-ellipse fallback — every lane relevant to
        this fetch has now failed with nothing to show."""
        if seq != self._explore_fetch_seq:
            return
        if token != self._explore_wait.token:
            return
        t = self._explore_target
        if t is None or t.get("id") != target_id:
            return
        self._dss_wait_stop(self._explore_wait)
        self._explore_view = {"img": None,
                              "deg": self._explore_wait.survey_deg or 5.0,
                              "target_id": target_id}
        self._explore_redraw()

    def _draw_explore_wait_frame(self, token, seq):
        """Draw one wait-screen frame on the Explore canvas and reschedule
        itself; stops once superseded or the target changes."""
        w = self._explore_wait
        if token != w.token or seq != self._explore_fetch_seq:
            return
        t = self._explore_target
        if t is None or t.get("id") != w.target_id:
            return
        cpx = self._EXPLORE_CANVAS_PX
        self._dss_wait_draw(w, self.explore_canvas, cpx, cpx,
                            lambda tk_=token: self._explore_wait_cancel(tk_))
        self._explore_span_lbl.config(text="")
        w.after_id = self.root.after(90, lambda: self._draw_explore_wait_frame(token, seq))

    def _explore_wait_cancel(self, token):
        """'Show 5° field instead' on the Explore wait screen."""
        w = self._explore_wait
        self._dss_wait_cancel(
            w, token, lambda img, deg: self._explore_show_result(
                w.target_id, self._explore_fetch_seq, img, deg, token))

    # ── Drawing ───────────────────────────────────────────────────────────

    # ═══════════════════════════════════════════════════════════════════
    # STARTUP GRAPHIC — "Aperture Bloom" idle animation for the Explore
    # tab's canvas (the app's default tab, so this is what's on screen
    # from launch, before anything has been searched)
    # ═══════════════════════════════════════════════════════════════════
    # Approved design: lightbucket-startup-splash-options.html Option C,
    # refined by lightbucket-optionC-colorcycle.html's C1 ("smooth blend").
    # Palette mostly reuses colors already used elsewhere in the app (the
    # type chip's teal/violet/pink, the card accent blue) plus one new
    # warm gold to round the loop back to blue. Ordered by hue (not the
    # order they were first picked in) so every step around the cycle,
    # including the wrap from gold back to teal, is as short a hop as this
    # particular set of colors allows -- _lerp_hex_color_hsv still sweeps
    # through a bit of green on that one longer hop, but a sorted order
    # keeps it brief rather than the worse jump an arbitrary order can hit.
    _BLOOM_PALETTE = ["#2dd4bf", "#38bdf8", "#a78bfa", "#f472b6", "#f0b429"]
    _BLOOM_ROTATION_PERIOD_S = 20.0   # one full spin == one full pass through the palette
    _BLOOM_TICK_MS = 50               # ~20fps -- smooth without burning CPU while idle

    @staticmethod
    def _lerp_hex_color(c1, c2, frac):
        """Blend two '#rrggbb' colors in RGB space; frac in [0, 1]
        (0 -> c1, 1 -> c2). Only used to blend a color toward black/white
        (the glow's halo/bright-core shading) -- fine there since one
        endpoint is grayscale, but see _lerp_hex_color_hsv for blending
        between two saturated palette colors."""
        r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
        r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
        r = round(r1 + (r2 - r1) * frac)
        g = round(g1 + (g2 - g1) * frac)
        b = round(b1 + (b2 - b1) * frac)
        return f"#{r:02x}{g:02x}{b:02x}"

    @staticmethod
    def _lerp_hex_color_hsv(c1, c2, frac):
        """Blend two '#rrggbb' colors by hue, taking the shorter way
        around the color wheel, rather than straight RGB. Two palette
        stops far apart in hue (e.g. gold and blue, roughly opposite each
        other) produce a muddy gray-green halfway through a plain RGB
        lerp, since each channel just marches independently toward the
        other; a hue-space blend instead sweeps visibly through the
        colors in between, which is what "cycling through a palette"
        should look like."""
        r1, g1, b1 = (int(c1[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        r2, g2, b2 = (int(c2[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        h1, s1, v1 = colorsys.rgb_to_hsv(r1, g1, b1)
        h2, s2, v2 = colorsys.rgb_to_hsv(r2, g2, b2)
        dh = h2 - h1
        if dh > 0.5:
            dh -= 1.0
        elif dh < -0.5:
            dh += 1.0
        h = (h1 + dh * frac) % 1.0
        s = s1 + (s2 - s1) * frac
        v = v1 + (v2 - v1) * frac
        r, g, b = colorsys.hsv_to_rgb(h, s, v)
        return f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"

    def _bloom_color_at(self, phase):
        """Palette color at rotation phase in [0, 1) — one full pass per
        rotation, blended smoothly between adjacent palette stops by hue
        (matches C1 "smooth blend" from the approved color-cycle review)."""
        pal = self._BLOOM_PALETTE
        n = len(pal)
        seg = (phase % 1.0) * n
        i = int(seg) % n
        frac = seg - int(seg)
        return self._lerp_hex_color_hsv(pal[i], pal[(i + 1) % n], frac)

    def _start_startup_bloom(self):
        """Kick off the animated "aperture bloom" idle graphic on
        ``self.explore_canvas`` — shown from launch (Explore is the
        default tab) until the first real target is loaded there.

        ``_explore_load_target`` clears ``self._bloom_active`` (a one-way
        flag) the moment it resolves a real target, and this loop checks
        that flag at the top of every tick rather than being canceled
        explicitly, so it just quietly stops rescheduling itself at that
        point — it never reactivates even if the target is later cleared
        back to the plain empty state (``_explore_draw_empty``); this is a
        one-time "welcome" graphic, not a recurring empty-state.
        """
        self._bloom_active = True
        self._bloom_frame = 0
        self._tick_startup_bloom()

    def _tick_startup_bloom(self):
        """One frame of the startup bloom; reschedules itself via
        ``after()`` until ``_start_startup_bloom``'s docstring's stop
        condition is met."""
        if not getattr(self, "_bloom_active", False):
            return   # a real target has loaded -- stop for good, no reschedule
        canvas = self.explore_canvas
        try:
            if not canvas.winfo_exists():
                self._bloom_active = False
                return
        except tk.TclError:
            self._bloom_active = False
            return

        # Explore not on screen (another tab, minimized): don't draw —
        # just check again shortly. Saves CPU/battery at a dark site.
        try:
            hidden = not canvas.winfo_ismapped()
        except tk.TclError:
            hidden = True
        if hidden:
            self.root.after(500, self._tick_startup_bloom)
            return

        cpx = self._EXPLORE_CANVAS_PX
        cw = canvas.winfo_width() or cpx
        ch = canvas.winfo_height() or cpx
        cx, cy = cw / 2.0, ch * 0.46
        R = min(cw, ch) * 0.19   # blade-ring radius

        period_ticks = max(1, int(self._BLOOM_ROTATION_PERIOD_S * 1000 / self._BLOOM_TICK_MS))
        phase  = (self._bloom_frame % period_ticks) / period_ticks
        color  = self._bloom_color_at(phase)
        angle0 = phase * 360.0
        night = getattr(self, "night_mode", False)
        if night:
            # Night mode: a still, dim-red mark — no color cycling or
            # white core to spoil dark adaptation.
            color, angle0 = "#7a1a12", 0.0

        canvas.delete("all")

        # Soft core glow -- Tkinter fills have no alpha channel, so this is
        # faked with three solid concentric ovals, each hand-blended toward
        # the canvas background (dim halo) or toward white (bright core),
        # rather than the SVG mockup's true radial gradient.
        bg = "#050810" if not night else "#0d0000"
        halo   = self._lerp_hex_color(bg, color, 0.30)
        mid    = self._lerp_hex_color(bg, color, 0.60)
        bright = self._lerp_hex_color(color, "#ffffff" if not night else "#cc2200", 0.55)
        # Kept comfortably SMALLER than the blade ring's own radius R below
        # (0.72R at most) -- leaving a dark gap between the glow's edge and
        # the blades so the ring reads as a distinct shape around the glow,
        # not just a stroke buried inside a same-color filled disc.
        for r_frac, fill in ((0.72, halo), (0.46, mid), (0.20, bright)):
            r = R * r_frac
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r,
                                outline="", fill=fill, tags="bloom")

        # 6 curved "blades" forming the iris ring, each spanning less than
        # its 60° sector with a clear gap on either side (butt caps, not
        # round, so the caps don't visually bridge that gap) -- rotated
        # together by angle0, each approximated as a smoothed polyline.
        gap_deg = 9
        for k in range(6):
            a0 = math.radians(angle0 + k * 60 + gap_deg)
            a1 = math.radians(angle0 + (k + 1) * 60 - gap_deg)
            coords = []
            for step in range(9):
                a = a0 + (a1 - a0) * step / 8
                coords.extend((cx + R * math.cos(a), cy + R * math.sin(a)))
            canvas.create_line(*coords, fill=color, width=3,
                                smooth=True, capstyle="butt", tags="bloom")

        canvas.create_oval(cx - 3, cy - 3, cx + 3, cy + 3,
                            fill="#f4fbff" if not night else "#cc2200", outline="", tags="bloom")

        # "Awaiting Target" status label above the bloom, tinted with the
        # same cycling color as the ring/glow this tick so it reads as part
        # of the same live animation rather than a separate static caption.
        canvas.create_text(cw / 2, cy - R * 2.3, text="A W A I T I N G   T A R G E T",
                            fill=color, font=("Helvetica", 10, "bold"), tags="bloom")

        canvas.create_text(cw / 2, cy + R * 2.05, text="LIGHTBUCKET",
                            fill="#e8eef4" if not night else "#cc0000",
                            font=("Helvetica", 16, "bold"), tags="bloom")
        canvas.create_text(cw / 2, cy + R * 2.05 + 20, text="ASTRO PLANNER",
                            fill="#556677" if not night else "#880000",
                            font=("Helvetica", 9, "bold"), tags="bloom")

        if night:
            self.root.after(500, self._tick_startup_bloom)   # just watch for day mode
            return
        self._bloom_frame += 1
        self.root.after(self._BLOOM_TICK_MS, self._tick_startup_bloom)

    def _explore_draw_empty(self):
        """Empty-state canvas message."""
        cpx = self._EXPLORE_CANVAS_PX
        cv = self.explore_canvas
        cv.delete("all")
        cv.create_text(cpx // 2, cpx // 2 - 12, text="Explore — compare rigs on a target",
                       fill="#556677", font=("Helvetica", 11, "bold"))
        cv.create_text(cpx // 2, cpx // 2 + 10,
                       text="Search a target, pick a scope/camera/reducer, press ⊕ Analyze",
                       fill="#445566", font=("Helvetica", 9))
        self._explore_span_lbl.config(text="")

    def _explore_redraw(self):
        """Redraw the shared image (or fallback ellipse) and every visible rig frame."""
        cpx = self._EXPLORE_CANVAS_PX
        cv = self.explore_canvas
        t = self._explore_target
        if t is None:
            self._explore_draw_empty()
            return
        cv.delete("all")
        v = self._explore_view
        if v is None or v.get("target_id") != t["id"]:
            cv.create_text(cpx // 2, cpx // 2, text="Loading DSS image…",
                           fill="yellow", font=("Helvetica", 10))
            self._explore_span_lbl.config(text="")
            return

        span = v["deg"]
        zoom = _clamp_zoom(self._explore_zoom)
        ppd = cpx / span * zoom   # pixels per degree, after zoom
        cxc = cyc = cpx / 2
        # Frame group's own pivot — offset from the canvas/image center by
        # the shared pan (see _explore_fov_mouse_drag). The fallback
        # ellipse above uses cxc/cyc directly (it's the target itself, not
        # an FOV frame, so it never pans); only the rig frames below do.
        fcx = cpx / 2 + self._explore_pan_x
        fcy = cpx / 2 + self._explore_pan_y

        if v["img"] is not None:
            # Cache key holds a strong reference to the source image and is
            # compared by identity (``is``).  Never key on id(img): after a
            # target switch the old image is freed and CPython frequently
            # reuses its address for the new one, so (id, span, zoom) collides
            # and the canvas silently shows the previous target's picture.
            cache = self._explore_photo_cache
            nm_img = getattr(self, "night_mode", False)
            if (cache and cache[0] is v["img"] and cache[1] == span
                    and cache[2] == zoom and cache[4] == nm_img):
                photo = cache[3]
            else:
                # Same composition as the Frame dialog (_zoom_compose): crop
                # in above 1×, shrink onto a backdrop below — no re-download
                # just to zoom.
                resized, _box = _zoom_compose(v["img"], zoom, cpx, cpx)
                if nm_img:
                    resized = self._night_sky_image(resized)
                photo = ImageTk.PhotoImage(resized)
                self._explore_photo_cache = (v["img"], span, zoom, photo, nm_img)
            self._explore_photo = photo
            cv.create_image(0, 0, anchor="nw", image=photo)
            if zoom < 1.0:
                self._draw_image_edge(cv, _zoom_compose_box(zoom, cpx, cpx), span)
        else:
            # Offline / fetch failed — geometric representation of the target
            t_maj = (t.get("size_maj") or 10.0) / 60.0 * ppd
            t_min = (t.get("size_min") or t.get("size_maj") or 10.0) / 60.0 * ppd
            cv.create_polygon(ellipse_points(cxc, cyc, t_maj, t_min, t.get("pos_ang")),
                              outline="#992211" if getattr(self, "night_mode", False) else "cyan",
                              fill="", width=2, smooth=True)
            cv.create_text(cpx // 2, 16,
                           text="DSS unavailable — geometric view (check network)",
                           fill="#778899", font=("Helvetica", 9))

        # Orientation marker — DSS cutouts are North-up / East-left. Lives in
        # the top-LEFT corner (not top-right) so it doesn't collide with the
        # zoom +/- pill floating over the top-right corner.
        cv.create_line(40, 34, 40, 16, fill="#94a3b8", width=1, arrow=tk.LAST)
        cv.create_text(49, 22, text="N", fill="#94a3b8", font=("Helvetica", 8))
        cv.create_line(40, 34, 22, 34, fill="#94a3b8", width=1, arrow=tk.LAST)
        cv.create_text(14, 34, text="E", fill="#94a3b8", font=("Helvetica", 8))

        # Shared rotation — every visible frame spins together around the
        # image center while the DSS image itself stays fixed North-up.
        # _explore_pa_deg IS the displayed NINA-style sky PA (unlike the
        # Frame dialog's _fov_angle, which is a raw drag angle converted to
        # PA only for display). The standard rotation matrix below is
        # clockwise-positive on this y-down canvas, so the angle is negated
        # here to make increasing PA turn the frame counter-clockwise —
        # North (up) toward East (left) — matching both the astronomical PA
        # convention and NINA's own rotator direction.
        angle_rad = math.radians(-self._explore_pa_deg)
        cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)

        def _rot(dx, dy):
            return fcx + dx * cos_a - dy * sin_a, fcy + dx * sin_a + dy * cos_a

        self._explore_corners = []          # every visible frame corner, for grabbing
        self._explore_frame_pts = []        # ...and all of them, for Fit / widen
        self._explore_rot_center = (fcx, fcy)
        for r in self._explore_rigs:
            if not r["visible"]:
                continue
            rw = r["fov_w"] * ppd / 2
            rh = r["fov_h"] * ppd / 2
            corners = [_rot(-rw, -rh), _rot(rw, -rh), _rot(rw, rh), _rot(-rw, rh)]
            self._explore_frame_pts.extend(corners)
            color = r["color"]
            width = 2
            if self._explore_hilite is not None:
                if r["key"] == self._explore_hilite:
                    width = 3
                else:
                    color = self._dim_hex(r["color"])
            kwargs = {"outline": color, "width": width, "fill": ""}
            if r["dash"]:
                kwargs["dash"] = r["dash"]
            flat = [coord for pt in corners for coord in pt]
            cv.create_polygon(flat, **kwargs)
            # corner handles — grab one to rotate every frame (skipped on a
            # frame too small to show them without hiding it)
            for hx, hy in (corners if min(rw, rh) >= 18 else []):
                if 0 <= hx <= cpx and 0 <= hy <= cpx:
                    self._explore_corners.append((hx, hy))
                    cv.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, outline=color,
                                        fill="#0b0000" if self.night_mode else "#0a131f", width=2)
            # Slot number just inside the frame's first corner (clamped on-canvas)
            tx = min(max(corners[0][0], 0) + 11, cpx - 10)
            ty = min(max(corners[0][1], 0) + 10, cpx - 10)
            cv.create_text(tx, ty, text=str(r["slot"] + 1), fill=color,
                           font=("Helvetica", 9, "bold"))

        # Target label — shadowed like the Frame dialog preview
        common = t['common'].split(';')[0].strip() if t.get('common') else ""
        label = f"{t['id']}{('  ·  ' + common) if common else ''}"
        cv.create_text(cpx // 2 + 1, cpx - 9, text=label, fill="black",
                       font=("Helvetica", 8, "bold"))
        cv.create_text(cpx // 2, cpx - 10, text=label, fill="white",
                       font=("Helvetica", 8, "bold"))

        view_txt = f"  ·  view {span / zoom:.2f}°" if zoom < 1.0 else ""
        self._explore_span_lbl.config(text=f"Image span {span:.2f}° × {span:.2f}°{view_txt}")
        self._explore_update_widen_pill()

    def _explore_widen_needed(self):
        """Span (deg) a wider Explore image needs to cover the view and every
        visible frame, or None when the current image already does."""
        v = self._explore_view
        t = self._explore_target
        if (t is None or v is None or v.get("img") is None
                or v.get("target_id") != t["id"] or not self._explore_frame_pts):
            return None
        cpx = self._EXPLORE_CANVAS_PX
        ppd = cpx / v["deg"] * _clamp_zoom(self._explore_zoom)
        span = _widen_span(self._explore_frame_pts, cpx / 2, cpx / 2, cpx / 2, ppd)
        if span <= v["deg"] * 1.01 or v["deg"] >= WIDEN_CAP * 0.99:
            return None
        return min(WIDEN_CAP, span * WIDEN_PAD)

    def _explore_update_widen_pill(self):
        """Show / hide the Explore widen pill for the current view."""
        pill = getattr(self, "_explore_widen_pill", None)
        if pill is None:
            return
        if self._explore_widen_busy == self._explore_widen_wait.token:
            return                                   # a fetch is running — leave "loading…"
        span = self._explore_widen_needed()
        cpx = self._EXPLORE_CANVAS_PX
        if span is not None:
            self._explore_pill_mode = "widen"
            self._style_widen_pill(pill, f"⤢ Load {span:.1f}° field")
        elif (self._explore_target is not None and self._explore_frame_pts
              and _points_off_view(self._explore_frame_pts, cpx, cpx)):
            self._explore_pill_mode = "fit"       # off screen, still on the image
            n = sum(1 for r in self._explore_rigs if r["visible"])
            self._style_widen_pill(pill, "⊡ Fit to frames" if n > 1 else "⊡ Fit to frame")
        else:
            self._explore_pill_mode = None
            pill.place_forget()
            return
        pill.place(in_=self.explore_canvas, relx=1.0, x=-62, y=10, anchor="ne")

    def _explore_pill_click(self):
        """The Explore pill: Fit when frames are just off screen, else load
        a wider field."""
        if getattr(self, "_explore_pill_mode", None) == "fit":
            self._explore_fit()
        else:
            self._explore_widen()

    def _explore_widen(self):
        """Fetch a wider Explore image in the background; swap it in at the
        same on-screen scale."""
        span = self._explore_widen_needed()
        t = self._explore_target
        if span is None or t is None:
            return
        w = self._explore_widen_wait
        token = self._dss_wait_begin(w)
        self._dss_wait_begin(self._explore_wait)  # a slower original fetch can't land on top
        self._explore_widen_busy = token
        self._style_widen_pill(self._explore_widen_pill, f"⟳ loading {span:.1f}° field…", busy=True)
        seq = self._explore_fetch_seq
        target_id = t["id"]
        fast_lane, slow_lane = _dss_fetch_plan(span)
        w.target_id, w.survey_deg = target_id, span
        self._dss_run_lanes(t, fast_lane, slow_lane, w, token,
                            lambda img, deg: self._explore_widen_landed(target_id, seq, token, img, deg),
                            lambda: self._explore_widen_failed(token))

    def _explore_widen_landed(self, target_id, seq, token, img, deg):
        """A wider Explore image arrived: show it whole (zoom 1.0×), scaling
        the pan by old/(new×zoom) so every frame stays on the same stars."""
        if token != self._explore_widen_wait.token or seq != self._explore_fetch_seq:
            return
        t = self._explore_target
        v = self._explore_view
        if t is None or t.get("id") != target_id or v is None:
            return
        self._explore_widen_busy = None
        old = v.get("deg")
        if not old or deg <= old * 1.01:
            self._explore_widen_failed(token, "⚠ no wider field available")
            return
        k = old / (deg * (self._explore_zoom or 1.0))
        self._explore_zoom = 1.0
        self._explore_pan_x *= k
        self._explore_pan_y *= k
        self._explore_zoom_label.config(text=_zoom_text(self._explore_zoom))
        self._explore_view = {"img": img, "deg": deg, "target_id": target_id}
        self._explore_result_token = None
        self._explore_redraw()

    def _explore_widen_failed(self, token, text="⚠ wider field failed — retry"):
        """The wider-field fetch came back empty: say so on the pill."""
        if token != self._explore_widen_wait.token:
            return
        self._explore_widen_busy = None
        self._style_widen_pill(self._explore_widen_pill, text)

    def _explore_fit(self):
        """⊡ — zoom so every visible frame is on screen."""
        if self._explore_target is None or not self._explore_frame_pts:
            return
        cpx = self._EXPLORE_CANVAS_PX
        z = _fit_zoom(self._explore_frame_pts, cpx / 2, cpx / 2, self._explore_zoom,
                      cpx / 2, cpx / 2, margin=22)
        self._explore_apply_zoom(z / self._explore_zoom)

    # ── Rotate / zoom ────────────────────────────────────────────────────

    def _explore_on_rotate(self, value):
        """Rotator tape moved — update the shared PA and redraw.

        The tape's value IS the displayed NINA-style sky PA (no conversion
        needed here); _explore_redraw negates it when building the screen
        rotation matrix so increasing PA turns the frames counter-clockwise,
        matching NINA."""
        self._explore_pa_deg = float(value) % 360.0
        self._explore_schedule_redraw()

    @staticmethod
    def _pa_match_note(t):
        """Why "Match" can't apply to target t, or None if it can."""
        if t.get("pos_ang") is None:
            return f"{t.get('id', 'target')}: no catalog angle to match"
        if (t.get("size_min") or 0) >= (t.get("size_maj") or 0):
            return f"{t.get('id', 'target')} is round — no long axis to match"
        return None

    def _explore_update_pa_match(self):
        """Point the tape's "Match" chip at the loaded target and the rig
        whose report is showing (its sensor shape decides the angle)."""
        tape = getattr(self, "_explore_pa_tape", None)
        if tape is None:
            return
        t = self._explore_target
        rig = next((r for r in self._explore_rigs if r.get("key") == self._explore_active_rig_key), None)
        if t is None or rig is None:
            tape.set_match(None, "")
            return
        note = self._pa_match_note(t)
        if note:
            tape.set_match(None, "", note)
            return
        tape.set_match(match_sensor_pa(t["pos_ang"], rig.get("fov_w"), rig.get("fov_h")), t["id"])

    def _explore_schedule_redraw(self):
        """Coalesce rapid rotate-slider events into at most one redraw per
        ~30ms tick (an after()-guard: one pending redraw at a time).

        _explore_redraw() costs roughly 10-20ms — it crops/resizes the DSS
        image with PIL and rebuilds the whole canvas — and a real drag
        fires far more motion events than that per second. Calling it
        straight from the rotate slider's command on every tick let Tk's
        single main thread fall behind: the slider handle itself visibly
        lagged the mouse because the thread was still busy painting the
        previous frame when the next motion event arrived. The PA label is
        updated immediately in the caller (cheap), so only the actual
        pixel work is throttled.

        Zoom no longer goes through here at all — it's discrete +/- button
        clicks now (see _explore_apply_zoom), not a continuous drag, so
        there's nothing to coalesce and it redraws immediately.
        """
        if self._explore_redraw_after_id is not None:
            return
        self._explore_redraw_after_id = self.root.after(30, self._run_explore_redraw)

    def _run_explore_redraw(self):
        """Fire the throttled redraw scheduled by _explore_schedule_redraw."""
        self._explore_redraw_after_id = None
        self._explore_redraw()

    def _explore_apply_zoom(self, factor):
        """Zoom pill's + / − buttons and scroll wheel — multiply zoom by
        factor, clamp to ZOOM_MIN–ZOOM_MAX (pan scales with it), update the
        readout, then redraw
        immediately (a button click is discrete, not a continuous drag,
        so there's no need to throttle this one)."""
        old = self._explore_zoom or 1.0
        self._explore_zoom = _clamp_zoom(old * factor)
        k = self._explore_zoom / old
        self._explore_pan_x *= k        # frames stay on the same patch of sky
        self._explore_pan_y *= k
        self._explore_zoom_label.config(text=_zoom_text(self._explore_zoom))
        self._explore_redraw()

    def _explore_mousewheel(self, event):
        """Zoom on scroll wheel over the Explore canvas (mirrors the Frame dialog)."""
        if event.num == 4 or (hasattr(event, 'delta') and event.delta > 0):
            self._explore_apply_zoom(1.25)
        else:
            self._explore_apply_zoom(1 / 1.25)

    def _explore_corner_hit(self, x, y):
        """True when (x, y) is on a frame corner handle."""
        return any(abs(x - hx) <= 8 and abs(y - hy) <= 8
                   for hx, hy in getattr(self, "_explore_corners", []))

    def _explore_fov_hover(self, event):
        """Rotate cursor over a corner handle, move cursor elsewhere."""
        if self._explore_target is None:
            return
        self.explore_canvas.config(
            cursor="exchange" if self._explore_corner_hit(event.x, event.y) else "fleur")

    def _explore_fov_mouse_down(self, event):
        """Begin a drag: rotate when a corner handle is grabbed, else pan."""
        self._explore_dragging = True
        self._explore_drag_start = (event.x, event.y)
        self._explore_rotating = self._explore_corner_hit(event.x, event.y)
        if self._explore_rotating:
            cx, cy = self._explore_rot_center
            self._explore_rot_a0 = math.degrees(math.atan2(event.y - cy, event.x - cx))
            self._explore_rot_pa0 = self._explore_pa_deg

    def _explore_fov_mouse_drag(self, event):
        """Rotate (corner grabbed) or pan, then redraw (throttled — see
        _explore_schedule_redraw)."""
        if not self._explore_dragging or self._explore_drag_start is None:
            return
        if getattr(self, "_explore_rotating", False):
            cx, cy = self._explore_rot_center
            a = math.degrees(math.atan2(event.y - cy, event.x - cx))
            # screen angle is clockwise-positive on this y-down canvas; PA
            # runs counter-clockwise (N toward E), hence the minus
            pa = (self._explore_rot_pa0 - (a - self._explore_rot_a0)) % 360.0
            if event.state & 0x0001:            # Shift: snap to 15°
                pa = (round(pa / 15.0) * 15.0) % 360.0
            self._explore_pa_deg = pa
            self._explore_pa_tape.set_value(pa)
            self._explore_schedule_redraw()
            return
        dx = event.x - self._explore_drag_start[0]
        dy = event.y - self._explore_drag_start[1]
        self._explore_pan_x += dx
        self._explore_pan_y += dy
        self._explore_drag_start = (event.x, event.y)
        self._explore_schedule_redraw()

    def _explore_fov_mouse_up(self, event):
        """End the pan / rotate drag."""
        self._explore_dragging = False
        self._explore_rotating = False
        self._explore_drag_start = None

    def _explore_reset_view(self):
        """Reset rotation, zoom, and pan to 0° / 1.0× / centered — leaves
        analyzed rigs and the current target untouched."""
        self._explore_pa_deg = 0.0
        self._explore_zoom = 1.0
        self._explore_pan_x = 0.0
        self._explore_pan_y = 0.0
        self._explore_pa_tape.set_value(0.0)
        self._explore_zoom_label.config(text="1.0×")
        self._explore_redraw()

    # ── Legend cards ──────────────────────────────────────────────────────

    @staticmethod
    def _target_framing(t, fov_w, fov_h):
        """How a target sits in a sensor frame — the one place fit/fill
        numbers are computed, so every display agrees.

        Returns a dict:
          fits      — major axis fits the frame width and minor axis its height
          span_pct  — linear span: the target's major axis as a % of the
                      frame's SHORT side. Orientation-free (the app doesn't
                      load the catalog's position angle), so it answers
                      "how big is it in my frame" conservatively.
          area_pct  — the catalog ellipse's area as a % of the sensor area
                      (the old "fills N%" figure).
          maj, min  — the sizes used, in arcmin (min falls back to maj when
                      the catalog leaves it blank, e.g. OpenNGC's M52).
          known     — False when the catalog has no size at all and the 10′
                      placeholder was used.
          src       — catalog the size came from ("OpenNGC", "Sharpless",
                      "built-in", "sky map"), or "" if unknown.

        Sizes are degrees in, as fov_w/fov_h are.
        """
        maj_raw = t.get("size_maj") or 0.0
        known = maj_raw > 0
        maj = maj_raw if known else 10.0
        mn = t.get("size_min") or maj
        maj_d, min_d = maj / 60.0, mn / 60.0
        fits = (maj_d <= fov_w and min_d <= fov_h)
        short_side = max(min(fov_w, fov_h), 1e-9)
        span_pct = 100.0 * maj_d / short_side
        area_pct = min(100.0, 100.0 * (math.pi / 4.0 * maj_d * min_d)
                       / max(fov_w * fov_h, 1e-9))
        return dict(fits=fits, span_pct=span_pct, area_pct=area_pct,
                    maj=maj, min=mn, known=known, src=t.get("size_src", ""))

    @staticmethod
    def _target_size_note(fr):
        """Footer text naming the size a framing figure was computed from,
        e.g. "9.9′ · OpenNGC" or "11′ × 7′ · OpenNGC"."""
        if not fr["known"]:
            return "size not in catalog · assumed 10′"
        if abs(fr["min"] - fr["maj"]) < 0.05:
            size = f"{fr['maj']:g}′"
        else:
            size = f"{fr['maj']:g}′ × {fr['min']:g}′"
        return f"{size} · {fr['src']}" if fr["src"] else size

    def _explore_refresh_cards(self):
        """Rebuild the legend cards (one per analyzed rig) in the left rail.

        Night-aware: these cards are created after startup so they aren't in
        the ``_orig_colors`` snapshot — instead of relying on the recolor
        walker / day-restore loop, the builder picks its palette from
        ``self.night_mode`` and ``_apply_night_mode`` rebuilds the cards on
        every toggle (same pattern as the plan card list).
        The rig color swatch and border are kept in both modes since they
        map 1:1 to the frame colors on the canvas.
        """
        nm = getattr(self, "night_mode", False)
        card_bg    = "#2a0000" if nm else "#1e2d3e"
        border_off = "#331111" if nm else "#2a3642"
        # Option C ("stat tiles") palette — one step larger and lighter than
        # the old card text so the framing numbers read at a glance.
        name_on    = "#e05555" if nm else "#f1f5f9"
        name_off   = "#661111" if nm else "#667788"
        stats_fg   = "#b34444" if nm else "#b4c3d2"
        eye_on     = "#dd5500" if nm else "#9fd0e6"
        eye_off    = "#661111" if nm else "#556677"
        del_fg     = "#b34444" if nm else "#8899aa"
        fits_fg    = "#ff8800" if nm else "#6ee787"
        nofit_fg   = "#ff3333" if nm else "#ef5350"
        area_num   = "#dd6666" if nm else "#e2e8f0"
        tile_lbl   = "#aa4444" if nm else "#a3b3c3"
        src_fg     = "#883333" if nm else "#8494a6"
        tile_bg    = "#1a0000" if nm else "#0f1c2a"
        area_bar   = "#551111" if nm else "#3a5a7a"
        empty_fg   = "#661111" if nm else "#556677"
        empty_bg   = "#1a0000" if nm else self._explore_cards_frame.cget("bg")
        # Rig-identity badges: "● ON TONIGHT" for the card Tonight's Plan is
        # using, TRIAL for setups that aren't a saved rig yet.
        tonight_fg = "#ff6633" if nm else "#38bdf8"
        tonight_bg = "#1a0000" if nm else "#0f2233"
        trial_fg   = "#cc5500" if nm else "#f2c14e"
        trial_bg   = "#1a0000" if nm else "#3a2e10"
        gear_fg    = "#994444" if nm else "#93a4b6"

        frame = self._explore_cards_frame
        for w in frame.winfo_children():
            w.destroy()

        if not self._explore_rigs:
            tk.Label(frame, text="No rigs analyzed yet", bg=empty_bg,
                     fg=empty_fg, font=("Helvetica", 9)).pack(anchor="w", padx=2, pady=4)
            return

        active_bg = "#440000" if nm else "#16283a"

        t = self._explore_target
        for r in self._explore_rigs:
            is_active = (r["key"] == self._explore_active_rig_key)
            saved = self._explore_rig_saved(r)
            on_tonight = self._explore_rig_on_tonight(r)
            this_bg = active_bg if is_active else card_bg
            if on_tonight:
                border = tonight_fg
            else:
                border = r["color"] if r["visible"] else border_off
            card = tk.Frame(frame, bg=this_bg,
                            highlightthickness=2 if (is_active or on_tonight) else 1,
                            highlightbackground=border)
            card.pack(fill="x", pady=3)

            row1 = tk.Frame(card, bg=this_bg)
            row1.pack(fill="x", padx=6, pady=(4, 0))
            sw = tk.Canvas(row1, width=14, height=10, bg=this_bg,
                           highlightthickness=0)
            sw.pack(side="left", pady=1)
            line_kwargs = {"fill": r["color"], "width": 2}
            if r["dash"]:
                line_kwargs["dash"] = r["dash"]
            sw.create_line(0, 5, 14, 5, **line_kwargs)

            name_fg = name_on if r["visible"] else name_off
            gear = f"{r['scope']} · {r['camera']} · {r['reduction']}"
            filt = self._explore_rig_filter(r)
            if filt:
                gear += f" · {filt}"
            # Saved rig → its name is the title (gear moves to a subtitle);
            # unsaved setup → the gear itself is the title, tagged TRIAL.
            full_title = f"{r['slot'] + 1}· {saved['name']}" if saved else \
                         f"{r['slot'] + 1}· {r['scope']} · {r['camera']} · {r['reduction']}"
            # Two-line header: the title gets row1's full width; badges and
            # the 👁/✕ controls sit on their own line beneath it (row1b), so
            # a long rig name never fights the badges for space.
            max_len = 40
            title = full_title if len(full_title) <= max_len else full_title[:max_len - 1] + "…"
            name_lbl = tk.Label(row1, text=title, bg=this_bg,
                                fg=name_fg, font=("Helvetica", 10, "bold"), anchor="w")
            name_lbl.pack(side="left", padx=(4, 0), fill="x", expand=True)
            if title != full_title:
                ToolTip(name_lbl, full_title[full_title.index("· ") + 2:])

            row1b = tk.Frame(card, bg=this_bg)
            row1b.pack(fill="x", padx=(24, 6), pady=(1, 1))

            del_lbl = tk.Label(row1b, text="✕", bg=this_bg, fg=del_fg,
                               font=("Helvetica", 10, "bold"), cursor="hand2")
            del_lbl.pack(side="right", padx=(2, 0))
            del_lbl.bind("<Button-1>", lambda e, k=r["key"]: self._explore_remove_rig(k))
            ToolTip(del_lbl, "Remove this rig from the comparison")

            eye_lbl = tk.Label(row1b, text="👁" if r["visible"] else "‒",
                               bg=this_bg,
                               fg=eye_on if r["visible"] else eye_off,
                               font=("Helvetica", 10), cursor="hand2", width=2)
            eye_lbl.pack(side="right")
            eye_lbl.bind("<Button-1>", lambda e, k=r["key"]: self._explore_toggle_rig(k))
            ToolTip(eye_lbl, "Show / hide this rig's frame")

            badges = []
            if on_tonight:
                b = tk.Label(row1b, text="● ON TONIGHT", bg=tonight_bg, fg=tonight_fg,
                             font=("Helvetica", 7, "bold"), padx=5, pady=0)
                b.pack(side="left", padx=(0, 4))
                ToolTip(b, "Tonight's Plan is using this equipment")
                badges.append(b)
            if not saved:
                b = tk.Label(row1b, text="TRIAL", bg=trial_bg, fg=trial_fg,
                             font=("Helvetica", 7, "bold"), padx=5, pady=0)
                b.pack(side="left", padx=(0, 4))
                ToolTip(b, "Not a saved rig yet — use ☆ Save as rig to keep it")
                badges.append(b)

            gear_lbl = None
            if saved:
                gear_lbl = tk.Label(card, text=gear, bg=this_bg, fg=gear_fg,
                                    font=("Helvetica", 9), anchor="w")
                gear_lbl.pack(fill="x", padx=24, pady=(0, 0))

            stats = (f"{r['fov_w']:.2f}°×{r['fov_h']:.2f}°  ·  "
                     f"{r['scale']:.2f}\"/px  ·  f/{r['f_ratio']:.1f}  ·  "
                     f"{r['eff_fl']:.0f}mm")
            stats_lbl = tk.Label(card, text=stats, bg=this_bg,
                                 fg=stats_fg, font=("Helvetica", 9), anchor="w")
            stats_lbl.pack(fill="x", padx=24, pady=(0, 0))

            extra_widgets = [row1b] + badges + ([gear_lbl] if gear_lbl else [])

            def _save_chip(parent, k=r["key"]):
                chip = tk.Label(parent, text="☆ Save as rig", bg=trial_bg, fg=trial_fg,
                                font=("Helvetica", 9, "bold"), padx=7, pady=2,
                                cursor="hand2")
                chip.pack(side="right", anchor="s", padx=(6, 0))
                chip.bind("<Button-1>", lambda e: self._explore_save_rig_from_card(k))
                ToolTip(chip, "Save this setup as a named rig")
                return chip
            if t is not None:
                # Option C stat tiles: span (accent bar in the rig's color)
                # and area as big-number tiles, catalog size to the right.
                # Too-big rigs get a single red span tile instead.
                fr = self._target_framing(t, r["fov_w"], r["fov_h"])
                tiles = tk.Frame(card, bg=this_bg)
                tiles.pack(fill="x", padx=24, pady=(5, 6))
                extra_widgets.append(tiles)

                def _tile(num, label, num_fg, bar):
                    box = tk.Frame(tiles, bg=tile_bg)
                    box.pack(side="left", padx=(0, 6))
                    tk.Frame(box, bg=bar, width=3).pack(side="left", fill="y")
                    inner = tk.Frame(box, bg=tile_bg)
                    inner.pack(side="left", padx=(6, 8), pady=(2, 3))
                    n = tk.Label(inner, text=num, bg=tile_bg, fg=num_fg,
                                 font=("Helvetica", 13, "bold"), anchor="w")
                    n.pack(anchor="w")
                    l = tk.Label(inner, text=label, bg=tile_bg, fg=tile_lbl,
                                 font=("Helvetica", 8), anchor="w")
                    l.pack(anchor="w")
                    extra_widgets.extend([box, inner, n, l])
                    return [box, inner, n, l]

                tip = ("Span: the target's long axis as a share of the\n"
                       "frame's short side. Area: the catalog ellipse's\n"
                       "area as a share of the sensor.")
                if fr["fits"]:
                    for w in _tile(f"{fr['span_pct']:.0f}%", "span", fits_fg, r["color"]):
                        ToolTip(w, tip)
                    for w in _tile(f"{fr['area_pct']:.0f}%", "area", area_num, area_bar):
                        ToolTip(w, tip)
                else:
                    for w in _tile(f"{fr['span_pct']:.0f}%", "too big", nofit_fg, nofit_fg):
                        ToolTip(w, "Too big for this sensor — the target's\n"
                                   "long axis is wider than the frame.")

                note = self._target_size_note(fr)
                size_txt, _, src_txt = note.partition(" · ")
                src_lbl = tk.Label(tiles, text=f"{size_txt}\n{src_txt}" if fr["known"] else note,
                                   bg=this_bg, fg=src_fg, justify="left",
                                   font=("Helvetica", 8), anchor="sw",
                                   wraplength=110)
                src_lbl.pack(side="left", anchor="s", padx=(2, 0))
                extra_widgets.append(src_lbl)
                if not saved:
                    _save_chip(tiles)
            else:
                stats_lbl.pack_configure(pady=(0, 4))
                if not saved:
                    chip_row = tk.Frame(card, bg=this_bg)
                    chip_row.pack(fill="x", padx=24, pady=(0, 6))
                    _save_chip(chip_row)
                    extra_widgets.append(chip_row)

            # Hover — highlight this rig's frame on the canvas
            hover_widgets = [card, row1, sw, name_lbl, stats_lbl, eye_lbl, del_lbl] + extra_widgets
            for w in hover_widgets:
                # add="+" so the span/area tiles' tooltips survive.
                w.bind("<Enter>", lambda e, k=r["key"]: self._explore_set_hilite(k), add="+")
                w.bind("<Leave>", lambda e: self._explore_set_hilite(None), add="+")

            # Click (anywhere except the ✕/👁 controls, which have their own
            # actions) — show this rig's report on the right, same as
            # clicking its chip above the report panel.
            select_widgets = [card, row1, sw, name_lbl, stats_lbl] + extra_widgets
            for w in select_widgets:
                w.bind("<Button-1>", lambda e, k=r["key"]: self._explore_select_rig_for_report(k))

    def _explore_save_rig_from_card(self, key):
        """Explore card's "☆ Save as rig" — name it, save it, show the named look."""
        r = next((x for x in self._explore_rigs if x["key"] == key), None)
        if r is None:
            return
        name = simpledialog.askstring(
            "Save as rig", "Name this rig:",
            initialvalue=f"{r['scope']} · {r['camera']}", parent=self.root)
        if not name or not name.strip():
            return
        snap = {"scope": r["scope"], "reduction": r["reduction"],
                "camera": r["camera"], "filter": self._explore_rig_filter(r)}
        if name.strip() == "Custom…":
            messagebox.showerror("Reserved name",
                                 "\"Custom…\" is a reserved label — please choose another name.")
            return
        if self._save_rig_snapshot(name, snap, parent=self.root):
            self._show_toast(f"Saved rig: {name.strip()}")
            self._update_rig_indicator()
            self._explore_refresh_cards()

    def _explore_set_hilite(self, key):
        """Set / clear the hover-highlighted rig and redraw the frames."""
        if key == self._explore_hilite:
            return
        self._explore_hilite = key
        self._explore_redraw()

    def _explore_toggle_rig(self, key):
        """Toggle a rig frame's visibility (its color slot is retained)."""
        for r in self._explore_rigs:
            if r["key"] == key:
                r["visible"] = not r["visible"]
                break
        self._explore_refresh_cards()
        self._explore_ensure_image()   # span may shrink/grow with visibility

    def _explore_remove_rig(self, key):
        """Remove a rig from the comparison, freeing its color slot."""
        self._explore_hilite = None
        self._explore_rigs = [r for r in self._explore_rigs if r["key"] != key]
        if self._explore_active_rig_key == key:
            # Fall back to whichever rig is now last in the list (or none
            # left at all) — same "most recent" default _explore_analyze uses.
            self._explore_active_rig_key = self._explore_rigs[-1]["key"] if self._explore_rigs else None
        self._explore_refresh_cards()
        self._explore_refresh_report()
        self._explore_ensure_image()

    def _explore_clear(self):
        """Remove all analyzed rigs (keeps the target and image)."""
        if not self._explore_rigs:
            return
        self._explore_hilite = None
        self._explore_rigs = []
        self._explore_active_rig_key = None
        self._explore_refresh_cards()
        self._explore_refresh_report()
        self._explore_redraw()

    # ── Report panel ─────────────────────────────────────────────────────

    def _explore_select_rig_for_report(self, key):
        """Rig chip or rail-card clicked — show that rig's report on the
        right. Independent of hover (which only highlights the canvas
        frame) and of the eye toggle (which only affects overlay visibility)."""
        if key == self._explore_active_rig_key:
            return
        self._explore_active_rig_key = key
        self._explore_refresh_cards()
        self._explore_refresh_report()

    def _explore_compute_report(self, r):
        """Compute the framing/exposure/window/moon figures for one
        analyzed Explore rig against the currently loaded target.

        Returns a dict of computed values, or None if there's no target
        or camera data to compute from. r's own fov_w/fov_h/scale/eff_fl/
        f_ratio are reused as-is — only the exposure/window/moon figures
        (which need the target, the rig's filter_mode captured at analyze
        time, and the live global Bortle setting) are computed here.
        """
        t = self._explore_target
        c = self.data["cameras"].get(r["camera"])
        if t is None or c is None:
            return None

        scale = r["scale"]
        if scale < 0.67:
            status, tag = "Over-sampled", "warning"
        elif scale <= 2.0:
            status, tag = "Optimal", "optimal"
        else:
            status, tag = "Under-sampled", "warning"
        fr = self._target_framing(t, r["fov_w"], r["fov_h"])
        f_fits = fr["fits"]

        b_data = BORTLE_FACTORS.get(self.bortle_choice.get(),
                                    BORTLE_FACTORS.get("4 (Rural/Suburban)"))
        is_color = r.get("is_color", True)
        rf = 1.0 if is_color else self._rf_for_filter_mode(r.get("filter_mode") or "Mono Lum")
        exp, sky_flux, read_noise = _recommended_sub_exposure(c, r["f_ratio"], rf, b_data)
        if sky_flux * exp > float(read_noise) ** 2 * 5:
            regime_text, regime_tag = "Sky-limited ✓", "amber"
        elif sky_flux * exp > float(read_noise) ** 2:
            regime_text, regime_tag = "Transitional", "highlight"
        else:
            regime_text, regime_tag = "Read-noise limited", "warning"

        moon_tag, _icon, _note, moon_impact, illum_pct, sep_deg = \
            self._moon_condition(t["ra_deg"], t["dec_deg"])

        win_start = win_end = win_hrs = peak_t = peak_a = transit_str = None
        min_alt = self._min_alt()
        lat, lon = self._get_saved_location()
        if lat is not None:
            win_start, win_end, win_hrs, peak_t, peak_a, _ = _calc_best_imaging_window(
                t["ra_deg"], t["dec_deg"], lat, lon, min_alt=min_alt)
            try:
                transit_str = _calc_transit_time(t["ra_deg"], lon)
            except Exception:
                transit_str = None

        return dict(
            status=status, tag=tag, f_fits=f_fits, fr=fr, exp=exp, sky_flux=sky_flux,
            read_noise=read_noise, regime_text=regime_text, regime_tag=regime_tag,
            moon_tag=moon_tag, moon_impact=moon_impact, illum_pct=illum_pct, sep_deg=sep_deg,
            win_start=win_start, win_end=win_end, win_hrs=win_hrs, peak_t=peak_t, peak_a=peak_a,
            transit_str=transit_str, min_alt=min_alt,
        )

    def _explore_refresh_report(self):
        self._explore_update_pa_match()
        self._explore_refresh_report_body()

    def _explore_refresh_report_body(self):
        """Rebuild the rig-chip row and the analysis report body for
        whichever rig is currently active (any one of the up-to-6
        analyzed rigs)."""
        chip_frame = self._explore_chip_frame
        for w in chip_frame.winfo_children():
            w.destroy()

        txt = self._explore_report_txt
        txt.delete('1.0', tk.END)

        if not self._explore_rigs:
            txt.insert(tk.END, "Analyze a rig on the left to see its\n"
                                "framing, exposure, tonight's window,\n"
                                "and moon report here.", "dim")
            return

        active_key = self._explore_active_rig_key
        if active_key not in {r["key"] for r in self._explore_rigs}:
            active_key = self._explore_rigs[-1]["key"]
            self._explore_active_rig_key = active_key

        for r in self._explore_rigs:
            is_active = (r["key"] == active_key)
            chip = tk.Label(chip_frame, text=f"●  {r['scope']} · {r['camera']}",
                            bg="#0f2233" if is_active else "#1a2b3c",
                            fg=r["color"] if is_active else "#8899aa",
                            font=("Helvetica", 8, "bold" if is_active else "normal"),
                            padx=8, pady=3, cursor="hand2")
            chip.pack(side="left", padx=(0, 5), pady=(0, 6))
            chip.bind("<Button-1>", lambda e, k=r["key"]: self._explore_select_rig_for_report(k))

        r = next(rr for rr in self._explore_rigs if rr["key"] == active_key)
        rep = self._explore_compute_report(r)
        t = self._explore_target

        common = t['common'].split(';')[0].strip() if t and t.get('common') else ""
        txt.insert(tk.END, f"{r['scope']} · {r['camera']} · {r['reduction']}\n", "header")
        if t is not None:
            txt.insert(tk.END, f"{t['id']}{('  —  ' + common) if common else ''}\n", "dim")

        if rep is None:
            txt.insert(tk.END, "\nNo target loaded — search for one to see\n"
                                "this rig's framing, exposure and window report.", "dim")
            return

        txt.insert(tk.END, "\n━ FRAMING ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n", "sec_framing")
        txt.insert(tk.END, "  Image scale: ", "dim")
        txt.insert(tk.END, f"{r['scale']:.2f}\"/px ", "highlight")
        txt.insert(tk.END, f"({rep['status']})\n", rep['tag'])
        txt.insert(tk.END, "  Focal length: ", "dim")
        txt.insert(tk.END, f"{r['eff_fl']:.0f}mm (f/{r['f_ratio']:.1f})\n")
        txt.insert(tk.END, "  FOV: ", "dim")
        txt.insert(tk.END, f"{r['fov_w']:.2f}° × {r['fov_h']:.2f}°\n")
        fr = rep['fr']
        txt.insert(tk.END, "  Framing: ", "dim")
        if fr["fits"]:
            txt.insert(tk.END, f"✅ Fits · spans {fr['span_pct']:.0f}%", "optimal")
            txt.insert(tk.END, f" · {fr['area_pct']:.0f}% of area\n", "dim")
        else:
            txt.insert(tk.END, f"❌ Too big for sensor · spans {fr['span_pct']:.0f}%\n", "warning")
        size_note = self._target_size_note(fr)
        size_txt, _, src_txt = size_note.partition(" · ")
        txt.insert(tk.END, "  Target size: ", "dim")
        if fr["known"]:
            txt.insert(tk.END, size_txt)
            txt.insert(tk.END, f" · {src_txt}\n" if src_txt else "\n", "dim")
        else:
            txt.insert(tk.END, size_note + "\n", "dim")

        txt.insert(tk.END, "\n━ EXPOSURE ━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n", "sec_exposure")
        txt.insert(tk.END, "  Recommended sub: ", "dim")
        txt.insert(tk.END, f"{rep['exp']:.1f}s\n", "amber")
        txt.insert(tk.END, "  Sky flux: ", "dim")
        txt.insert(tk.END, f"{rep['sky_flux']:.1f} e⁻/px/s\n")
        txt.insert(tk.END, "  Read noise: ", "dim")
        txt.insert(tk.END, f"{rep['read_noise']} e⁻\n")
        txt.insert(tk.END, "  Regime: ", "dim")
        txt.insert(tk.END, f"{rep['regime_text']}\n", rep['regime_tag'])

        txt.insert(tk.END, "\n━ TONIGHT'S WINDOW ━━━━━━━━━━━━━━━━━━━━\n", "sec_window")
        if rep['win_start']:
            txt.insert(tk.END, "  Window: ", "dim")
            txt.insert(tk.END, f"{rep['win_start']} – {rep['win_end']}", "optimal")
            txt.insert(tk.END, f"  ({rep['win_hrs']}h)\n", "optimal")
            txt.insert(tk.END, "  Peak alt: ", "dim")
            txt.insert(tk.END, f"{rep['peak_a']}° at {rep['peak_t']}\n")
            if rep['transit_str']:
                txt.insert(tk.END, "  Transit: ", "dim")
                txt.insert(tk.END, f"{rep['transit_str']}\n")
        else:
            txt.insert(tk.END, "  ")
            txt.insert(tk.END,
                f"⚠️ Target below {int(rep['min_alt'])}° during all dark hours tonight\n",
                "warning")

        txt.insert(tk.END, "\n━ MOON ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n", "sec_moon")
        txt.insert(tk.END, "  Separation: ", "dim")
        txt.insert(tk.END, f"{rep['sep_deg']:.0f}°\n", rep['moon_tag'])
        txt.insert(tk.END, "  Illumination: ", "dim")
        txt.insert(tk.END, f"{rep['illum_pct']}%\n", rep['moon_tag'])
        txt.insert(tk.END, "  Impact: ", "dim")
        txt.insert(tk.END, f"{rep['moon_impact']}\n", rep['moon_tag'])

    def _kick_explore_paint(self):
        """Kick the finicky Explore widgets into painting (macOS Cocoa Tk)."""
        self._kick_paint([self.explore_canvas, self.explore_search, self._explore_report_txt])

    def _explore_open_sky_map(self):
        """Explore tab's "Show Sky Map" button — centers the map on
        whatever Explore currently has loaded, framed by the active rig's
        FOV (the one shown in the report panel) rather than the Frame
        dialog's own, separate, framing state. _explore_pa_deg is already a
        sky PA (see _explore_redraw's comment), so it's passed straight
        through with no _screen_to_sky_pa conversion needed.

        The active card's setup also becomes Tonight's Plan's equipment
        (saved rig → applied by name; unsaved → chips set, rig chip reads
        "Custom…"), so a framing sent back from the map lands on the rig
        the map is drawing. Existing plan rows keep their own equipment.
        """
        t = self._explore_target
        if not t:
            messagebox.showinfo(
                "No Target",
                "Search for a target on the Explore tab first, then open the sky map.")
            return
        fovw = fovh = 0.0
        rig = None
        active_key = self._explore_active_rig_key
        for r in self._explore_rigs:
            if r["key"] == active_key:
                fovw, fovh = r["fov_w"], r["fov_h"]
                filt = self._explore_rig_filter(r)
                already = self._explore_rig_on_tonight(r)
                label = self._sync_rig_to_app(r["scope"], r["camera"], r["reduction"], filt)
                if not already:
                    self._show_toast(f"Tonight's Plan now using {label}", duration_ms=2600)
                rig = self._skymap_current_rig()
                break
        self._launch_sky_map(t, fovw, fovh, self._explore_pa_deg,
                             rig=rig or self._skymap_current_rig())

    def _launch_sky_map(self, t, fovw_deg, fovh_deg, pa_deg, rig=None):
        """Shared sky-map launcher — feeds the embedded d3-celestial
        explorer (a pywebview window in a separate process) a target
        center, framed FOV, position angle and theme via a localhost URL.
        Coordinates — not the object id — are passed, so Sharpless/Caldwell
        targets resolve correctly. Falls back to the default browser when
        pywebview/WebView2 is unavailable.

        ``rig`` ({scope, camera, reduction, filter_mode}) is the rig whose
        frame the map draws; framings sent back from the map's composer are
        added to Tonight's Plan with that same rig (see _skymap_api_tonight).
        """
        ra, dec = t.get("ra_deg"), t.get("dec_deg")
        if ra is None or dec is None:
            messagebox.showinfo(
                "No Coordinates",
                "This target has no coordinates to center the sky map on.")
            return

        skymap_dir = _resource_path("skymap")
        if not skymap_dir.is_dir() or not (skymap_dir / "skymap.html").exists():
            messagebox.showwarning(
                "Sky Map Assets Missing",
                "The sky-map files were not found next to the app.\n"
                "Expected a 'skymap' folder containing skymap.html.")
            return

        port = self._ensure_skymap_server(skymap_dir)
        if not port:
            return
        # What this window was opened with — read by the /api/tonight handler.
        self._skymap_target = t
        self._skymap_rig = rig or self._skymap_current_rig()
        info = self._skymap_rig_info(self._skymap_rig)
        rig_label = info["label"]
        # An unsaved setup is remembered so the map's rig menu can offer it
        # (with "Save as rig…") even after switching to a saved rig.
        self._skymap_trial_rig = None if info["saved"] else dict(self._skymap_rig)
        if not (fovw_deg and fovh_deg) and info["fovw"]:
            fovw_deg, fovh_deg = info["fovw"], info["fovh"]

        params = {
            "ra":      f"{float(ra):.5f}",
            "dec":     f"{float(dec):.5f}",
            "name":    t.get("id", ""),
            "common":  t.get("common", "").split(";")[0].strip(),
            "catalog": self._skymap_catalog_label(t.get("id", "")),
            "fovw":    f"{fovw_deg or 0.0:.4f}",
            "fovh":    f"{fovh_deg or 0.0:.4f}",
            "pa":      f"{pa_deg or 0.0:.1f}",
            "theme":   "night" if getattr(self, "night_mode", False) else "day",
            "rig":     rig_label,
            "rigcolor": info["color"],
            "key":     self._skymap_key,
            # Remembered Layers / labels / magnitude / Hide planned settings
            "prefs":   json.dumps(self.data.get("settings", {}).get("skymap_prefs") or {},
                                  separators=(",", ":")),
        }
        # Active catalog tier → which star/DSO files the map loads + mag ceiling.
        tier = SKYMAP_TIERS.get(self._skymap_active_tier(), SKYMAP_TIERS["lean"])
        params["stars"] = tier["stars"]
        params["dsos"] = tier["dsos"]
        params["maglimit"] = str(tier["maglimit"])
        url = (f"http://127.0.0.1:{port}/skymap.html?"
               + urllib.parse.urlencode(params))
        self._spawn_skymap_viewer(url)

    @staticmethod
    def _skymap_catalog_label(name):
        """Best-effort catalog name for the sky-map badge, from the object id."""
        n = (name or "").upper().replace(" ", "")
        if n.startswith("SH2"):
            return "Sharpless"
        if n.startswith("NGC"):
            return "NGC"
        if n.startswith("IC"):
            return "IC"
        if n.startswith("M") and n[1:].isdigit():
            return "Messier"
        if n.startswith("C") and n[1:].isdigit():
            return "Caldwell"
        return ""

    # ─── Sky-map frame composer → Tonight's Plan (/api/tonight) ─────────
    # d3-celestial DSO type codes → the app's object categories, for custom
    # targets created from sky-map-only objects (LBN, LDN, vdB, Ced…).
    _SKYMAP_TYPE_TO_CATEGORY = {
        "g": "Galaxy", "s": "Galaxy", "s0": "Galaxy", "sd": "Galaxy",
        "e": "Galaxy", "i": "Galaxy", "gg": "Galaxy",
        "en": "Nebula", "bn": "Nebula", "sfr": "Nebula", "rn": "Nebula",
        "dn": "Nebula", "snr": "Nebula", "pn": "Planetary Nebula",
        "oc": "Open Cluster", "gc": "Globular Cluster",
        "ast": "Asterism", "pos": "Asterism",
    }

    def _skymap_current_rig(self):
        """The main rig chip's selection, in the shape _launch_sky_map takes."""
        return {"scope": self.scope_choice.get(), "camera": self.camera_choice.get(),
                "reduction": self.reduction_factor.get(),
                "filter_mode": self.filter_mode.get()}

    def _skymap_rig_filter(self, rig):
        """A sky-map rig dict's filter in saved-rig terms ("" for color cameras)."""
        if self._camera_is_color(rig.get("camera") or ""):
            return ""
        return rig.get("filter_mode") or rig.get("filter") or ""

    def _skymap_rig_info(self, rig):
        """Everything the map needs to draw/label a rig: name (saved rigs
        only), label, gear, FOV and accent color (same color as its plan
        cards and timeline bars)."""
        scope, cam = rig.get("scope") or "", rig.get("camera") or ""
        red = self._red_str(rig.get("reduction"))
        filt = self._skymap_rig_filter(rig)
        saved = self._rig_matching(scope, cam, red, filt)
        fov = self._rig_fov(scope, cam, red) or (0.0, 0.0)
        return {"name": saved.get("name", "") if saved else "",
                "label": saved.get("name", "") if saved else
                         " · ".join(x for x in (scope, cam) if x),
                "saved": saved is not None,
                "scope": scope, "camera": cam, "reduction": red, "filter": filt,
                "fovw": round(fov[0], 4), "fovh": round(fov[1], 4),
                "color": self._get_rig_accent_color(scope, cam)}

    def _skymap_api_rigs(self):
        """GET /api/rigs — the map's rig menu: the unsaved setup the map was
        opened with (if any, and still unsaved) first, then every saved rig."""
        def _get():
            cur = getattr(self, "_skymap_rig", None) or self._skymap_current_rig()
            cur_info = self._skymap_rig_info(cur)
            items = []
            trial = getattr(self, "_skymap_trial_rig", None)
            if trial is not None:
                ti = self._skymap_rig_info(trial)
                if ti["saved"]:
                    self._skymap_trial_rig = None      # saved elsewhere since
                else:
                    ti["id"] = "__trial__"
                    ti["current"] = not cur_info["saved"]
                    items.append(ti)
            for rig in self.data.get("settings", {}).get("rigs", []):
                if not rig.get("name"):
                    continue
                ri = self._skymap_rig_info({"scope": rig.get("scope"), "camera": rig.get("camera"),
                                            "reduction": rig.get("reduction"),
                                            "filter_mode": rig.get("filter")})
                ri.update({"id": rig["name"], "name": rig["name"], "label": rig["name"],
                           "saved": True,
                           "current": cur_info["saved"] and cur_info["name"] == rig["name"]})
                items.append(ri)
            return {"ok": True, "rigs": items, "current": cur_info}
        try:
            return self._run_on_tk(_get)
        except TimeoutError as exc:
            return {"ok": False, "error": str(exc)}

    # Keys the map may remember, and their allowed values (anything else in a
    # /api/prefs body is dropped).
    _SKYMAP_PREF_LAYERS = ("conlines", "connames", "grid", "mw", "bounds")
    _SKYMAP_PREF_DSO = ("gal", "neb", "dark", "clu", "rem")
    _SKYMAP_PREF_LABELS = ("stars", "dsos", "lens")

    def _skymap_api_prefs(self, body):
        """POST /api/prefs — the map's Layers panel, deep-sky groups, label
        HUD, magnitude slider and Hide planned, saved to the gear file so the
        next map opens the same way (the map window's own storage doesn't
        survive closing it)."""
        def _bools(src, keys):
            src = src if isinstance(src, dict) else {}
            return {k: src[k] for k in keys if isinstance(src.get(k), bool)}
        labels = body.get("labels") if isinstance(body.get("labels"), dict) else {}
        prefs = {"layers": _bools(body.get("layers"), self._SKYMAP_PREF_LAYERS),
                 "dso": _bools(body.get("dso"), self._SKYMAP_PREF_DSO),
                 "labels": _bools(labels, self._SKYMAP_PREF_LABELS)}
        if labels.get("density") in (0, 1, 2):
            prefs["labels"]["density"] = labels["density"]
        try:
            mag = float(body.get("mag"))
            if math.isfinite(mag):
                prefs["mag"] = round(max(0.0, min(20.0, mag)), 1)
        except (TypeError, ValueError):
            pass
        if isinstance(body.get("hidePlanned"), bool):
            prefs["hidePlanned"] = body["hidePlanned"]

        def _save():
            settings = self.data.setdefault("settings", {})
            if settings.get("skymap_prefs") != prefs:
                settings["skymap_prefs"] = prefs
                self._persist_data()
            return {"ok": True}
        try:
            return self._run_on_tk(_save)
        except TimeoutError as exc:
            return {"ok": False, "error": str(exc)}

    def _skymap_api_select_rig(self, body):
        """POST /api/rig {id} — switch the map's rig (a saved rig's name, or
        "__trial__" for the unsaved setup). Synced to Tonight's Plan the same
        way opening the map does."""
        rid = str(body.get("id") or "")

        def _do():
            if rid == "__trial__":
                rig = getattr(self, "_skymap_trial_rig", None)
                if rig is None:
                    return {"ok": False, "error": "That setup is no longer available."}
                scope, cam = rig.get("scope"), rig.get("camera")
                red, filt = rig.get("reduction"), self._skymap_rig_filter(rig)
            else:
                saved = self._find_rig(rid)
                if saved is None:
                    return {"ok": False, "error": f"No saved rig named '{rid}'."}
                scope, cam = saved.get("scope"), saved.get("camera")
                red, filt = saved.get("reduction"), saved.get("filter") or ""
            if (scope not in self.data.get("scopes", {})
                    or cam not in self.data.get("cameras", {})):
                return {"ok": False, "error": "That rig's scope or camera is no longer in your gear."}
            label = self._sync_rig_to_app(scope, cam, red, filt)
            self._skymap_rig = self._skymap_current_rig()
            info = self._skymap_rig_info(self._skymap_rig)
            self._show_toast(f"Tonight's Plan now using {label}", duration_ms=2600)
            self._skymap_log(f"Sky map rig -> {label}")
            return {"ok": True, "rig": info}
        try:
            return self._run_on_tk(_do)
        except TimeoutError as exc:
            return {"ok": False, "error": str(exc)}

    def _skymap_api_save_rig(self, body):
        """POST /api/saverig {name} — save the map's unsaved setup as a rig.
        Duplicate names are refused (the map asks for another name) rather
        than overwritten from a window the app's dialogs would sit behind."""
        name = str(body.get("name") or "").strip()[:60]

        def _do():
            trial = getattr(self, "_skymap_trial_rig", None)
            if trial is None:
                return {"ok": False, "error": "There's no unsaved setup to save."}
            if not name or name == "Custom…":
                return {"ok": False, "error": "Please enter a name for this rig."}
            if self._find_rig(name) is not None:
                return {"ok": False, "error": f"A rig named '{name}' already exists."}
            snap = {"scope": trial.get("scope") or "",
                    "reduction": self._red_str(trial.get("reduction")),
                    "camera": trial.get("camera") or "",
                    "filter": self._skymap_rig_filter(trial)}
            if not self._save_rig_snapshot(name, snap):
                return {"ok": False, "error": "The rig couldn't be saved."}
            self._skymap_trial_rig = None
            # If the map (and the app's chips) are on that setup, the app's
            # rig chip takes the new name instead of reading "Custom…".
            cur = getattr(self, "_skymap_rig", None) or self._skymap_current_rig()
            cur_info = self._skymap_rig_info(cur)
            if cur_info["name"] == name and self._explore_rig_like_chips(cur):
                self._apply_rig(self._find_rig(name))
            self._show_toast(f"Saved rig: {name}")
            self._skymap_log(f"Sky map saved rig '{name}'")
            return {"ok": True, "rig": self._skymap_rig_info(cur)}
        try:
            return self._run_on_tk(_do)
        except TimeoutError as exc:
            return {"ok": False, "error": str(exc)}

    def _explore_rig_like_chips(self, rig):
        """True when a sky-map rig dict is what the app's chips show now."""
        snap = self._current_rig_snapshot()
        return (snap["scope"] == rig.get("scope") and snap["camera"] == rig.get("camera")
                and abs(self._red_float(snap["reduction"]) - self._red_float(rig.get("reduction"))) < 1e-6)

    def _run_on_tk(self, fn, timeout=15.0):
        """Run ``fn`` on the Tk main thread and return its result.

        For the sky-map server's request threads: Tk widgets/variables must
        only be touched from the main thread, so work is queued with
        root.after (the same pattern the background scans use) and this
        thread waits for it.  Raises TimeoutError if the main thread is
        stuck (e.g. a native modal dialog is open).

        The request thread never calls into Tk itself — not even
        ``root.after``: it only puts the job on a plain queue that the main
        thread drains (_pump_tk_queue).  Cross-thread Tcl calls are what
        behave differently between the macOS and Windows Tk builds (on
        Windows they can stall or be dropped until the next UI event), so
        the hand-off uses none.
        """
        if threading.current_thread() is threading.main_thread():
            return fn()
        done, box = threading.Event(), {}

        def _w():
            try:
                box["v"] = fn()
            except Exception as exc:
                box["e"] = exc
            finally:
                done.set()
        self._tk_jobs.put(_w)
        if not done.wait(timeout):
            raise TimeoutError("the app is busy — close any open dialog and try again")
        if "e" in box:
            raise box["e"]
        return box["v"]

    def _pump_tk_queue(self):
        """Main-thread side of _run_on_tk: run queued jobs, re-arm.

        Polls every 40 ms while the sky map is sending requests and backs
        off to 200 ms when it's idle, so an open-all-night session isn't
        waking the CPU 25 times a second for nothing."""
        ran = False
        try:
            while True:
                self._tk_jobs.get_nowait()()
                ran = True
        except queue.Empty:
            pass
        except Exception:
            ran = True
        delay = getattr(self, "_tk_pump_delay", 40)
        delay = 40 if ran else min(200, delay + 40)
        self._tk_pump_delay = delay
        try:
            self.root.after(delay, self._pump_tk_queue)
        except tk.TclError:
            pass                                   # app closing

    @staticmethod
    def _clean_target_name(raw):
        """A target name that's safe everywhere it ends up — plan rows, the
        NINA target set, and file paths NINA may build from it."""
        n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(raw or ""))
        return re.sub(r"\s+", " ", n).strip()[:60]

    @staticmethod
    def _field_name(ra_deg, dec_deg):
        """Default name for a custom field, e.g. 'Field J2058+4420'."""
        h = (ra_deg % 360.0) / 15.0
        hh, mm = int(h), int((h - int(h)) * 60)
        a = abs(dec_deg)
        dd, dm = int(a), int((a - int(a)) * 60)
        return f"Field J{hh:02d}{mm:02d}{'-' if dec_deg < 0 else '+'}{dd:02d}{dm:02d}"

    def _skymap_ci_index(self):
        """Case/space-insensitive lookup over targets + common names (cached,
        rebuilt when either dict grows)."""
        n = len(self.targets) + len(self.common_names_map)
        cache = getattr(self, "_skymap_ci", None)
        if not cache or cache[0] != n:
            idx = {}
            for d in (self.common_names_map, self.targets):   # targets win
                for k, v in d.items():
                    idx[str(k).replace(" ", "").upper()] = v
            self._skymap_ci = (n, idx)
        return self._skymap_ci[1]

    def _skymap_resolve(self, obj_id, ra_deg=None, dec_deg=None):
        """Find a sky-map object ("NGC 7000", "M31", "Sh2 155", "C 41") in the
        app's own catalog.  When a position is given, a match more than 1°
        away is rejected — protects against a stray alias collision."""
        raw = (obj_id or "").strip()
        if not raw:
            return None
        compact = raw.replace(" ", "").upper()
        cands = [compact, self._normalize_catalog_key(compact)]
        m = re.match(r"^SH2[-_]?(\d+)$", compact)
        if m:
            cands += [f"SH2-{int(m.group(1))}", f"Sh2-{int(m.group(1))}"]
        t = None
        for c in cands:
            t = self.targets.get(c) or self.common_names_map.get(c)
            if t:
                break
        if not t:
            idx = self._skymap_ci_index()
            for c in cands:
                t = idx.get(c.upper())
                if t:
                    break
        if t and ra_deg is not None and dec_deg is not None:
            d1, d2 = math.radians(dec_deg), math.radians(t["dec_deg"])
            cos_sep = (math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2)
                       * math.cos(math.radians(ra_deg - t["ra_deg"])))
            if math.degrees(math.acos(max(-1.0, min(1.0, cos_sep)))) > 1.0:
                return None
        return t

    def _make_custom_target(self, name, ra_deg, dec_deg, obj=None):
        """A catalog-shaped record for a target the app's catalog doesn't
        have: a sky-map-only object (keeps its own name, size and type) or a
        free sky position.  Not registered until it's actually committed."""
        obj = obj or {}
        size_maj = size_min = 0.0
        nums = re.findall(r"\d+(?:\.\d+)?", str(obj.get("dim") or ""))
        if nums:
            size_maj = float(nums[0])
            size_min = float(nums[1]) if len(nums) > 1 else size_maj
        key = name.replace(" ", "").upper()
        clash = self.targets.get(key) or self.common_names_map.get(key)
        if clash and not clash.get("custom"):
            name = f"{name} field"          # never shadow a real catalog object
        return {
            "id": name, "common": obj.get("common") or "",
            "size_maj": size_maj, "size_min": size_min,
            "ra_deg": ra_deg % 360.0, "dec_deg": dec_deg,
            "obj_type": (self._SKYMAP_TYPE_TO_CATEGORY.get(obj.get("type") or "", "Other")
                         if obj.get("type") else "Field"),
            "v_mag": None, "surf_br": None, "catalogs": set(), "custom": True,
            "size_src": "sky map",
        }

    def _register_custom_target(self, rec):
        """Make a custom target findable like a catalog one (plan search,
        Frame dialog, pinned grid cards) for the rest of the session."""
        key = rec["id"].replace(" ", "").upper()
        if key not in self.targets:
            self.targets[key] = rec
        if rec["id"].upper() not in self.searchable_names:
            self.searchable_names.append(rec["id"].upper())

    def _register_plan_customs(self):
        """After loading a session: re-register any plan target the catalog
        doesn't know (custom fields / sky-map-only objects), from the plan
        row's own name and coordinates."""
        for e in self._plan_entries:
            tid = e.get("target_id") or ""
            key = tid.replace(" ", "").upper()
            if not tid or self.targets.get(key) or self.common_names_map.get(key):
                continue
            try:
                ra, dec = float(e["ra_deg"]), float(e["dec_deg"])
            except (KeyError, TypeError, ValueError):
                continue
            self._register_custom_target({
                "id": tid, "common": e.get("common") or "", "size_maj": 0.0,
                "size_min": 0.0, "ra_deg": ra, "dec_deg": dec,
                "obj_type": "Field" if tid.startswith("Field ") else "Other",
                "v_mag": None, "surf_br": None, "catalogs": set(), "custom": True})

    def _skymap_api_tonight(self, body):
        """POST /api/tonight — the sky map's "Send framing → Tonight".

        Runs on a server thread.  Body: {name, ra, dec, pa, object, force}
        where ra/dec is the frame center (J2000 deg), pa the NINA sky PA and
        object what the frame is framing ({kind:"target"} for the target the
        map was opened on, {kind:"dso", id, type, dim, common} for a map
        object — each with the map's ra/dec for it, since the frame may be
        nudged off-center — or null for a free field).

        Commits exactly like the Frame dialog's Confirm: the rig the map was
        opened with, allow_update_framing=True (re-sending an already-planned
        target updates its pointing/rotation).  A short or missing imaging
        window is returned as {confirm: true} for the map to ask about, and
        the map re-sends with force=true.
        """
        try:
            ra, dec = float(body.get("ra")), float(body.get("dec"))
            pa = float(body.get("pa") or 0.0) % 360.0
        except (TypeError, ValueError):
            return {"ok": False, "error": "The frame position was missing."}
        if not (math.isfinite(ra) and math.isfinite(dec) and -90.0 <= dec <= 90.0):
            return {"ok": False, "error": "The frame position was invalid."}
        ra %= 360.0
        obj = body.get("object") if isinstance(body.get("object"), dict) else None
        name = self._clean_target_name(body.get("name")) or \
            self._clean_target_name((obj or {}).get("id")) or self._field_name(ra, dec)
        force = bool(body.get("force"))
        # Where the map had the object the frame is on (the frame center can
        # be offset from it — a nudge to take in a neighbor).
        try:
            obj_ra = float(obj["ra"]) % 360.0 if obj and obj.get("ra") is not None else ra
            obj_dec = float(obj["dec"]) if obj and obj.get("dec") is not None else dec
        except (TypeError, ValueError):
            obj_ra, obj_dec = ra, dec

        def _prep():
            rig = getattr(self, "_skymap_rig", None) or self._skymap_current_rig()
            scope, cam = rig.get("scope"), rig.get("camera")
            if (not scope or not cam or scope not in self.data.get("scopes", {})
                    or cam not in self.data.get("cameras", {})):
                return {"error": "Choose a scope and camera in the app (rig chip), "
                                 "then reopen the sky map."}
            t = None
            if obj and obj.get("kind") == "target":
                t = getattr(self, "_skymap_target", None)
            elif obj and obj.get("kind") == "dso":
                t = self._skymap_resolve(obj.get("id"), obj_ra, obj_dec)
            on_object = t is not None
            if t is None:
                # A sky-map-only object keeps its own position as the target
                # (the frame center becomes its framing); a free field is
                # simply the frame center.
                t = (self._make_custom_target(name, obj_ra, obj_dec, obj) if obj
                     else self._make_custom_target(name, ra, dec, None))
            filter_mode = rig.get("filter_mode") or self.filter_mode.get()
            existing = any(pe["target_id"] == t["id"] and pe.get("scope") == scope
                           and pe.get("camera") == cam and pe.get("filter_mode") == filter_mode
                           for pe in self._plan_entries)
            lat, lon = self._get_saved_location()
            try:
                min_alt = self._min_alt()
            except (TypeError, ValueError):
                min_alt = 20.0
            try:
                reduction = float(str(rig.get("reduction") or "1").rstrip("×x"))
            except ValueError:
                reduction = 1.0
            return {"t": t, "on_object": on_object,
                    "scope": scope, "cam": cam, "filter_mode": filter_mode,
                    "reduction": reduction, "bortle": self.bortle_choice.get(),
                    "existing": existing, "lat": lat, "lon": lon, "min_alt": min_alt}

        try:
            prep = self._run_on_tk(_prep)
        except TimeoutError as exc:
            return {"ok": False, "error": f"Couldn't add it: {exc}."}
        if "error" in prep:
            return {"ok": False, "error": prep["error"]}
        t = prep["t"]

        # Same imaging-window check the app's own add does, but answered in
        # the map window (where the user is) instead of a dialog behind it.
        if not force and not prep["existing"]:
            if prep["lat"] is None or prep["lon"] is None:
                return {"ok": False, "confirm": True,
                        "message": "No observer location is set, so tonight's imaging "
                                   "window can't be checked."}
            try:
                _s, _e, hrs, _p, _pa, _d = _calc_best_imaging_window(
                    t["ra_deg"], t["dec_deg"], prep["lat"], prep["lon"],
                    min_alt=prep["min_alt"])
                hrs = hrs or 0.0
            except Exception:
                hrs = None
            if hrs is not None and hrs < 0.5:
                msg = (f"{t['id']} has no imaging window tonight."
                       if hrs == 0.0 else
                       f"{t['id']} has only {int(round(hrs * 60))} min of imaging "
                       f"window tonight.")
                return {"ok": False, "confirm": True, "message": msg}

        # Framing an app-catalog object (or the launched target): carry the
        # frame's offset from the object over onto the app's OWN catalog
        # position — the sky map's copy of an object can sit an arcminute or
        # two away from it, and that difference must not leak into the
        # framing.  Un-nudged, this lands exactly on the catalog position.
        if prep["on_object"]:
            d_ra = ((ra - obj_ra + 540.0) % 360.0) - 180.0
            cos_o = math.cos(math.radians(obj_dec))
            cos_t = math.cos(math.radians(t["dec_deg"]))
            d_ra = d_ra * cos_o / cos_t if abs(cos_t) > 1e-6 else d_ra
            ra = (t["ra_deg"] + d_ra) % 360.0
            dec = max(-90.0, min(90.0, t["dec_deg"] + (dec - obj_dec)))

        def _commit():
            if t.get("custom"):
                self._register_custom_target(t)
            self._mark_grid_touched(t["id"])
            self._add_target_to_plan_direct(
                t, prep["scope"], prep["cam"], prep["bortle"], prep["filter_mode"],
                prep["reduction"], rotation_angle=round(pa, 1),
                framed_ra_deg=ra, framed_dec_deg=dec, report_text="",
                allow_update_framing=True, confirm_short_window=False)
        try:
            self._run_on_tk(_commit)
        except TimeoutError as exc:
            return {"ok": False, "error": f"Couldn't add it: {exc}."}
        verb = "framing updated in" if prep["existing"] else "added to"
        self._skymap_log(f"Sky map -> plan: {t['id']} center {ra:.5f},{dec:.5f} PA {pa} "
                         f"on {prep.get('scope')} / {prep.get('cam')} — {verb.split()[0]}")
        return {"ok": True, "id": t["id"],
                "message": f"{t['id']} {verb} Tonight's Plan · {prep['scope']}"}

    def _skymap_api_target(self, qs):
        """GET /api/target — data for the sky map's target card.

        Query: ra, dec (the object's position), id (sky-map ID), kind
        ("target" | "dso").  Uses the same helpers as the app's own target
        cards and Frame dialog — _sample_altitude_series, _calc_best_imaging_
        window, _moon_condition — so the numbers match everywhere.
        """
        try:
            ra, dec = float(qs.get("ra")), float(qs.get("dec"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Missing position."}
        ra %= 360.0
        kind, obj_id = qs.get("kind") or "dso", qs.get("id") or ""

        def _prep():
            t = None
            if kind == "target":
                t = getattr(self, "_skymap_target", None)
            elif obj_id:
                t = self._skymap_resolve(obj_id, ra, dec)
            if t is None:
                t = self.targets.get(obj_id.replace(" ", "").upper())
                if t is not None and not t.get("custom"):
                    t = None          # only already-registered customs here
            rig = getattr(self, "_skymap_rig", None) or self._skymap_current_rig()
            planned = [{"filter_mode": pe.get("filter_mode") or "",
                        "scope": pe.get("scope") or "", "camera": pe.get("camera") or "",
                        "same_rig": (pe.get("scope") == rig.get("scope")
                                     and pe.get("camera") == rig.get("camera"))}
                       for pe in self._plan_entries if t is not None and pe["target_id"] == t["id"]]
            try:
                min_alt = self._min_alt()
            except (TypeError, ValueError):
                min_alt = 20.0
            lat, lon = self._get_saved_location()
            return {"t": t, "planned": planned, "min_alt": min_alt, "lat": lat, "lon": lon,
                    "rig_filter": rig.get("filter_mode") or self.filter_mode.get()}
        try:
            prep = self._run_on_tk(_prep)
        except TimeoutError as exc:
            return {"ok": False, "error": str(exc)}

        t = prep["t"]
        pos = {"ra_deg": t["ra_deg"], "dec_deg": t["dec_deg"]} if t else {"ra_deg": ra, "dec_deg": dec}
        out = {"ok": True, "in_catalog": bool(t and not t.get("custom")),
               "id": t["id"] if t else obj_id, "common": (t or {}).get("common", "").split(";")[0].strip(),
               "obj_type": (t or {}).get("obj_type") or "",
               "size_maj": (t or {}).get("size_maj") or 0.0, "size_min": (t or {}).get("size_min") or 0.0,
               "v_mag": (t or {}).get("v_mag"), "min_alt": prep["min_alt"],
               "planned": prep["planned"], "rig_filter": prep["rig_filter"],
               "has_location": prep["lat"] is not None and prep["lon"] is not None}
        if not out["has_location"]:
            return out
        lat, lon = prep["lat"], prep["lon"]

        series = self._sample_altitude_series(pos, lat, lon)
        if series["dark_start_jd"] is not None and series["alts"]:
            alts, n = series["alts"], len(series["alts"])
            k = max(1, n // 72)                       # ~72 points is plenty for a card
            span_h = series["total_jd"] * 24.0
            t0 = series["times_h"][0]
            pad = 30.0 / 1440.0 / series["total_jd"]  # the helper's ±30 min padding

            def _hhmm(h):
                h %= 24.0
                return f"{int(h):02d}:{int(round((h - int(h)) * 60)) % 60:02d}"

            def _frac(hhmm):
                try:
                    hh, mm = (int(x) for x in str(hhmm).split(":")[:2])
                except ValueError:
                    return None
                return (((hh + mm / 60.0) - t0) % 24.0) / span_h

            out["curve"] = {"alts": [round(a, 1) for a in alts[::k]],
                            "dusk": _hhmm(t0 + 0.5), "dawn": _hhmm(t0 + span_h - 0.5),
                            "dusk_frac": pad, "dawn_frac": 1.0 - pad}
            try:
                ws, we, hrs, _pt, _pa, _d = _calc_best_imaging_window(
                    pos["ra_deg"], pos["dec_deg"], lat, lon, min_alt=prep["min_alt"])
            except Exception:
                ws = we = None
                hrs = 0.0
            out["window"] = {"start": ws or "", "end": we or "", "hrs": round(hrs or 0.0, 2),
                             "start_frac": _frac(ws) if ws else None,
                             "end_frac": _frac(we) if we else None}
            peak_i = max(range(n), key=lambda i: alts[i])
            out["peak"] = {"alt": round(alts[peak_i]), "time": _hhmm(series["times_h"][peak_i])}
        tag, _icon, note, impact, illum, sep = self._moon_condition(pos["ra_deg"], pos["dec_deg"])
        out["moon"] = {"tag": tag, "note": note, "impact": impact,
                       "illum": illum, "sep": round(sep)}
        return out

    def _skymap_api_plan(self):
        """GET /api/plan — tonight's plan for the map's planned framings: one
        item per target per rig (multi-filter rows collapse), at its framed
        center and rotation, with that rig's own FOV, label and accent
        color so every rig's framing draws at its true size."""
        def _get():
            rig = getattr(self, "_skymap_rig", None) or self._skymap_current_rig()
            rigs = self.data.get("settings", {}).get("rigs", [])
            seen, items = set(), []
            for pe in self._plan_entries:
                scope, cam = pe.get("scope") or "", pe.get("camera") or ""
                red = pe.get("reduction")
                if red is None:
                    # Rows added before reducers were stored: borrow a saved
                    # rig with the same scope + camera, else assume 1.0×.
                    twin = next((r for r in rigs if r.get("scope") == scope
                                 and r.get("camera") == cam), None)
                    red = twin.get("reduction") if twin else 1.0
                red_f = self._red_float(red)
                key = (pe["target_id"], scope, cam, round(red_f, 3))
                if key in seen:
                    continue
                seen.add(key)
                ra = pe.get("framed_ra_deg")
                dec = pe.get("framed_dec_deg")
                if ra is None or dec is None:
                    ra, dec = pe.get("ra_deg"), pe.get("dec_deg")
                if ra is None or dec is None:
                    continue
                fov = self._rig_fov(scope, cam, red_f) or (0.0, 0.0)
                filt = "" if self._camera_is_color(cam) else (pe.get("filter_mode") or "")
                saved = (self._rig_matching(scope, cam, red_f, filt)
                         or self._rig_matching(scope, cam, red_f, ""))
                label = saved.get("name") if saved else " · ".join(x for x in (scope, cam) if x)
                items.append({"id": pe["target_id"], "ra": float(ra), "dec": float(dec),
                              "pa": float(pe.get("rotation_angle") or 0.0),
                              "scope": scope, "camera": cam,
                              "fovw": round(fov[0], 4), "fovh": round(fov[1], 4),
                              "rig": label, "color": self._get_rig_accent_color(scope, cam),
                              "same_rig": (scope == rig.get("scope")
                                           and cam == rig.get("camera"))})
            return items
        try:
            return {"ok": True, "items": self._run_on_tk(_get)}
        except TimeoutError as exc:
            return {"ok": False, "error": str(exc)}

    def _ensure_skymap_server(self, skymap_dir):
        """Lazily start a localhost static server rooted at the sky-map folder.

        d3-celestial loads its catalog JSON via XHR, which file:// blocks, so
        the assets must be served over http.  One server (daemon thread, alive
        for the app's lifetime) feeds both the embedded window and any browser
        fallback.  Returns the bound port, or None on failure.
        """
        port = getattr(self, "_skymap_port", None)
        if port:
            return port
        if getattr(self, "_tk_jobs", None) is None:     # (main thread here)
            self._tk_jobs = queue.Queue()
            self._pump_tk_queue()
        try:
            import functools, http.server, secrets
            bundled_root = str(skymap_dir)
            user_root = str(self._skymap_catalog_root())
            app = self
            # Shared secret the page must echo in X-LB-Key on API calls, so
            # no other local web page can post into Tonight's Plan even if it
            # guessed the port.
            self._skymap_key = secrets.token_urlsafe(16)

            class _QuietHandler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    """Static files, plus the read-only sky-map API:
                    /api/target (target-card data) and /api/plan (what's
                    already in Tonight's Plan, for the map's ✓ markers)."""
                    route = self.path.split("?")[0]
                    if not route.startswith("/api/"):
                        return super().do_GET()
                    if self.headers.get("X-LB-Key") != app._skymap_key:
                        return self._json(403, {"ok": False, "error": "Not authorized."})
                    qs = {k: v[0] for k, v in urllib.parse.parse_qs(self.path.partition("?")[2]).items()}
                    try:
                        if route == "/api/target":
                            res = app._skymap_api_target(qs)
                        elif route == "/api/plan":
                            res = app._skymap_api_plan()
                        elif route == "/api/rigs":
                            res = app._skymap_api_rigs()
                        else:
                            return self._json(404, {"ok": False, "error": "Unknown API."})
                    except Exception as exc:
                        res = {"ok": False, "error": f"The app couldn't answer ({exc})."}
                    self._json(200, res)

                def do_POST(self):
                    """Sky-map → app API: /api/tonight (the target card's
                    "＋ Tonight" and the frame composer's "Send framing →
                    Tonight") and /api/log (map diagnostics → skymap.log)."""
                    route = self.path.split("?")[0]
                    if route not in ("/api/tonight", "/api/log", "/api/rig", "/api/saverig", "/api/prefs"):
                        return self.send_error(404)
                    if self.headers.get("X-LB-Key") != app._skymap_key:
                        return self._json(403, {"ok": False, "error": "Not authorized."})
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                        if n <= 0 or n > 65536:
                            raise ValueError("bad length")
                        body = json.loads(self.rfile.read(n).decode("utf-8"))
                        if not isinstance(body, dict):
                            raise ValueError("bad body")
                    except (ValueError, UnicodeDecodeError):
                        return self._json(400, {"ok": False, "error": "Malformed request."})
                    if route == "/api/log":            # the map's diagnostics
                        app._skymap_log("map: " + str(body.get("msg", ""))[:400].replace("\n", " "))
                        return self._json(200, {"ok": True})
                    try:
                        if route == "/api/rig":        # rig menu → switch rig
                            res = app._skymap_api_select_rig(body)
                        elif route == "/api/saverig":  # rig menu → Save as rig…
                            res = app._skymap_api_save_rig(body)
                        elif route == "/api/prefs":    # remembered map settings
                            res = app._skymap_api_prefs(body)
                        else:
                            res = app._skymap_api_tonight(body)
                    except Exception as exc:          # never let the server thread die
                        res = {"ok": False, "error": f"The app couldn't do that ({exc})."}
                    self._json(200, res)

                def _json(self, code, obj):
                    data = json.dumps(obj).encode("utf-8")
                    try:
                        self.send_response(code)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(data)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass   # Windows reports a closed viewer as ConnectionAborted

                def copyfile(self, source, outputfile):
                    # The viewer may navigate away / close mid-transfer; treat
                    # a dropped connection as normal rather than logging a trace.
                    try:
                        super().copyfile(source, outputfile)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass   # Windows reports a closed viewer as ConnectionAborted

                def end_headers(self):
                    # WebView2 (Windows) keeps a disk HTTP cache between runs.
                    # "no-cache" = it may keep a copy but must check with us
                    # first (we answer 304 when the file is unchanged), so an
                    # app update is always picked up without re-sending the
                    # big catalog files on every open.
                    if "Cache-Control" not in "".join(
                            h.decode("latin-1") for h in getattr(self, "_headers_buffer", [])):
                        self.send_header("Cache-Control", "no-cache")
                    super().end_headers()

                def translate_path(self, path):
                    # Prefer a downloaded catalog file (Extended/Full, in the
                    # user data dir) over the bundled lean asset of the same
                    # name; fall back to bundled for everything else.
                    bundled = super().translate_path(path)
                    try:
                        rel = os.path.relpath(bundled, bundled_root)
                        cand = os.path.join(user_root, rel)
                        if os.path.isfile(cand):
                            return cand
                    except Exception:
                        pass
                    return bundled

            handler = functools.partial(_QuietHandler, directory=bundled_root)
            class _Server(http.server.ThreadingHTTPServer):
                # The map opens ~15 files at once.  socketserver's default
                # listen backlog is 5: on macOS/Linux extra connections just
                # wait, but Windows REFUSES them — so on Windows some catalog
                # files (stars, DSOs…) failed at random and that layer was
                # missing from the map.  A deep backlog fixes it.
                request_queue_size = 128
            httpd = _Server(("127.0.0.1", 0), handler)
            httpd.daemon_threads = True
            self._skymap_httpd = httpd
            self._skymap_port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            return self._skymap_port
        except Exception as exc:
            messagebox.showerror(
                "Sky Map Error",
                f"Could not start the local sky-map server:\n{exc}")
            return None

    def _spawn_skymap_viewer(self, url):
        """Launch the sky-map viewer in a separate process (single instance).

        Relaunches this app with ``--skymap-url`` (frozen: the exe itself;
        dev: the interpreter + this script).  The child shows the pywebview
        window or, on failure, opens the browser.  A direct browser open is
        the last-ditch fallback if the relaunch itself fails.

        Only one sky-map window is kept: if one is already open, it is closed
        first so re-opening (same or new target) always yields exactly one
        window showing the current target.  (Browser-fallback tabs can't be
        deduped — we don't control the browser — but that's the degraded path.)
        """
        prev = getattr(self, "_skymap_proc", None)
        if prev is not None and prev.poll() is None:
            try:
                prev.terminate()
            except Exception:
                pass
        try:
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--skymap-url", url]
            else:
                cmd = [sys.executable, os.path.abspath(__file__),
                       "--skymap-url", url]
            self._skymap_proc = subprocess.Popen(cmd)
        except Exception:
            self._skymap_proc = None
            try:
                webbrowser.open(url)
            except Exception:
                pass

    # ─── Sky-map catalog tiers (optional Extended / Full downloads) ──────
    def _skymap_catalog_root(self):
        """User-writable folder holding downloaded sky-map catalog files."""
        base = (Path(os.getenv("LOCALAPPDATA")) / "LightbucketAstroPlanner"
                if platform.system() == "Windows"
                else Path.home() / "LightbucketAstroPlanner")
        root = base / "skymap_catalog"
        (root / "data").mkdir(parents=True, exist_ok=True)
        return root

    def _skymap_tier_installed(self, tier):
        """True if a tier's files are present (bundled tiers are always so)."""
        spec = SKYMAP_TIERS.get(tier)
        if not spec:
            return False
        if spec["bundled"]:
            return True
        data_dir = self._skymap_catalog_root() / "data"
        return all((data_dir / f).exists() for f in spec["files"])

    def _skymap_active_tier(self):
        """Active catalog tier, falling back to lean if it isn't installed."""
        tier = "lean"
        try:
            manifest = self._skymap_catalog_root() / "manifest.json"
            if manifest.exists():
                tier = json.loads(manifest.read_text()).get("active", "lean")
        except Exception:
            tier = "lean"
        if tier not in SKYMAP_TIERS or not self._skymap_tier_installed(tier):
            tier = "lean"
        return tier

    def _skymap_set_active_tier(self, tier):
        """Persist the active catalog tier to the catalog manifest."""
        try:
            manifest = self._skymap_catalog_root() / "manifest.json"
            manifest.write_text(json.dumps({"active": tier}))
        except Exception:
            pass

    def _skymap_select_tier(self, tier):
        """Radio handler — activate a tier only if it's installed."""
        if not self._skymap_tier_installed(tier):
            self._skymap_tier_var.set(self._skymap_active_tier())
            return
        self._skymap_set_active_tier(tier)
        self._update_skymap_catalog_ui()

    def _skymap_download_tier(self, tier):
        """Begin a background download of an Extended/Full catalog tier."""
        spec = SKYMAP_TIERS.get(tier)
        if not spec or spec["bundled"] or self._skymap_tier_installed(tier):
            return
        row = self._skymap_rows.get(tier)
        if row:
            row["btn"].grid_remove()
            row["status"].config(text="Starting…", foreground="#556677")
            row["prog"]["value"] = 0
            row["prog"].grid()
        self._skymap_last_pct = {}
        threading.Thread(target=self._skymap_download_worker,
                         args=(tier,), daemon=True).start()

    def _skymap_download_worker(self, tier):
        """Download a tier's files with progress (runs off the UI thread)."""
        spec = SKYMAP_TIERS[tier]
        data_dir = self._skymap_catalog_root() / "data"
        ua = {"User-Agent": f"LightbucketAstroPlanner/{__version__}"}
        try:
            total = 0
            for f in spec["files"]:
                req = urllib.request.Request(SKYMAP_CATALOG_BASE + f,
                                             method="HEAD", headers=ua)
                with _urlopen(req, 30, insecure_fallback=True) as resp:
                    total += int(resp.headers.get("Content-Length", 0) or 0)
            total = total or 1
            done = 0
            for f in spec["files"]:
                tmp = data_dir / (f + ".part")
                req = urllib.request.Request(SKYMAP_CATALOG_BASE + f, headers=ua)
                with _urlopen(req, 120, insecure_fallback=True) as resp, open(tmp, "wb") as out:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        self._skymap_progress(tier, done, total)
                tmp.replace(data_dir / f)
            self.root.after(0, lambda: self._skymap_download_done(tier, None))
        except Exception as exc:
            self.root.after(0, lambda e=exc: self._skymap_download_done(tier, e))

    def _skymap_progress(self, tier, done, total):
        """Throttled, thread-safe progress update for a downloading tier."""
        pct = int(done * 100 / total)
        d = getattr(self, "_skymap_last_pct", None)
        if d is None:
            d = {}
            self._skymap_last_pct = d
        if d.get(tier) == pct:
            return
        d[tier] = pct
        mb, tmb = done / 1048576.0, total / 1048576.0

        def _apply():
            row = self._skymap_rows.get(tier)
            if row:
                row["prog"]["value"] = pct
                row["status"].config(text=f"{mb:.1f} / {tmb:.1f} MB",
                                     foreground="#556677")
        self.root.after(0, _apply)

    def _skymap_download_done(self, tier, error):
        """Finalize a tier download on the UI thread (success or failure)."""
        row = self._skymap_rows.get(tier)
        if row:
            row["prog"].grid_remove()
        if error is not None:
            if row:
                row["status"].config(text="✗ download failed",
                                     foreground="#e05555")
                row["btn"].grid()
            messagebox.showerror(
                "Catalog Download Failed",
                f"Could not download the {SKYMAP_TIERS[tier]['label']} "
                f"catalog:\n{error}")
            return
        # Auto-activate the freshly downloaded tier.
        self._skymap_set_active_tier(tier)
        self._skymap_tier_var.set(tier)
        self._update_skymap_catalog_ui()

    def _update_skymap_catalog_ui(self):
        """Refresh tier rows: status text, radio enablement, download buttons."""
        rows = getattr(self, "_skymap_rows", None)
        if not rows:
            return
        active = self._skymap_active_tier()
        for tier, row in rows.items():
            spec = SKYMAP_TIERS[tier]
            installed = self._skymap_tier_installed(tier)
            row["rb"].config(state="normal" if installed else "disabled")
            row["btn"].grid_remove()
            row["prog"].grid_remove()
            if spec["bundled"]:
                row["status"].config(
                    text="bundled · active" if tier == active else "bundled",
                    foreground="#4caf50")
            elif installed:
                row["status"].config(
                    text="✓ installed · active" if tier == active else "✓ installed",
                    foreground="#4caf50")
            else:
                row["status"].config(text="", foreground="#556677")
                row["btn"].config(state="normal")
                row["btn"].grid()
        self._skymap_tier_var.set(active)

    # ═══════════════════════════════════════════════════════════════════
    # COORDINATE PARSING HELPERS
    # ═══════════════════════════════════════════════════════════════════

    @staticmethod
    def _normalize_catalog_key(raw):
        """Normalize a user-entered target string into a catalog lookup key.

        Examples: '7293' → 'NGC7293', 'M042' → 'M42', 'NGC 224' → 'NGC224'.
        Input should already be ``.strip().upper().replace(" ", "")``.
        """
        if raw.isdigit():
            raw = f"NGC{raw}"
        if raw.startswith('M') and raw[1:].isdigit():
            raw = f"M{int(raw[1:])}"
        return raw

    def _parse_ra(self, s):
        """Parse RA from decimal hours OR 'HH:MM:SS.SS' → degrees."""
        if not s:
            return 0.0
        s = str(s).strip()
        try:
            return float(s) * 15.0          # already decimal hours
        except ValueError:
            pass
        parts = s.split(':')
        try:
            h = abs(float(parts[0]))
            m = float(parts[1]) if len(parts) > 1 else 0.0
            sec = float(parts[2]) if len(parts) > 2 else 0.0
            return (h + m / 60.0 + sec / 3600.0) * 15.0
        except Exception:
            return 0.0

    def _parse_dec(self, s):
        """Parse Dec from decimal degrees OR '+DD:MM:SS.SS' → degrees."""
        if not s:
            return 0.0
        s = str(s).strip()
        try:
            return float(s)                  # already decimal degrees
        except ValueError:
            pass
        negative = s.startswith('-')
        parts = s.lstrip('+-').split(':')
        try:
            d = float(parts[0])
            m = float(parts[1]) if len(parts) > 1 else 0.0
            sec = float(parts[2]) if len(parts) > 2 else 0.0
            val = d + m / 60.0 + sec / 3600.0
            return -val if negative else val
        except Exception:
            return 0.0

    def _fmt_ra_hms(self, ra_deg):
        """Convert RA degrees → 'HH:MM:SS' string."""
        ra_h = (ra_deg % 360.0) / 15.0
        h    = int(ra_h)
        m    = int((ra_h - h) * 60)
        s    = (ra_h - h - m / 60.0) * 3600.0
        return f"{h:02d}:{m:02d}:{s:05.2f}"

    def _fmt_dec_dms(self, dec_deg):
        """Convert Dec degrees → '±DD:MM:SS' string."""
        sign    = "-" if dec_deg < 0 else "+"
        dec_abs = abs(dec_deg)
        d = int(dec_abs)
        m = int((dec_abs - d) * 60)
        s = (dec_abs - d - m / 60.0) * 3600.0
        return f"{sign}{d:02d}:{m:02d}:{s:04.1f}"

    # ═══════════════════════════════════════════════════════════════════
    # CATALOG LOADER
    # ═══════════════════════════════════════════════════════════════════

    def _identify_catalogs(self, name, common):
        """Return the set of catalog tags a target belongs to.

        Used during catalog load to pre-tag each entry so the suggestion popup
        and filter logic don't have to re-derive this on every render. Tags
        used elsewhere in the UI: 'NGC', 'IC', 'Messier', 'Caldwell',
        'Sharpless', 'Other'.

        Detection rules:
          NGC/IC/Sharpless — primary name starts with the catalog prefix.
          Messier/Caldwell — primary name OR any common-name alias matches
                             the M<n> / C<n> shape. (Most M/C designations
                             live in the Common names field as aliases on
                             the corresponding NGC/IC row.)
        """
        cats = set()
        n = (name or "").upper().strip()
        if n.startswith("NGC"):
            cats.add("NGC")
        if n.startswith("IC"):
            cats.add("IC")
        if n.startswith("SH2-"):
            cats.add("Sharpless")
        # Addendum-form primary names like 'M040' or 'C009'
        if re.match(r"^M\d+$", n):
            cats.add("Messier")
        if re.match(r"^C\d{1,3}$", n):
            cats.add("Caldwell")
        # Common-names aliases (e.g. "Andromeda Galaxy; M31; C..." )
        for token in re.split(r"[;,]", (common or "").upper()):
            token = token.strip()
            if re.match(r"^M\s*\d+$", token):
                cats.add("Messier")
            elif re.match(r"^C\s*\d{1,3}$", token):
                cats.add("Caldwell")
        if not cats:
            cats.add("Other")
        return cats

    def load_target_catalog(self):
        """Read the NGC/IC CSV plus addendum and bundled Sharpless into the catalog dicts.

        Populates three parallel structures from up to three CSV files:
          targets          — keyed by compact catalog ID (e.g. 'NGC224')
          common_names_map — keyed by uppercase common name (e.g. 'ANDROMEDAGALAXY')
          searchable_names — sorted list used by the suggestion popup

        Sources, all using the same 32-column OpenNGC schema:
          1. self.catalog_path           — NGC + IC (~14,000 entries, downloaded)
          2. self.addendum_path          — non-NGC/IC notable objects (~64 entries,
                                            downloaded; supplies C9/C14/C41/C99,
                                            M40, M45, etc.)
          3. SHARPLESS_CATALOG_FILE      — 313 H II regions (bundled with the app)

        Each source is optional: missing files are silently skipped so a
        partial / offline install still works.  Silently swallows I/O and
        parse errors so startup can still complete; _update_catalog_status()
        will then display a warning in the Settings panel.
        """
        self.targets, self.common_names_map, self.searchable_names = {}, {}, []
        self._dup_aliases = []   # (duplicate name, canonical name) — resolved below

        # Build list of sources to ingest in priority order. Later sources
        # cannot overwrite an earlier source's primary key (we check with
        # `setdefault`-style logic), which keeps NGC.csv canonical.
        sources = [self.catalog_path, self.addendum_path]
        bundled_sharpless = _resource_path(SHARPLESS_CATALOG_FILE)
        if bundled_sharpless.exists():
            sources.append(bundled_sharpless)

        for src in sources:
            try:
                if not src.exists():
                    continue
                self._ingest_catalog_csv(src)
            except (OSError, csv.Error, UnicodeDecodeError, ValueError, KeyError):
                # Missing, unreadable, or malformed CSV — keep going; remaining
                # sources may still load successfully.
                pass

        # OpenNGC "Dup" rows: point each duplicate designation at the real
        # object it duplicates, so searching either name finds the same entry.
        for dup_name, canon in self._dup_aliases:
            m = re.match(r'([A-Z]+)\s*(\d+)', canon)
            info = (self.targets.get(canon.replace(" ", ""))
                    or (self.targets.get(f"{m.group(1)}{int(m.group(2))}") if m else None))
            if info is None:
                continue
            for key in {dup_name.replace(" ", ""),
                        *([f"{mm.group(1)}{int(mm.group(2))}"]
                          if (mm := re.match(r'([A-Z]+)\s*(\d+)', dup_name)) else [])}:
                self.targets.setdefault(key, info)
            self.searchable_names.append(dup_name)
        self._dup_aliases = []

        self.searchable_names = sorted(set(self.searchable_names))
        # Update settings panel status if it exists
        self._update_catalog_status()

    def _ingest_catalog_csv(self, path):
        """Parse one OpenNGC-schema CSV and merge its rows into the catalog dicts.

        Used by load_target_catalog() to handle the main NGC.csv, the
        addendum.csv, and the bundled Sharpless catalog through a single
        shared code path.  All three files use the same 32-column schema.
        """
        with open(path, 'r', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f, delimiter=';')
            if reader.fieldnames:
                reader.fieldnames = [n.strip().lower() for n in reader.fieldnames]
            # Where this file's object sizes come from — shown under the
            # Explore legend card's framing line so a surprising fill number
            # can be traced to its catalog. The built-in offline Messier
            # list is written in the same file slot as the downloaded
            # NGC.csv but lacks OpenNGC's "Const" column, which tells the
            # two apart without any extra bookkeeping.
            if Path(path).name == SHARPLESS_CATALOG_FILE:
                size_src = "Sharpless"
            elif "const" not in (reader.fieldnames or []):
                size_src = "built-in"
            else:
                size_src = "OpenNGC"
            def _try_float(val):
                """Coerce val to float, returning None for empty/invalid input."""
                try:
                    return float(val) if val and str(val).strip() else None
                except (ValueError, TypeError):
                    return None

            for row in reader:
                name = row.get('name', '').strip().upper()
                if not name:
                    continue
                obj_type_raw = row.get('type', '').strip()
                if obj_type_raw == "NonEx":
                    continue          # cataloged object that doesn't exist
                if obj_type_raw == "Dup":
                    # A second designation for an object listed elsewhere —
                    # becomes an alias of it (see load_target_catalog).
                    for col, prefix in (("ngc", "NGC"), ("ic", "IC")):
                        ref = (row.get(col) or "").strip()
                        if ref:
                            self._dup_aliases.append((name, f"{prefix}{ref}"))
                            break
                    continue
                if not (row.get('ra') or '').strip() or not (row.get('dec') or '').strip():
                    continue          # no coordinates — can't be planned
                ra_deg  = self._parse_ra(row.get('ra', '') or '')
                dec_deg = self._parse_dec(row.get('dec', '') or '')
                obj_category = NGC_TYPE_CATEGORIES.get(obj_type_raw, "Other")
                common = row.get('common names', '') or ''
                # Messier number from OpenNGC's own "M" column, if the
                # common-names text doesn't already carry it.
                m_col = (row.get('m') or '').strip()
                if m_col.isdigit():
                    m_name = f"M{int(m_col)}"
                    if m_name not in [c.strip().upper().replace(" ", "")
                                      for c in re.split(';|,', common)]:
                        common = f"{common}{'; ' if common.strip() else ''}{m_name}"
                info = {
                    "id": name,
                    "common": common,
                    "size_maj": float(row.get('majax') or 0),
                    "size_min": float(row.get('minax') or 0),
                    "ra_deg": ra_deg,
                    "dec_deg": dec_deg,
                    "obj_type": obj_category,
                    "v_mag": _try_float(row.get('v-mag') or row.get('vmag') or ''),
                    "surf_br": _try_float(row.get('surfbr') or row.get('surf_br') or ''),
                    "pos_ang": _try_float(row.get('posang') or ''),
                    "size_src": size_src,
                }
                if info["pos_ang"] is None:
                    info["pos_ang"] = MESSIER_POSANG.get(_messier_number(common))
                # Tag with catalog memberships for the search filter + badges.
                info["catalogs"] = self._identify_catalogs(name, info["common"])
                # Don't let later sources overwrite earlier primary keys
                # (NGC.csv wins over addendum wins over Sharpless).
                primary_key = name.replace(" ", "")
                if primary_key not in self.targets:
                    self.targets[primary_key] = info
                self.searchable_names.append(name)
                match = re.match(r'([A-Z]+)\s*(\d+)', name)
                if match:
                    alias_key = f"{match.group(1)}{int(match.group(2))}"
                    if alias_key not in self.targets:
                        self.targets[alias_key] = info
                # (searchable_names is de-duplicated once, at the end of
                # load_target_catalog — no per-name list scans here.)
                if info["common"]:
                    for n in re.split(';|,', info["common"]):
                        c = n.strip().upper()
                        compact = c.replace(" ", "")
                        if c:
                            self.searchable_names.append(c)
                            self.common_names_map[compact] = info
                            if compact.startswith('M') and compact[1:].isdigit():
                                norm = f"M{int(compact[1:])}"
                                self.common_names_map[norm] = info
                                self.searchable_names.append(norm)
                            # Same normalization for Caldwell ("C09" → "C9")
                            elif compact.startswith('C') and compact[1:].isdigit():
                                norm = f"C{int(compact[1:])}"
                                self.common_names_map[norm] = info
                                self.searchable_names.append(norm)

    # ═══════════════════════════════════════════════════════════════════
    # TAB CHANGE & MISC UI HELPERS
    # ═══════════════════════════════════════════════════════════════════

    def _on_tab_changed(self, event=None):
        """Redraw the schedule-timeline Gantt and refresh the browsing grid
        whenever Tonight's Plan tab becomes visible. Syncs the sidebar
        highlight to match the active tab."""
        try:
            current = self.tab_control.select()

            # Close the equipment drawer if we're navigating away from the
            # Plan tab — it's placed over the Plan tab and only makes sense
            # while that tab is showing.
            if current != str(self.tab_plan) and getattr(self, "_equip_drawer", None) is not None:
                self._close_equip_drawer()

            # Same for the unified filters popover — its .place() coordinates
            # are only meaningful while the Plan tab is the visible one.
            if current != str(self.tab_plan) and getattr(self, "_unified_filters_popup", None) is not None:
                self._close_unified_filters_popup()

            # Sync sidebar only if a programmatic tab switch happened
            # (not when _sidebar_select already handled it)
            if hasattr(self, "_sidebar_tabs") and not getattr(self, "_sidebar_switching", False):
                for i, (_, tab, _) in enumerate(self._sidebar_tabs):
                    if current == str(tab):
                        if self._sidebar_active_idx != i:
                            old = self._sidebar_active_idx
                            self._sidebar_active_idx = i
                            self._sidebar_draw_btn(old)
                            self._sidebar_draw_btn(i)
                        break
                else:
                    if current == str(self._sidebar_settings_tab[1]):
                        settings_idx = len(self._sidebar_tabs)
                        if self._sidebar_active_idx != settings_idx:
                            old = self._sidebar_active_idx
                            self._sidebar_active_idx = settings_idx
                            self._sidebar_draw_btn(old)
                            self._sidebar_draw_btn(settings_idx)

            if current == str(self.tab_plan):
                self.root.after(10, self._draw_queue_gantt)
                self.root.after(20, self._refresh_plan_tree)
                self.root.after(30, self._refresh_visible_grid)
            elif current == str(self.tab_explore):
                # Redraw the comparison canvas (cheap — image is cached)
                # and kick the Cocoa Tk paint pipeline like other tabs.
                self.root.after(10, self._explore_redraw)
                self.root.after(50, self._kick_explore_paint)
            elif current == str(self.tab_equip):
                # Force layout refresh for grid-based equipment panel
                self.root.after(10, self.refresh_inventory_tables)
                # Cocoa Tk paint-stall workaround — Entry/Treeview
                # widgets render black until a Motion event hits them.
                self.root.after(50, self._kick_equip_paint)
            elif current == str(self.tab_settings):
                # Force Cocoa Tk to render the settings panel — same
                # blank-tab issue as other tabs on macOS.
                self.root.after(10, self._refresh_settings_display)
        except Exception:
            pass

    def _kick_paint(self, widgets):
        """Simulate the mouse-enter that un-sticks widgets on macOS Cocoa Tk.

        Cocoa Tk sometimes leaves Canvas/Text/Entry/Treeview widgets black
        after a tab switch until the pointer physically enters and (for
        some widget types) the user clicks.  We do three things to cover
        the observed cases:

          1. ``<Motion>`` event at the widget's center — un-sticks Canvas
             and Text widgets on tab switch.
          2. A focus-flick (``focus_set`` then focus back to root) —
             Entry and Treeview widgets respond to focus changes.
          3. ``update_idletasks`` to flush the resulting paint requests.

        Known limitation: on the deleted-JSON auto-route-to-Equip path,
        Cocoa ignores these synthetic events entirely and only a real
        mouse click repaints.  The welcome-dialog hint documents the
        workaround for that rare case.

        The focus flick is brief enough (sub-millisecond) that the user
        doesn't see any focused state — we save and restore whatever had
        focus to begin with so text selection isn't lost.
        """
        try:
            # Remember the currently-focused widget so we can restore it
            saved_focus = self.root.focus_get()
            for w in widgets:
                try:
                    ww = w.winfo_width()
                    wh = w.winfo_height()
                    if ww > 0 and wh > 0:
                        w.event_generate("<Motion>", warp=False,
                                         x=ww // 2, y=wh // 2)
                        # Focus flick — Entry and Treeview respond to this
                        w.focus_set()
                except Exception:
                    pass
            # Restore focus so we don't leave a random widget highlighted
            try:
                if saved_focus is not None:
                    saved_focus.focus_set()
                else:
                    self.root.focus_set()
            except Exception:
                self.root.focus_set()
            self.root.update_idletasks()
        except Exception:
            pass

    def _kick_equip_paint(self):
        """Kick the finicky widgets on the Equipment tab into painting.

        Covers both the camera/scope entry fields (Entry widgets that go
        black on fresh tab show) and the inventory Treeviews.
        """
        widgets = []
        widgets.extend(self.cam_entries.values())
        widgets.extend(self.scope_entries.values())
        widgets.extend([self.cam_tree, self.scope_tree])
        self._kick_paint(widgets)

    def _show_toast(self, message, duration_ms=2000):
        """Show a brief non-blocking status message near the top of the window."""
        toast = tk.Toplevel(self.root)
        toast.wm_overrideredirect(True)
        toast.attributes("-topmost", True)

        # Position: centered horizontally, just below the header
        self.root.update_idletasks()
        rx = self.root.winfo_rootx()
        ry = self.root.winfo_rooty()
        rw = self.root.winfo_width()
        tk.Label(toast, text=f"  ✔  {message}  ",
                 font=("Helvetica", 11, "bold"),
                 bg="#1a3a1a", fg="#66dd66",
                 relief="flat", padx=10, pady=6).pack()
        toast.update_idletasks()
        tw = toast.winfo_width()
        tx = rx + (rw - tw) // 2
        ty = ry + 120
        toast.wm_geometry(f"+{tx}+{ty}")
        toast.after(duration_ms, toast.destroy)


    # ═══════════════════════════════════════════════════════════════════
    # PLAN COMMIT — add a target straight to Tonight's Plan (no queue)
    # ═══════════════════════════════════════════════════════════════════

    def _split_entry_into_plan(self, e):
        """Split one committed target into per-filter Tonight's Plan rows.

        ``e`` is a plain dict (target_id/common/ra_deg/dec_deg/scope/
        camera/bortle/filter_mode/exp_s/win_start/win_end/start_time/
        alloc_hrs/report_text/rotation_angle/framed_ra_deg/framed_dec_deg).
        A color camera or Mono Lum setup becomes one plan entry; a Filter
        Set splits into one entry per filter IN the set (its whole wheel —
        Ha/OIII/SII/L/R/G/B or whatever it holds), each getting its own
        slice of the total allocated hours. Per Jerry: a rig's filter
        selection is a whole Filter Set now, not one filter at a time, so
        "Add to Tonight" adds every filter the set contains in one click
        (matching how LRGB already batched before Filter Sets existed).
        This is the one place the filter-split math lives now — every
        "commit to tonight's plan" path (a browsing-grid card's Add to
        Tonight, the Frame dialog's Confirm Framing, the sky map's Send
        framing) funnels through
        :meth:`_add_target_to_plan_direct` into here.

        ``e["exp_s"]`` was computed by the caller for one blended rf — the
        WHOLE set's :meth:`_rf_for_filter_mode` value, e.g. narrowband-
        biased for any mixed LRGB+SHO wheel — so reusing it as-is for
        every row gave every LRGB channel a narrowband-length exposure
        (Jerry: "all the recommended exposure times are SHO times"). Since
        the sky-background formula scales exposure time linearly with rf,
        each filter's own correct exposure is that reference value
        re-scaled by (that filter's own rf ÷ the reference rf) — so a
        single-type set (or Mono Lum/color) is unaffected (its members'
        rf already equals the reference), and only a genuinely mixed set
        gets each filter its own, correctly-sized exposure.
        """
        cam      = self.data["cameras"].get(e["camera"], {})
        is_color = cam.get("is_color", True)
        fm       = e.get("filter_mode", "Mono Lum")
        fs       = None if (is_color or fm == "Mono Lum") else self.data.get("filter_sets", {}).get(fm)
        members  = (fs["members"] if (fs and fs.get("members"))
                    else [{"name": "", "type": None}])

        n_filters = len(members)
        alloc_hrs = e.get("alloc_hrs") or self._get_default_alloc_hrs()
        hrs_per_filt = alloc_hrs / max(n_filters, 1)
        ref_rf = 1.0 if is_color else self._rf_for_filter_mode(fm)

        for member in members:
            filt_name = member.get("name", "")
            if fs is None or not filt_name:
                exp_s_this = e["exp_s"]
            else:
                if member.get("type") == "narrowband" and fs.get("bandwidth_nm"):
                    member_rf = 348.0 / max(float(fs["bandwidth_nm"]), 0.1)
                else:
                    member_rf = 3.0   # lrgb member (or a defensively-typeless one)
                exp_s_this = e["exp_s"] * (member_rf / max(ref_rf, 0.001))

            n_subs      = int(hrs_per_filt * 3600.0 / max(exp_s_this, 0.1))
            int_filt_h  = round((n_subs * exp_s_this) / 3600.0, 2)
            filt_label  = filt_name if n_filters > 1 else (fm if not is_color else "")
            self._plan_entries.append({
                "target_id":     e["target_id"],
                "common":        e["common"],
                "ra_deg":        e.get("ra_deg", 0.0),
                "dec_deg":       e.get("dec_deg", 0.0),
                "scope":         e["scope"],
                "camera":        e["camera"],
                # Reducer factor (float) — lets the sky map draw this row's
                # planned framing at its true size. Older rows lack it.
                "reduction":     e.get("reduction"),
                "filter":        filt_label,
                "filter_mode":   fm,
                "bortle":        e["bortle"],
                "exp_s":         round(exp_s_this, 1),
                "win_start":     e.get("win_start") or "",
                "win_end":       e.get("win_end") or "",
                "start_time":    e.get("start_time") or e.get("win_start") or "",
                "allocated_hrs": round(hrs_per_filt, 2),
                "n_subs":        n_subs,
                "total_int_hrs": int_filt_h,
                "added":         datetime.now().strftime("%Y-%m-%d %H:%M"),
                "report_text":   e.get("report_text", ""),
                "rotation_angle": e.get("rotation_angle", 0.0),
                "framed_ra_deg":  e.get("framed_ra_deg"),
                "framed_dec_deg": e.get("framed_dec_deg"),
            })
        return n_filters

    def _add_target_to_plan_direct(self, t, scope_name, cam_name, bortle_key,
                                    filter_mode, reduction, rotation_angle=0.0,
                                    framed_ra_deg=None, framed_dec_deg=None,
                                    report_text="", allow_update_framing=False,
                                    confirm_short_window=True, alloc_override=None,
                                    start_override=None, on_done=None):
        """Compute a target's exposure/window in the background and commit
        it straight to Tonight's Plan — no intermediate queue, no tab jump.

        Runs the sub-exposure recommendation and tonight's best imaging
        window on a background thread, then lands the result in
        ``_plan_entries`` via :meth:`_split_entry_into_plan`.

        ``allow_update_framing`` distinguishes "I just dialed in a framing
        and want to commit it" (the Frame dialog's Confirm and the sky
        map's Send framing, which pass real pan/rotation from interactive
        framing) from a plain, neutral "add to
        tonight" click (the browsing card's ✚, which always passes
        rotation_angle=0/framed_*=None). See the duplicate-handling below.

        ``confirm_short_window=False`` skips the "short / no imaging window —
        add anyway?" prompt, for callers that already asked (the sky map's
        frame composer asks inside the map window, where the user is).
        """
        # Keyed on (target, scope, camera, filter_mode) — the same target on
        # the same rig legitimately gets added more than once: a single
        # mono camera's filter wheel commonly holds both an LRGB set and an
        # SHO (narrowband) set, and each is its own "Add to Tonight" with
        # its own filter_mode. What must never duplicate is re-adding the
        # exact same filter set on the exact same rig (e.g. two accidental
        # clicks, or forgetting LRGB was already added). Scope/camera alone
        # would also wrongly block that legitimate LRGB-then-SHO sequence
        # on one rig, so filter_mode has to be part of the key too.
        same_set = [pe for pe in self._plan_entries
                    if pe["target_id"] == t["id"] and pe.get("scope") == scope_name
                    and pe.get("camera") == cam_name
                    and pe.get("filter_mode") == filter_mode]
        existing = [pe for pe in same_set if self._same_reducer(pe.get("reduction"), reduction)]
        # Planned on this scope + camera + filter set at ANOTHER reducer: a
        # scope and camera shoot through one reducer at a time, so the add
        # moves that entry to the new reducer (see _finish) rather than
        # refusing it or planning the target twice.
        moving = [] if existing else same_set
        if existing:
            if allow_update_framing:
                # The target's already in tonight's plan (e.g. quick-added
                # via the card's ✚ with no framing yet) and you've now gone
                # and framed it properly — update the pointing/rotation on
                # its existing plan row(s) instead of erroring, since that's
                # clearly the intent, not an accidental double-add. A
                # multi-filter target (LRGB/narrowband) has one row per
                # filter, all sharing the same pointing, so every matching
                # row gets the update.
                for pe in existing:
                    pe["rotation_angle"] = rotation_angle
                    pe["framed_ra_deg"] = framed_ra_deg
                    pe["framed_dec_deg"] = framed_dec_deg
                    if report_text:
                        pe["report_text"] = report_text
                self._mark_grid_touched(t["id"])
                self._refresh_plan_tree()
                self._refresh_visible_grid()
                self._show_toast(f"{t['id']}'s framing updated")
            else:
                messagebox.showinfo(
                    "Already Planned",
                    f"{t['id']} on scope '{scope_name}' with camera '{cam_name}' "
                    f"already has a '{filter_mode}' entry in tonight's plan.\n\n"
                    "To add a different filter set (e.g. LRGB then SHO) for the "
                    "same rig, change the Filter Mode and add again. To add the "
                    "same filter set on a second rig, switch scope/camera first.")
            return

        lat, lon = self._get_saved_location()
        b_data = BORTLE_FACTORS.get(bortle_key, BORTLE_FACTORS.get("4 (Rural/Suburban)", {}))

        def _compute():
            s = self.data["scopes"].get(scope_name, {})
            c = self.data["cameras"].get(cam_name, {})
            exp_s_c = None
            if s and c:
                native_fl = float(s.get("native_fl", 1))
                ap        = float(s.get("aperture", 1))
                eff_fl    = native_fl * reduction
                eff_f     = eff_fl / max(ap, 1)
                is_color  = c.get("is_color", True)
                rf        = 1.0 if is_color else self._rf_for_filter_mode(filter_mode)
                exp_s_c, _, _ = _recommended_sub_exposure(c, eff_f, rf, b_data)

            win_start = win_end = None
            win_hrs = 0.0
            if lat is not None and lon is not None:
                try:
                    _min_alt = self._min_alt()
                    win_start, win_end, win_hrs, _, _, _ = _calc_best_imaging_window(
                        t["ra_deg"], t["dec_deg"], lat, lon, min_alt=_min_alt)
                    win_hrs = win_hrs or 0.0
                except Exception:
                    pass

            def _finish():
                if exp_s_c is None:
                    messagebox.showwarning("Incomplete",
                        f"{t['id']} could not be computed (missing scope/camera data).")
                    return
                if win_hrs < 0.5 and confirm_short_window:
                    if win_hrs == 0.0:
                        detail = f"{t['id']} has no imaging window tonight."
                        title  = "No Imaging Window"
                    else:
                        win_min = int(round(win_hrs * 60))
                        detail  = (f"{t['id']} has an imaging window of only "
                                   f"{win_min} min tonight — less than 30 minutes.")
                        title   = "Short Imaging Window"
                    if not messagebox.askyesno(title,
                            f"{detail}\n\nAdd it to Tonight's Plan anyway?", icon="warning"):
                        return

                try:
                    default_alloc = float(self.data.get("settings", {}).get("default_alloc_hrs", "0") or 0)
                except (ValueError, TypeError):
                    default_alloc = 0.0
                alloc_hrs = (default_alloc if default_alloc > 0
                             else (win_hrs if win_hrs > 0 else self._get_default_alloc_hrs()))
                old = [pe for pe in moving if any(pe is e for e in self._plan_entries)]
                keep = {}
                if old:
                    # Moving to the new reducer: keep its hours, schedule
                    # slot and framing (a plain ＋ brings no framing of its own)
                    alloc_hrs = sum(pe.get("allocated_hrs") or 0.0 for pe in old) or alloc_hrs
                    keep["start_time"] = old[0].get("start_time") or ""
                    if alloc_override is not None:      # dropped on a lane: its own slot
                        alloc_hrs = round(alloc_override, 2)
                        keep["start_time"] = start_override or keep["start_time"]
                    if not allow_update_framing:
                        keep.update(rotation_angle=old[0].get("rotation_angle", 0.0),
                                    framed_ra_deg=old[0].get("framed_ra_deg"),
                                    framed_dec_deg=old[0].get("framed_dec_deg"))

                entry = {
                    "target_id":      t["id"],
                    "common":         t.get("common", "").split(";")[0].strip(),
                    "ra_deg":         t["ra_deg"],
                    "dec_deg":        t["dec_deg"],
                    "scope":          scope_name,
                    "camera":         cam_name,
                    "reduction":      reduction,
                    "bortle":         bortle_key,
                    "filter_mode":    filter_mode,
                    "exp_s":          exp_s_c,
                    "win_start":      win_start or "",
                    "win_end":        win_end or "",
                    "start_time":     win_start or "",
                    "alloc_hrs":      alloc_hrs,
                    "report_text":    report_text,
                    "rotation_angle": rotation_angle,
                    "framed_ra_deg":  framed_ra_deg,
                    "framed_dec_deg": framed_dec_deg,
                }
                if not old and alloc_override is not None:
                    # Dropped on a lane / picked from a gap: its own hours and
                    # start, in start order, one Undo step.
                    before = [dict(e) for e in self._plan_entries]
                    entry["alloc_hrs"] = round(alloc_override, 2)
                    if start_override:
                        entry["start_time"] = start_override
                    n0 = len(self._plan_entries)
                    self._plan_card_selected = n0
                    self._split_entry_into_plan(entry)
                    new_rows = self._plan_entries[n0:]
                    # Per-filter hours round DOWN, so a block sized to a gap
                    # never spills into the next one (2.75 h over 4 filters
                    # is 0.68 h each, not 0.69 h = 2.76 h).
                    per = math.floor(alloc_override / max(len(new_rows), 1) * 100 + 1e-6) / 100
                    for r in new_rows:
                        r["allocated_hrs"] = per
                        if start_override:
                            r["start_time"] = start_override
                    self._insp_rig_changed = False
                    self._gantt_preview = None
                    self._sort_plan_by_start()
                    self._gantt_push_undo(before)
                    self._refresh_plan_tree()
                    self._show_toast(f"{t['id']} added to {scope_name} at "
                                     f"{start_override or entry['start_time']} · Undo removes it")
                    if on_done:
                        on_done()
                elif not old:
                    self._plan_card_selected = len(self._plan_entries)   # its first row
                    self._split_entry_into_plan(entry)
                    self._refresh_plan_tree()
                    self._show_toast(f"{t['id']} added to Tonight's Plan")
                else:
                    entry.update(keep)
                    before = [dict(e) for e in self._plan_entries]
                    at = min(i for i, e in enumerate(self._plan_entries)
                             if any(e is pe for pe in old))
                    old_red = self._red_str(old[0].get("reduction"))
                    self._plan_entries = [e for e in self._plan_entries
                                          if not any(e is pe for pe in old)]
                    n0 = len(self._plan_entries)
                    self._split_entry_into_plan(entry)
                    new_rows = self._plan_entries[n0:]
                    del self._plan_entries[n0:]
                    if entry.get("start_time"):
                        for r in new_rows:          # same slot on the timeline
                            r["start_time"] = entry["start_time"]
                    if alloc_override is not None:   # never spill past the drop's gap
                        per = math.floor(alloc_override / max(len(new_rows), 1) * 100 + 1e-6) / 100
                        for r in new_rows:
                            r["allocated_hrs"] = per
                    self._plan_entries[at:at] = new_rows
                    if alloc_override is not None:
                        self._sort_plan_by_start()
                        at = next(i for i, e in enumerate(self._plan_entries) if e is new_rows[0])
                    self._plan_card_selected = at
                    self._gantt_preview = None
                    self._gantt_push_undo(before)
                    self._refresh_plan_tree()
                    self._show_toast(f"{t['id']} moved to {self._red_str(reduction)} "
                                     f"(was {old_red}) · Undo puts it back")
                # Re-render the browsing grid's cards now that the entry has
                # actually landed in _plan_entries, so the target's card
                # flips from "＋" to "✓" reliably. This has to happen HERE,
                # inside the async landing point, rather than right after
                # the call that kicked this off -- this whole add runs on a
                # background thread and lands via this root.after(0, ...),
                # so a rescan fired immediately after that call (the old
                # behavior) was a race that could easily finish first and
                # repopulate the grid from the still-stale _plan_entries,
                # leaving the card showing "＋" even though the target was
                # already in tonight's plan.
                self._refresh_visible_grid()

            self.root.after(0, _finish)

        threading.Thread(target=_compute, daemon=True).start()

    def _parse_h(self, s):
        """Parse 'HH:MM' string to fractional hours float, or None on failure."""
        if not s:
            return None
        try:
            parts = s.split(":")
            return float(parts[0]) + float(parts[1]) / 60.0
        except Exception:
            return None

    # ═══════════════════════════════════════════════════════════════════
    # GANTT TIMELINE — schedule visualization with draggable bars
    # ═══════════════════════════════════════════════════════════════════

    def _gantt_show_note(self, msg):
        """Show a temporary notification below the Gantt chart."""
        if hasattr(self, "_gantt_note_lbl"):
            self._gantt_note_lbl.config(text=msg)
        if hasattr(self, "_gantt_note_after_id"):
            self.root.after_cancel(self._gantt_note_after_id)
        self._gantt_note_after_id = self.root.after(10000, self._gantt_clear_note)

    def _gantt_clear_note(self):
        """Clear the Gantt notification label."""
        if hasattr(self, "_gantt_note_lbl"):
            self._gantt_note_lbl.config(text="")

    # Rig Lanes geometry
    _G_TOOL_H = 36     # toolbar row
    _G_AXIS_H = 18     # hour labels
    _G_SKY_H  = 22     # dark / moon band
    _G_CLOUD_H = 20    # cloud forecast row (+ gap)
    _G_ROW_H  = 36     # one block sub-row
    _G_LW     = 200    # lane label column (rig name · gear line · status · Save)
    _G_RM     = 12     # right margin

    def _gantt_palette(self):
        """Colors for the schedule timeline in the current theme."""
        if self.night_mode:
            return dict(bg="#0b0000", lane="#160303", lane_edge="#3a0a0a", lane_dark="#1f0505",
                        text="#cc2a2a", dim="#882222", grid="#2a0808", accent="#aa1a1a",
                        accent_ink="#0b0000", btn="#1a0404", btn_edge="#4a1010",
                        red="#ff4040", red_bg="#2a0505", red_edge="#771212", red_ink="#ff6060",
                        ok="#b04a20", ok_bg="#1d0805", ok_edge="#4a1a10", ok_ink="#cc5533",
                        warn="#b04010", warn_bg="#1d0805", warn_edge="#5a2010", warn_ink="#cc5522",
                        ink="#e0b0b0", moon="#802010", moonfree="#1a0806", now="#aa0000",
                        peak="#ff7a30", peak_bg="#1a0000")
        return dict(bg="#050810", lane="#0d1826", lane_edge="#1c2b3d", lane_dark="#112035",
                    text="#e6edf5", dim="#8ea3b8", grid="#1a2a3c", accent="#38bdf8",
                    accent_ink="#04202e", btn="#132235", btn_edge="#23384f",
                    red="#f87171", red_bg="#3b1218", red_edge="#7f1d1d", red_ink="#fecaca",
                    ok="#34d399", ok_bg="#0d2a20", ok_edge="#166534", ok_ink="#bbf7d0",
                    warn="#fbbf24", warn_bg="#2e2208", warn_edge="#7a5a12", warn_ink="#fde68a",
                    ink="#06111c", moon="#fbbf24", moonfree="#14301f", now="#ccaa00",
                    peak="#fbbf24", peak_bg="#06111c")

    @staticmethod
    def _gantt_mix(hex_col, factor, bg="#050810"):
        """Blend hex_col toward bg (Tk has no alpha)."""
        out = []
        for k in (1, 3, 5):
            c, b = int(hex_col[k:k + 2], 16), int(bg[k:k + 2], 16)
            out.append(int(c * factor + b * (1 - factor)))
        return "#%02x%02x%02x" % tuple(out)

    def _gantt_order(self):
        order = self.data.get("settings", {}).get("schedule_order", "transit")
        return order if order in dict(SCHEDULE_ORDERS) else "transit"

    def _gantt_axis(self):
        """Tonight's night axis, or a reason string when there isn't one."""
        lat, lon = self._get_saved_location()
        if lat is None:
            return "Save a location to see the schedule timeline"
        d0, d1, _ = _dark_jd_range(lat, lon)
        if d0 is None:
            return "No dark window tonight at this location"
        off = _utc_offset_hours()
        to_h = lambda jd: (((jd + 0.5) % 1.0) * 24.0 + off) % 24.0
        ds, de = to_h(d0), to_h(d1)
        if de < ds:
            de += 24.0
        return dict(lat=lat, lon=lon, d0=d0, ds=ds, de=de,
                    ax0=ds - 0.33, ax1=de + 0.33)

    def _gantt_collect(self, ax):
        """Plan rows grouped into blocks (one per target + rig), and lanes.

        A block covers every filter row of one target on one rig — filters
        shoot back to back, so they move together. Lanes are rigs (scope +
        camera) in first-seen plan order."""
        groups, by_key, lanes = [], {}, {}
        for mi, e in enumerate(self._plan_entries):
            key = (e["target_id"], e.get("scope", ""), e.get("camera", ""))
            gi = by_key.get(key)
            if gi is None:
                gi = by_key[key] = len(groups)
                ws = self._parse_h(e.get("win_start"))
                we = self._parse_h(e.get("win_end"))
                if ws is not None and we is not None:
                    ws = _norm_h(ws, ax["ax0"])
                    we = we if we > ws else we + 24.0
                    while we - ws > 24.0:
                        we -= 24.0
                else:
                    ws = we = None
                st = self._parse_h(e.get("start_time") or e.get("win_start"))
                st = _norm_h(st, ax["ax0"]) if st is not None else ws
                try:
                    tr = _norm_h(self._parse_h(_calc_transit_time(e.get("ra_deg", 0.0), ax["lon"])),
                                 ax["ax0"])
                except Exception:      # noqa: BLE001 — no tick rather than no timeline
                    tr = None
                lane = self._lane_key(e)        # scope + camera + reducer
                lanes.setdefault(lane, []).append(gi)
                groups.append({"key": gi, "target_id": e["target_id"], "lane": lane,
                               "scope": lane[0], "camera": lane[1],
                               "win_start": e.get("win_start") or "",
                               "win_end": e.get("win_end") or "",
                               "ws": ws, "we": we, "start_h": st, "transit": tr,
                               "peak_alt": 90.0 - abs(ax["lat"] - (e.get("dec_deg") or 0.0)),
                               "total_alloc_h": 0.0, "member_idxs": [], "idx": mi})
            g = groups[gi]
            g["total_alloc_h"] += e.get("allocated_hrs") or 0.0
            g["member_idxs"].append(mi)
        for g in groups:
            g["dur"] = g["total_alloc_h"] or 1.0
        return groups, lanes

    def _gantt_moon_spans(self, ax):
        """(moon-up spans in continuous hours, illumination %) — memoized
        per night so drags and resizes don't redo the Moon maths."""
        memo_key = (round(ax["lat"], 4), round(ax["lon"], 4), round(ax["d0"], 5))
        memo = self.__dict__.setdefault("_gantt_moon_memo", {})
        if memo_key not in memo:
            def alt(h):
                jd = ax["d0"] + (h - ax["ds"]) / 24.0
                m_ra, m_dec = _calc_moon_position(jd)
                return _ra_dec_to_altaz(m_ra, m_dec, ax["lat"], ax["lon"], jd)

            def edge(a, b):
                """Bisect the horizon crossing between samples a and b."""
                up_a = alt(a) > 0
                for _ in range(12):
                    m = (a + b) / 2.0
                    if (alt(m) > 0) == up_a:
                        a = m
                    else:
                        b = m
                return (a + b) / 2.0

            spans, cur, prev, h = [], None, None, ax["ax0"]
            while h <= ax["ax1"] + 1e-9:
                up = alt(h) > 0
                if up and cur is None:
                    cur = h if prev is None else edge(prev, h)
                elif not up and cur is not None:
                    spans.append((cur, edge(prev, h)))
                    cur = None
                prev = h
                h += 1.0 / 12.0
            if cur is not None:
                spans.append((cur, ax["ax1"]))
            memo.clear()
            memo[memo_key] = (spans, _calc_moon_phase()[1])
        return memo[memo_key]

    @staticmethod
    def _plan_signature(entries):
        """Everything about the plan except start times — Undo is only safe
        while this hasn't changed (no adds, removals or edits since)."""
        return json.dumps([{k: v for k, v in e.items() if k != "start_time"}
                           for e in entries], sort_keys=True, default=str)

    # ── preview / apply / undo ───────────────────────────────────────
    def _gantt_compute_preview(self):
        """(Re)build the auto-schedule preview for every lane."""
        ax = self._gantt_axis()
        if not isinstance(ax, dict):
            self._gantt_preview = None
            return
        groups, lanes = self._gantt_collect(ax)
        pv = self._gantt_preview or {"choices": {}}
        pv.update(order=self._gantt_order(), placed={}, wont={}, durs={},
                  sig=self._plan_signature(self._plan_entries))
        choices = pv["choices"]
        for gis in lanes.values():
            blocks = []
            for gi in gis:
                g = groups[gi]
                if g["ws"] is None or choices.get(gi, ("",))[0] == "remove":
                    continue
                dur = choices[gi][1] if choices.get(gi, ("",))[0] == "shorten" else g["dur"]
                pv["durs"][gi] = dur
                blocks.append({"key": gi, "ws": g["ws"], "we": g["we"], "dur": dur,
                               "transit": g["transit"], "idx": g["idx"]})
            placed, wont = auto_schedule(blocks, pv["order"])
            pv["placed"].update(placed)
            for w in wont:
                pv["wont"][w["key"]] = w
        self._gantt_preview = pv

    def _gantt_apply_preview(self):
        pv = self._gantt_preview
        if not pv:
            return
        before = [dict(e) for e in self._plan_entries]
        ax = self._gantt_axis()
        groups, _ = self._gantt_collect(ax) if isinstance(ax, dict) else ([], {})
        moved = 0
        drop = []
        for g in groups:
            gi = g["key"]
            choice = pv["choices"].get(gi, ("",))
            if choice[0] == "remove":
                drop += g["member_idxs"]
                continue
            if gi not in pv["placed"]:
                continue
            new_dur = pv["durs"].get(gi, g["dur"])
            if abs(new_dur - g["dur"]) > 1e-6 and g["dur"] > 0:
                f = new_dur / g["dur"]
                for mi in g["member_idxs"]:
                    e = self._plan_entries[mi]
                    hrs = round((e.get("allocated_hrs") or 0.0) * f, 2)
                    exp = max(float(e.get("exp_s") or 0.1), 0.1)
                    e["allocated_hrs"] = hrs
                    e["n_subs"] = int(hrs * 3600.0 / exp)
                    e["total_int_hrs"] = round(e["n_subs"] * exp / 3600.0, 2)
            new_start = _fmt_hm(pv["placed"][gi])
            for mi in g["member_idxs"]:
                self._plan_entries[mi]["start_time"] = new_start
            moved += 1
        for mi in sorted(drop, reverse=True):
            del self._plan_entries[mi]
        self._sort_plan_by_start()          # the cards follow the new schedule
        self._gantt_push_undo(before)
        self._gantt_preview = None
        self._refresh_plan_tree()
        self._gantt_sync_grid(before)
        n_lanes = len({g["lane"] for g in groups})
        msg = f"Scheduled {moved} target(s) on {n_lanes} rig(s)"
        if drop:
            msg += " · removed " + str(len({self._plan_key_of(i, before) for i in drop})) + " from tonight"
        self._gantt_show_note(msg + " · Undo puts it back")

    @staticmethod
    def _plan_key_of(i, entries):
        e = entries[i]
        return (e["target_id"], e.get("scope", ""), e.get("camera", ""))

    def _gantt_sync_grid(self, before):
        """After the timeline changed which targets are in the plan (Apply
        removing some, Undo bringing them back), update the browsing grid
        the way adding / removing a plan card does: unpin targets no longer
        planned, pin ones that came back, and re-scan so "in plan" checks
        are right."""
        old_ids = {e["target_id"] for e in before}
        new_ids = {e["target_id"] for e in self._plan_entries}
        if old_ids == new_ids:
            return
        for tid in old_ids - new_ids:
            self._unmark_grid_touched_if_unplanned(tid)
        for tid in new_ids - old_ids:
            if tid not in getattr(self, "_grid_touched", {}):
                self._mark_grid_touched(tid)
        self._refresh_visible_grid()

    def _sort_plan_by_start(self):
        """Put Tonight's Plan in start-time order (stable). Filter rows of
        one target on one rig stay together, in their own order; targets
        with no dark window go last. Keeps the selected card selected."""
        ax = self._gantt_axis()
        if not isinstance(ax, dict) or not self._plan_entries:
            return
        groups, _ = self._gantt_collect(ax)
        sort_key = {}
        for g in groups:
            st = g["start_h"] if (g["ws"] is not None and g["start_h"] is not None) else float("inf")
            for mi in g["member_idxs"]:
                sort_key[mi] = (st, g["idx"], mi)
        order = sorted(range(len(self._plan_entries)), key=sort_key.get)
        if order == list(range(len(self._plan_entries))):
            return
        sel = self._plan_card_selected
        sel_entry = (self._plan_entries[sel]
                     if sel is not None and 0 <= sel < len(self._plan_entries) else None)
        self._plan_entries[:] = [self._plan_entries[i] for i in order]
        if sel_entry is not None:
            self._plan_card_selected = next(i for i, e in enumerate(self._plan_entries)
                                            if e is sel_entry)

    def _gantt_push_undo(self, before):
        self._gantt_undo.append((before, self._plan_signature(self._plan_entries)))
        del self._gantt_undo[:-20]

    def _gantt_undo_last(self):
        if not self._gantt_undo:
            return
        before, sig_after = self._gantt_undo.pop()
        if self._plan_signature(self._plan_entries) != sig_after:
            self._gantt_undo.clear()
            self._gantt_show_note("The plan was changed since then (targets added, removed or "
                                  "edited) — nothing to undo")
            self._draw_queue_gantt()
            return
        now = list(self._plan_entries)
        self._plan_entries[:] = before
        self._gantt_preview = None
        self._refresh_plan_tree()
        self._gantt_sync_grid(now)
        self._gantt_show_note("Undone")

    def _gantt_button(self, action):
        """Toolbar / tray clicks (canvas items tagged btn:<action>)."""
        verb, _, arg = action.partition(":")
        if verb == "order":
            self.data.setdefault("settings", {})["schedule_order"] = arg
            try:
                self._persist_data()
            except Exception:      # noqa: BLE001 — a preference, not worth an error box
                pass
            if self._gantt_preview is not None:
                self._gantt_compute_preview()
        elif verb == "auto":
            self._gantt_preview = None
            self._gantt_compute_preview()
            pv = self._gantt_preview
            if pv is not None and not pv["placed"] and not pv["wont"]:
                self._gantt_preview = None
                self._gantt_show_note("Nothing to schedule — no target has a dark window tonight")
        elif verb == "apply":
            self._gantt_apply_preview()
            return
        elif verb == "cancel":
            self._gantt_preview = None
        elif verb == "undo":
            self._gantt_undo_last()
            return
        elif verb == "gappicks":
            st = self.data.setdefault("settings", {})
            st["gap_picks"] = not self._gap_picks_on()
            try:
                self._persist_data()
            except Exception:      # noqa: BLE001 — a preference, not worth an error box
                pass
        elif verb == "pick":
            self._gap_pick_add(int(arg))
            return
        elif verb == "saverig":
            sc_, cam_, red_ = arg.split("|", 2)
            self._save_lane_rigs((sc_, cam_, float(red_)))
            return
        elif verb == "rmblock":
            gi = int(arg)
            groups = getattr(self, "_gantt_groups", [])
            if 0 <= gi < len(groups):
                self._remove_plan_block(list(groups[gi]["member_idxs"]))
            return
        elif verb in ("shorten", "remove", "reopen") and self._gantt_preview is not None:
            gi = int(arg)
            ch = self._gantt_preview["choices"]
            if verb == "reopen":
                ch.pop(gi, None)
            elif verb == "remove":
                ch[gi] = ("remove",)
            else:
                w = self._gantt_preview["wont"].get(gi)
                if w and w["free"] >= 0.25:
                    ch[gi] = ("shorten", math.floor(w["free"] * 10 + 1e-6) / 10.0)
            self._gantt_compute_preview()
        self._draw_queue_gantt()

    # ── drawing ──────────────────────────────────────────────────────
    def _g_rrect(self, x1, y1, x2, y2, r, **kw):
        return self.queue_gantt.create_polygon(_round_rect_points(x1, y1, x2, y2, r),
                                               smooth=True, **kw)

    def _g_chip(self, x, y, text, tag, P, kind="normal", font=("Helvetica", 9), h=22):
        """A rounded button/pill on the canvas; returns its right edge."""
        cv = self.queue_gantt
        w = tkfont.Font(family=font[0], size=font[1],
                        weight=font[2] if len(font) > 2 else "normal").measure(text) + 18
        fill, edge, ink = {
            "primary": (P["accent"], P["accent"], P["accent_ink"]),
            "on":      (P["accent"], P["accent"], P["accent_ink"]),
            "off":     (P["bg"], P["bg"], P["dim"]),
            "red":     (P["red_bg"], P["red_edge"], P["red_ink"]),
            "ok":      (P["ok_bg"], P["ok_edge"], P["ok_ink"]),
            "warn":    (P["warn_bg"], P["warn_edge"], P["warn_ink"]),
            "dim":     (P["btn"], P["btn_edge"], P["dim"]),
        }.get(kind, (P["btn"], P["btn_edge"], P["text"]))
        tags = ("btn:" + tag,) if tag else ()
        self._g_rrect(x, y, x + w, y + h, h / 2.0, fill=fill, outline=edge, tags=tags)
        cv.create_text(x + w / 2.0, y + h / 2.0, text=text, fill=ink, font=font, tags=tags)
        return x + w

    def _gantt_legend(self, x_right, y, P):
        """Key for the peak marker, right-aligned at (x_right, y)."""
        cv = self.queue_gantt
        cv.delete("legend")
        txt = "peak = transit, highest in the sky  ·  hover a block for details"
        mx = x_right - tkfont.Font(family="Helvetica", size=8).measure(txt) - 12
        cv.create_text(x_right, y, anchor="e", text=txt, fill=P["dim"],
                       font=("Helvetica", 8), tags=("legend",))
        cv.create_polygon(mx - 5, y - 5, mx + 5, y - 5, mx, y + 3, fill=P["peak"],
                          outline="", tags=("legend",))

    def _g_peak_mark(self, g, a, bend, h_to_x, by0, by1, ink, P, ax0, ax1, row_busy=False):
        """Draw the transit (peak altitude) marker for one block: an amber cap
        on its top edge with a dotted line down. Returns the peak time text
        when the peak falls inside the block, else None. A peak outside the
        block shows as a hollow cap in the same row (when nothing else sits
        there), so you can see how far from its best the target is booked."""
        cv = self.queue_gantt
        tr = g.get("transit")
        if tr is None or not (ax0 <= tr <= ax1):
            return None
        xt = h_to_x(tr)
        col = P["peak"]
        lbl = _fmt_hm(tr)
        if not (a < tr < bend):
            if row_busy:          # another block sits there — hover gives the time
                return None
            cv.create_line(xt, by0 + 2, xt, by1 - 2, fill=col, dash=(2, 3))
            cv.create_polygon(xt - 5, by0 - 1, xt + 5, by0 - 1, xt, by0 + 6, fill="",
                              outline=col)
            cv.create_text(xt + 4, (by0 + by1) / 2, anchor="w", fill=col,
                           font=("Helvetica", 7), text=f"peak {lbl}")
            return None
        cv.create_line(xt, by0 + 1, xt, by1 - 1, fill=ink, width=1, dash=(2, 2))
        cv.create_polygon(xt - 6, by0 - 2, xt + 6, by0 - 2, xt, by0 + 7, fill=col,
                          outline=P["peak_bg"])
        return lbl

    def _gantt_hover_text(self, gi):
        g = self._gantt_groups[gi]
        bits = [g["target_id"]]
        if g.get("transit") is not None:
            bits.append(f"peak {_fmt_hm(g['transit'])} at {max(0.0, g['peak_alt']):.0f}°")
        bits.append(f"window {g['win_start']}–{g['win_end']}")
        st = g["start_h"]
        bits.append(f"booked {_fmt_hm(st)}–{_fmt_hm(st + g['dur'])} ({g['dur']:.1f}h)")
        return "  ·  ".join(bits)

    def _draw_queue_gantt(self):
        """Draw Tonight's Plan as Rig Lanes: one lane per rig (scope +
        camera), each target a block on its lane. Overlapping blocks stack
        with a red outline and a hatched clash strip; a toolbar runs the
        auto-scheduler (preview → Apply) and Undo; a tray lists what won't
        fit. Drag a block to move its start inside the target's window.
        Pure drawing — it never changes ``_plan_entries``."""
        if not hasattr(self, "queue_gantt"):
            return
        cv = self.queue_gantt
        if not cv.winfo_ismapped():
            return   # strip is collapsed — nothing to draw
        cv.update_idletasks()
        cw = cv.winfo_width()
        LW, RM = self._G_LW, self._G_RM
        pw = cw - LW - RM
        if pw <= 40:
            self.root.after(80, self._draw_queue_gantt)
            return
        P = self._gantt_palette()
        cv.delete("all")
        cv.configure(bg=P["bg"])
        self._gantt_picks = []
        self._gap_tip_hide()
        self._gantt_row_info = []
        self._gantt_drag_bounds = {}

        def set_height(h):
            try:
                cur = int(float(cv.cget("height")))
            except (TypeError, ValueError):
                cur = -1
            if cur != h:
                cv.config(height=h)
                self.root.after_idle(self._draw_queue_gantt)
                return True
            return False

        def empty(msg):
            if set_height(110):
                return
            cv.create_text(cw // 2, 55, text=msg, fill=P["dim"], font=("Helvetica", 11))

        newlane = getattr(self, "_gantt_newlane", None)     # a row drag wants a fresh lane
        if not self._plan_entries and newlane is None:
            self._gantt_preview = None
            return empty("Add targets to Tonight's Plan to see the schedule timeline")
        ax = self._gantt_axis()
        if not isinstance(ax, dict):
            return empty(ax)

        pv = self._gantt_preview
        if pv is not None and pv.get("sig") != self._plan_signature(self._plan_entries):
            pv = self._gantt_preview = None        # plan changed under the preview
        groups, lanes = self._gantt_collect(ax)
        self._gantt_groups = groups
        self._gantt_ax = ax
        self._gantt_lane_rects = []          # (lane, y0, y1, real busy spans) for drops / picks
        ax0, ax1 = ax["ax0"], ax["ax1"]
        rng = max(ax1 - ax0, 0.1)
        h_to_x = lambda h: LW + (h - ax0) / rng * pw
        clampx = lambda x: max(LW, min(cw - RM, x))
        self._gantt_ax_start, self._gantt_ax_range, self._gantt_pw = ax0, rng, pw

        # where each block sits (preview or real)
        def span_of(g):
            if g["ws"] is None:
                return None
            if pv is not None:
                if pv["choices"].get(g["key"], ("",))[0] == "remove":
                    return None
                if g["key"] in pv["placed"]:
                    st = pv["placed"][g["key"]]
                    return st, st + pv["durs"].get(g["key"], g["dur"])
            return g["start_h"], g["start_h"] + g["dur"]

        lane_layout = []
        for lane, gis in lanes.items():
            spans = [(gi, *span_of(groups[gi])) for gi in gis if span_of(groups[gi])]
            if self._gantt_frozen_rows is not None and self._gantt_drag_idx is not None:
                rows = {gi: self._gantt_frozen_rows.get(gi, 0) for gi, _, _ in spans}
                n_rows = max(rows.values(), default=0) + 1
            else:
                rows, n_rows = lane_rows(spans)
            lane_layout.append((lane, gis, spans, rows, n_rows))

        tray = []   # (gi, kind)
        for g in groups:
            if g["ws"] is None:
                tray.append((g["key"], "invisible"))
            elif pv is not None and (g["key"] in pv["wont"]
                                     or pv["choices"].get(g["key"], ("",))[0] == "remove"):
                tray.append((g["key"], "wont"))

        TOOL, AXH, SKY, ROW = self._G_TOOL_H, self._G_AXIS_H, self._G_SKY_H, self._G_ROW_H
        lanes_top = TOOL + AXH + SKY + self._G_CLOUD_H + 8
        lane_info = {lane: self._lane_rigs(lane) for lane, *_ in lane_layout}
        lane_hs = [max(n * ROW + 10, 76 if any(r["saved"] is None for r in lane_info[lane]) else 58)
                   for lane, *_, n in lane_layout]
        tray_h = (len(tray) * 28 + 14) if tray else 0
        total_h = (lanes_top + sum(lane_hs) + 6 * len(lane_hs) + tray_h + 8
                   + (64 if newlane is not None else 0)
                   + (24 if getattr(self, "_row_drag", None) else 0))   # room for the drop note
        if set_height(max(150, int(total_h))):
            return

        # ── toolbar ──
        y = 6
        x = LW
        cv.create_text(12, y + 11, text="SCHEDULE", anchor="w", fill=P["dim"],
                       font=("Helvetica", 9, "bold"))
        if pv is None:
            n_t = sum(1 for g in groups if g["ws"] is not None)
            cv.create_text(12, y + 25, text=f"{len(lanes)} rig(s) · {n_t} target(s)",
                           anchor="w", fill=P["dim"], font=("Helvetica", 8))
        cv.create_text(x, y + 11, text="Order by", anchor="w", fill=P["dim"],
                       font=("Helvetica", 9))
        x += 58
        order = self._gantt_order()
        seg_w = sum(tkfont.Font(family="Helvetica", size=9).measure(lbl) + 18
                    for _, lbl in SCHEDULE_ORDERS) + 6
        self._g_rrect(x, y - 1, x + seg_w, y + 23, 12, fill=P["bg"], outline=P["btn_edge"])
        sx = x + 3
        for key, lbl in SCHEDULE_ORDERS:
            sx = self._g_chip(sx, y + 1, lbl, "order:" + key, P,
                              "on" if key == order else "off", h=20)
        x += seg_w + 12
        if pv is None:
            x = self._g_chip(x, y, "Auto-schedule all rigs", "auto", P, "primary",
                             font=("Helvetica", 9, "bold")) + 8
            x = self._g_chip(x, y, "Undo", "undo" if self._gantt_undo else "", P,
                             "normal" if self._gantt_undo else "dim") + 8
            self._g_chip(x, y, "＋ Gap picks", "gappicks", P,
                         "on" if self._gap_picks_on() else "off")
        else:
            x = self._g_chip(x, y, "Apply", "apply", P, "primary",
                             font=("Helvetica", 9, "bold")) + 8
            x = self._g_chip(x, y, "Cancel", "cancel", P) + 12
            cv.create_text(x, y + 11, anchor="w", fill=P["dim"], font=("Helvetica", 9, "italic"),
                           text="Preview — dashed blocks are the new times")

        # legend / hover readout, right end of the toolbar
        self._gantt_hover_gi = None
        self._gantt_hover_item = cv.create_text(cw - RM, y + 11, anchor="e", fill=P["dim"],
                                                font=("Helvetica", 8), text="")
        self._gantt_legend(cw - RM, y + 11, P)

        # ── hour axis ──
        ya = TOOL + AXH / 2.0
        hh = math.ceil(ax0)
        while hh <= ax1:
            xx = h_to_x(hh)
            cv.create_text(xx, ya, text=f"{int(hh) % 24:02d}:00", fill=P["dim"],
                           font=("Helvetica", 9, "bold"))
            hh += 1

        # ── sky band: dark, moon up, moon-free ──
        y0, y1 = TOOL + AXH, TOOL + AXH + SKY
        cv.create_text(LW - 10, (y0 + y1) / 2, text="SKY", anchor="e", fill=P["dim"],
                       font=("Helvetica", 8, "bold"))
        self._g_rrect(LW, y0, cw - RM, y1, 6, fill=P["lane"], outline="")
        xd0, xd1 = h_to_x(ax["ds"]), h_to_x(ax["de"])
        cv.create_rectangle(xd0, y0, xd1, y1, fill=P["lane_dark"], outline="")
        moon_spans, illum = self._gantt_moon_spans(ax)
        free = _free_gaps(moon_spans, ax["ds"], ax["de"])
        for a, b in free:
            cv.create_rectangle(h_to_x(a), y0, h_to_x(b), y1, fill=P["moonfree"], outline="")
        for a, b in moon_spans:
            cv.create_rectangle(clampx(h_to_x(a)), y0, clampx(h_to_x(b)), y0 + 5,
                                fill=P["moon"], outline="")
        # Labels go left to right; each starts after the previous one ends and
        # is dropped if what's left of its stretch can't hold it (no overprint).
        sky_labels = [(xd0, xd1, P["accent"], f"dark {_fmt_hm(ax['ds'])}")]
        if free:
            a, b = max(free, key=lambda g: g[1] - g[0])
            sky_labels.append((h_to_x(a), h_to_x(b), P["ok"],
                               f"moon-free {_fmt_hm(a)}–{_fmt_hm(b)}"))
        if moon_spans:
            a, b = max(moon_spans, key=lambda g: g[1] - g[0])
            sky_labels.append((max(clampx(h_to_x(a)), xd0), clampx(h_to_x(b)), P["moon"],
                               f"moon up · {illum}%"))
        x_free = LW
        for xa, xb, col, txt in sorted(sky_labels, key=lambda l: l[0]):
            x = max(xa + 4, x_free)
            it = cv.create_text(x, y0 + 13, anchor="w", fill=col, font=("Helvetica", 8), text=txt)
            bx = cv.bbox(it)
            if bx[2] > min(xb, cw - RM) - 2:
                cv.delete(it)                  # no room left in its stretch
                continue
            x_free = bx[2] + 10

        # ── cloud forecast row ──
        self._draw_cloud_row(ax, TOOL + AXH + SKY + 3, h_to_x, clampx, cw, RM, LW, P)

        # ── lanes ──
        ink_font = ("Helvetica", 9, "bold")
        y = lanes_top
        for (lane, gis, spans, rows, n_rows), lh in zip(lane_layout, lane_hs):
            ly0, ly1 = y, y + lh
            accent = self._get_rig_accent_color(lane[0], lane[1])
            blk = self._gantt_mix(accent, 0.42, P["bg"]) if self.night_mode else accent
            # label column
            cv.create_rectangle(0, ly0, 3, ly1, fill=blk, outline="")
            unsaved = self._draw_lane_label(lane, lane_info.get(lane, []), ly0, P)
            pairs, clash = overlap_info([(a, b) for _, a, b in spans])
            past = any(b > groups[gi]["we"] + 1e-6 for gi, _, b in spans)
            if pairs:
                # count targets caught in a clash, not pairs (4 at once = 6 pairs)
                n_clash = sum(1 for gi, a, b in spans
                              if any(gj != gi and a < d - 1e-6 and c < b - 1e-6
                                     for gj, c, d in spans))
                pill, kind = f"{n_clash} targets overlap", "red"
            elif past:
                pill, kind = "runs past window", "warn"
            else:
                busy = sorted((max(a, ax["ds"]), min(b, ax["de"])) for _, a, b in spans)
                used = (ax["de"] - ax["ds"]) - sum(z - a for a, z in _free_gaps(busy, ax["ds"], ax["de"]))
                pill, kind = f"OK · {max(0.0, ax['de'] - ax['ds'] - used):.1f}h free", "ok"
            self._g_chip(12, ly0 + 34, pill, "", P, kind, font=("Helvetica", 8), h=17)
            if unsaved:
                self._g_chip(12, ly0 + 54, "☆ Save as rig",
                             "saverig:%s|%s|%s" % lane, P, "warn", font=("Helvetica", 8), h=17)
            busy_real = [(groups[gi]["start_h"], groups[gi]["start_h"] + groups[gi]["dur"])
                         for gi in gis if groups[gi]["ws"] is not None]
            self._gantt_lane_rects.append((lane, ly0, ly1, busy_real))
            # lane body
            self._g_rrect(LW, ly0, cw - RM, ly1, 9, fill=P["lane"], outline=P["lane_edge"])
            cv.create_rectangle(max(LW + 2, xd0), ly0 + 1, min(cw - RM - 2, xd1), ly1 - 1,
                                fill=P["lane_dark"], outline="")
            hh = math.ceil(ax0)
            while hh <= ax1:
                xx = h_to_x(hh)
                cv.create_line(xx, ly0 + 2, xx, ly1 - 2, fill=P["grid"], dash=(2, 4))
                hh += 1
            # dragged block: show its window in its row
            if self._gantt_drag_idx is not None and self._gantt_drag_idx in rows:
                g = groups[self._gantt_drag_idx]
                r = rows[g["key"]]
                ry = ly0 + 5 + r * ROW
                self._g_rrect(clampx(h_to_x(g["ws"])), ry, clampx(h_to_x(g["we"])), ry + ROW - 4, 7,
                              fill="", outline=blk, dash=(3, 3))
            # blocks
            clashing = set()
            for gi, a, b in spans:
                for gj, c, d in spans:
                    if gi != gj and a < d - 1e-6 and c < b - 1e-6:
                        clashing.add(gi)
            for gi, a, b in spans:
                g = groups[gi]
                r = rows.get(gi, 0)
                by0 = ly0 + 5 + r * ROW
                by1 = by0 + ROW - 4
                ghost = pv is not None and gi in pv["placed"] and (
                    abs(pv["placed"][gi] - g["start_h"]) > 1 / 120.0
                    or abs(pv["durs"].get(gi, g["dur"]) - g["dur"]) > 1e-6)
                bend = min(b, g["we"])
                bx0, bx1 = clampx(h_to_x(a)), clampx(h_to_x(bend))
                if bx1 - bx0 < 4:
                    bx1 = bx0 + 4
                is_drag = gi == self._gantt_drag_idx
                is_sel = self._plan_card_selected in g["member_idxs"]
                outline = (P["red"] if gi in clashing
                           else P["text"] if is_sel else (P["ink"] if is_drag else ""))
                if ghost:
                    self._g_rrect(bx0, by0, bx1, by1, 7, fill=P["lane"], outline=blk,
                                  width=2, dash=(5, 3))
                    ink = blk
                else:
                    self._g_rrect(bx0, by0, bx1, by1, 7, fill=blk, outline=outline,
                                  width=(3 if is_sel else 2) if outline else 1)
                    ink = P["ink"] if not self.night_mode else "#e0b0b0"
                if b > g["we"] + 1e-6:      # part past the window end
                    self._g_rrect(bx1, by0 + 2, clampx(h_to_x(b)), by1 - 2, 5, fill="",
                                  outline=P["red"], dash=(3, 2))
                tr_ = g.get("transit")
                row_busy = tr_ is not None and any(
                    gj != gi and rows.get(gj, 0) == r and c <= tr_ <= d for gj, c, d in spans)
                peak_tag = self._g_peak_mark(g, a, bend, h_to_x, by0, by1, ink, P,
                                             ax0, ax1, row_busy)
                wpx = bx1 - bx0
                if wpx > 46:
                    name = g["target_id"]
                    sub = f"{_fmt_hm(a)}–{_fmt_hm(b)}"
                    if peak_tag:
                        sub += f" · peak {peak_tag}"
                    if pv is not None and abs(pv["durs"].get(gi, g["dur"]) - g["dur"]) > 1e-6:
                        sub += f"  (was {g['dur']:.1f}h)"
                    f = tkfont.Font(family="Helvetica", size=9, weight="bold")
                    while name and f.measure(name) > wpx - 12:
                        name = name[:-1]
                    cv.create_text(bx0 + 7, by0 + 3, anchor="nw", text=name, fill=ink, font=ink_font)
                    if wpx > 96:
                        while sub and tkfont.Font(family="Helvetica", size=8).measure(sub) > wpx - 12:
                            sub = sub[:-1]
                        cv.create_text(bx0 + 7, by0 + 17, anchor="nw", text=sub, fill=ink,
                                       font=("Helvetica", 8))
                if pv is None and g["ws"] is not None:
                    self._gantt_row_info.append((by0, by1, gi, bx0, bx1, a))
                    self._gantt_drag_bounds[gi] = (g["ws"], g["we"])
                if is_sel and pv is None and self._gantt_drag_idx is None:
                    # ✕ on the selected block's top-right corner removes it
                    xr, yr, rr = min(bx1, cw - RM - 9) - 2, by0 + 2, 8
                    tag = ("btn:rmblock:%d" % gi,)
                    cv.create_oval(xr - rr, yr - rr, xr + rr, yr + rr, fill=P["red_bg"],
                                   outline=P["red"], width=2, tags=tag)
                    cv.create_text(xr, yr, text="✕", fill=P["red_ink"],
                                   font=("Helvetica", 8, "bold"), tags=tag)
            if pv is None and self._gantt_drag_idx is None and self._gap_picks_on():
                self._draw_gap_picks(lane, busy_real, ax, ly0, ly1, h_to_x, P)
            # clash hatch along the lane bottom
            for a, b in clash:
                hx0, hx1 = clampx(h_to_x(a)), clampx(h_to_x(b))
                cv.create_rectangle(hx0, ly1 - 6, hx1, ly1 - 1, fill=P["red_bg"], outline="")
                xx = hx0
                while xx < hx1:
                    cv.create_line(xx, ly1 - 1, min(xx + 5, hx1), ly1 - 6, fill=P["red"])
                    xx += 5
            y = ly1 + 6

        # ── "＋ New lane" row while a search-list row is dragged ──
        if newlane is not None and newlane["key"] not in lanes:
            ly0, ly1 = y, y + 58
            cv.create_rectangle(0, ly0, 3, ly1, fill=P["accent"], outline="")
            cv.create_text(12, ly0 + 6, anchor="nw", text="＋ New lane", fill=P["accent"],
                           font=("Helvetica", 10, "bold"))
            _fs = tkfont.Font(family="Helvetica", size=8)
            _nl = newlane["label"]
            while _nl and _fs.measure(_nl) > LW - 18:
                _nl = _nl[:-2] + "…"
            cv.create_text(12, ly0 + 22, anchor="nw", text=_nl, fill=P["dim"],
                           font=("Helvetica", 8))
            cv.create_text(12, ly0 + 35, anchor="nw",
                           text="active rig" if newlane.get("saved") else "active rig · not saved",
                           fill=P["dim"] if newlane.get("saved") else P["warn"],
                           font=("Helvetica", 8, "italic"))
            self._g_rrect(LW, ly0, cw - RM, ly1, 9, fill=P["bg"], outline=P["accent"],
                          width=2, dash=(6, 4))
            self._gantt_lane_rects.append((newlane["key"], ly0, ly1, []))
            y = ly1 + 6

        # ── won't-fit tray ──
        if tray:
            ty0 = y + 2
            ty1 = ty0 + tray_h - 6
            handled = lambda gi, kind: (kind == "wont" and pv is not None
                                        and pv["choices"].get(gi, ("",))[0] == "remove")
            open_items = any(not handled(gi, kind) for gi, kind in tray)
            if open_items:
                cv.create_text(LW - 10, ty0 + 14, anchor="e", text="WON'T FIT", fill=P["red"],
                               font=("Helvetica", 8, "bold"))
                self._g_rrect(LW, ty0, cw - RM, ty1, 9,
                              fill=P["red_bg"] if self.night_mode else "#160b0f",
                              outline=P["red_edge"], dash=(4, 3))
            else:                       # every row dealt with — nothing alarming left
                cv.create_text(LW - 10, ty0 + 14, anchor="e", text="ON APPLY", fill=P["dim"],
                               font=("Helvetica", 8, "bold"))
                self._g_rrect(LW, ty0, cw - RM, ty1, 9, fill=P["lane"],
                              outline=P["lane_edge"], dash=(4, 3))
            ry = ty0 + 7
            for gi, kind in tray:
                g = groups[gi]
                x = LW + 10
                if kind == "invisible":
                    self._g_chip(x, ry, f"{g['target_id']} · {g['scope'][:14]} · not up in the dark tonight",
                                 "", P, "red", font=("Helvetica", 8), h=20)
                elif handled(gi, kind):
                    x = self._g_chip(x, ry, f"✓  {g['target_id']} · {g['scope'][:14]} · comes off "
                                     "tonight's plan when you Apply", "", P, "dim",
                                     font=("Helvetica", 8), h=20) + 10
                    self._g_chip(x, ry, "Change", f"reopen:{gi}", P, "normal",
                                 font=("Helvetica", 8), h=20)
                else:
                    w = pv["wont"].get(gi)
                    txt = (f"{g['target_id']} · {g['scope'][:14]} · needs {w['need']:.1f}h, "
                           f"{w['free']:.1f}h free in its window")
                    x = self._g_chip(x, ry, txt, "", P, "red", font=("Helvetica", 8), h=20) + 10
                    if w and w["free"] >= 0.25:
                        x = self._g_chip(x, ry, f"Shorten to {math.floor(w['free'] * 10 + 1e-6) / 10:.1f}h",
                                         f"shorten:{gi}", P, "normal", font=("Helvetica", 8), h=20) + 6
                    self._g_chip(x, ry, "Remove from tonight", f"remove:{gi}", P, "normal",
                                 font=("Helvetica", 8), h=20)
                ry += 28

        # ── "Now" line (only when viewing today's date) ──
        if _PLANNING_DATE is None:
            now = datetime.now()
            now_h = _norm_h(now.hour + now.minute / 60.0, ax0)
            if ax0 <= now_h <= ax1:
                xn = h_to_x(now_h)
                cv.create_line(xn, TOOL + AXH, xn, lanes_top + sum(lane_hs) + 6 * len(lane_hs),
                               fill=P["now"], dash=(4, 2))

    # ── 2d: lane rigs, drops from the search list, gap picks ─────────────
    def _row_reducer(self, e):
        """A plan row's reducer as a float — rows saved before reducers were
        stored borrow a saved rig with the same scope + camera, else 1.0."""
        red = e.get("reduction")
        if red is None:
            twin = next((r for r in self.data.get("settings", {}).get("rigs", [])
                         if r.get("scope") == e.get("scope") and r.get("camera") == e.get("camera")),
                        None)
            red = twin.get("reduction") if twin else 1.0
        return self._red_float(red)

    def _lane_key(self, e):
        """The Night Strip lane a plan row sits on: scope + camera + reducer
        (a reducer change is a different rig, like a new camera)."""
        return (e.get("scope", ""), e.get("camera", ""), round(self._row_reducer(e), 3))

    def _lane_rigs(self, lane):
        """The distinct rigs on a lane (scope + camera): one dict per
        reducer + filter set used by its plan rows, with the saved rig it
        matches (or None)."""
        scope, cam = lane[0], lane[1]
        color = self._camera_is_color(cam)
        out, seen = [], set()
        for e in self._plan_entries:
            if e.get("scope") != scope or e.get("camera") != cam:
                continue
            if len(lane) > 2 and self._lane_key(e) != tuple(lane):
                continue
            red = self._row_reducer(e)
            filt = "" if color else (e.get("filter_mode") or "")
            k = (round(red, 3), filt)
            if k in seen:
                continue
            seen.add(k)
            out.append({"red": red, "filt": filt, "fm": e.get("filter_mode") or "",
                        "saved": self._rig_matching(scope, cam, red, filt)})
        return out

    def _draw_lane_label(self, lane, rigs, ly0, P):
        """A lane's title (rig name, or scope + TRIAL) and its detail line.
        Returns True when the lane has a rig that isn't saved."""
        cv = self.queue_gantt
        scope, cam = lane[0], lane[1]
        maxw = self._G_LW - 18
        fb = tkfont.Font(family="Helvetica", size=10, weight="bold")
        fs = tkfont.Font(family="Helvetica", size=8)

        def fit(text, f, w):
            while text and f.measure(text) > w:
                text = text[:-2] + "…" if len(text) > 2 else ""
            return text
        unsaved = any(r["saved"] is None for r in rigs)
        short_cam = self._short_camera(cam)
        if len(rigs) == 1 and not unsaved:
            r = rigs[0]
            title = r["saved"].get("name", scope)
            sub = f"{scope} · {short_cam} · {self._red_str(r['red'])}"
        elif len(rigs) <= 1:
            # unsaved: the gear is the title, TRIAL says it isn't a saved rig
            r = rigs[0] if rigs else {"red": 1.0}
            title = scope or "?"
            sub = f"{short_cam} · {self._red_str(r['red'])}"
        else:
            # several rigs on one camera: name them by what differs
            title = scope or "?"
            same_red = len({round(r["red"], 3) for r in rigs}) == 1
            same_f = len({r["filt"] for r in rigs}) == 1
            names = [(r["filt"] or "color") if same_red else
                     self._red_str(r["red"]) if same_f else
                     f"{r['filt'] or 'color'} {self._red_str(r['red'])}" for r in rigs]
            sub = f"{len(rigs)} rigs · " + ", ".join(names)
        tag_w = (fs.measure("TRIAL") + 8) if unsaved else 0
        title = fit(title, fb, maxw - tag_w - (6 if unsaved else 0))
        cv.create_text(12, ly0 + 4, anchor="nw", text=title, fill=P["text"],
                       font=("Helvetica", 10, "bold"))
        if unsaved:
            tx = 12 + fb.measure(title) + 6
            cv.create_rectangle(tx, ly0 + 5, tx + tag_w, ly0 + 17, fill=P["warn_bg"],
                                outline=P["warn_edge"])
            cv.create_text(tx + tag_w / 2.0, ly0 + 11, text="TRIAL", fill=P["warn"],
                           font=("Helvetica", 7, "bold"))
        cv.create_text(12, ly0 + 19, anchor="nw", text=fit(sub, fs, maxw), fill=P["dim"],
                       font=("Helvetica", 8))
        return unsaved

    @staticmethod
    def _short_camera(cam):
        """Camera name without a short maker prefix: "ZWO 6200MM Pro" →
        "6200MM Pro" (lane labels are narrow)."""
        w = (cam or "").split()
        if len(w) > 1 and w[0].isalpha() and w[0].isupper() and len(w[0]) <= 4:
            return " ".join(w[1:])
        return cam or ""

    def _save_lane_rigs(self, lane):
        """☆ Save as rig on a lane: name and save each unsaved rig on it
        (Explore's prompt and save)."""
        scope, cam = lane[0], lane[1]
        rigs = [r for r in self._lane_rigs(lane) if r["saved"] is None]
        saved_names = []
        for r in rigs:
            init = f"{scope} · {cam}" + (f" · {r['filt']}" if len(rigs) > 1 and r["filt"] else "")
            name = simpledialog.askstring(
                "Save as rig", f"Name this rig:\n{scope} · {cam} · {self._red_str(r['red'])}"
                + (f" · {r['filt']}" if r["filt"] else ""),
                initialvalue=init, parent=self.root)
            if not name or not name.strip():
                continue
            if name.strip() == "Custom…":
                messagebox.showerror("Reserved name",
                                     "\"Custom…\" is a reserved label — please choose another name.")
                continue
            snap = {"scope": scope, "reduction": self._red_str(r["red"]),
                    "camera": cam, "filter": r["filt"]}
            if self._save_rig_snapshot(name, snap, parent=self.root):
                saved_names.append(name.strip())
        if saved_names:
            if (self.scope_choice.get() == scope and self.camera_choice.get() == cam
                    and self.rig_choice.get() == "Custom…"):
                m = self._rig_matching(scope, cam, self.reduction_factor.get(),
                                       "" if self._camera_is_color(cam) else self.filter_mode.get())
                if m is not None:
                    self.data.setdefault("settings", {})["active_rig"] = m.get("name", "")
            self._update_rig_indicator()
            if getattr(self, "_explore_rigs", None):
                self._explore_refresh_cards()
            self._show_toast("Saved rig: " + ", ".join(saved_names))
        self._draw_queue_gantt()

    # ── cloud forecast ─────────────────────────────────────────────────
    def _cloud_key(self, ax):
        return (round(ax["lat"], 3), round(ax["lon"], 3), round(ax["d0"], 2))

    def _cloud_state(self, ax):
        """('ok', samples, fetched_ts) | ('loading',) | ('note', text) for
        tonight's axis; starts a background fetch when needed."""
        plan_day = _planning_local_noon().date()
        ahead = (plan_day - datetime.now().date()).days
        if ahead > 15:
            return ("note", "no cloud forecast this far ahead (16 days max)")
        if ahead < -90:
            return ("note", "no cloud forecast for that long ago")
        key = self._cloud_key(ax)
        cache = self.__dict__.setdefault("_cloud_cache", {})
        hit = cache.get(key)
        now = time.time()
        if hit is not None:
            ok, payload, ts = hit
            if now - ts < (CLOUD_TTL_S if ok else CLOUD_FAIL_TTL_S):
                return ("ok", payload, ts) if ok else ("note", payload)
        inflight = self.__dict__.setdefault("_cloud_inflight", set())
        if key not in inflight:
            inflight.add(key)
            d_end = ax["d0"] + (ax["de"] - ax["ds"]) / 24.0
            to_date = lambda jd: datetime.fromtimestamp((jd - 2440587.5) * 86400.0, timezone.utc).strftime("%Y-%m-%d")
            url = cloud_url(ax["lat"], ax["lon"], to_date(ax["d0"] - 0.1), to_date(d_end + 0.1))
            threading.Thread(target=self._cloud_fetch, args=(key, url), daemon=True,
                             name="cloud-forecast").start()
        if hit is not None and hit[0]:
            return ("ok", hit[1], hit[2])          # keep showing the old one while refreshing
        return ("loading",)

    def _cloud_fetch(self, key, url):
        """Background: fetch + parse, then redraw the strip on the Tk thread."""
        try:
            with _urlopen(url, 20) as resp:
                js = json.loads(resp.read().decode("utf-8"))
            res = (True, parse_clouds(js), time.time())
        except urllib.error.HTTPError as exc:
            try:
                reason = json.loads(exc.read().decode("utf-8")).get("reason", "")
            except Exception:      # noqa: BLE001
                reason = ""
            sys.stderr.write(f"[clouds] {url} → HTTP {exc.code} {reason}\n")
            res = (False, "no cloud forecast for this night", time.time())
        except Exception as exc:   # noqa: BLE001 — offline, DNS, timeout, bad JSON
            sys.stderr.write(f"[clouds] {url} → {exc!r}\n")
            res = (False, "cloud forecast unavailable (offline?)", time.time())

        def _land():
            self.__dict__.setdefault("_cloud_cache", {})[key] = res
            self.__dict__.setdefault("_cloud_inflight", set()).discard(key)
            self._draw_queue_gantt()
        try:
            self.root.after(0, _land)
        except Exception:          # noqa: BLE001 — app closing
            pass

    def _draw_cloud_row(self, ax, y0, h_to_x, clampx, cw, RM, LW, P):
        """CLOUD row: hourly cells clear → overcast, the clearest stretch
        labeled, or a short note."""
        cv = self.queue_gantt
        y1 = y0 + self._G_CLOUD_H - 6
        self._gantt_cloud = None
        cv.create_text(LW - 10, (y0 + y1) / 2, text="CLOUD", anchor="e", fill=P["dim"],
                       font=("Helvetica", 8, "bold"))
        self._g_rrect(LW, y0, cw - RM, y1, 5, fill=P["lane"], outline="")
        st = self._cloud_state(ax)
        if st[0] != "ok":
            cv.create_text(LW + 8, (y0 + y1) / 2, anchor="w", fill=P["dim"],
                           font=("Helvetica", 8, "italic"),
                           text="fetching cloud forecast…" if st[0] == "loading" else st[1])
            return
        samples, fetched = st[1], st[2]
        nm = self.night_mode
        over = "#c25050" if nm else "#cbd5e1"
        cells = []
        for ts, tot, lo, mid, hi in samples:
            # place each hour by its real time (the request spans two
            # calendar days — time of day alone would fold them together)
            h = ax["ds"] + ((ts / 86400.0 + 2440587.5) - ax["d0"]) * 24.0
            if h + 1.0 <= ax["ax0"] or h >= ax["ax1"]:
                continue
            x0, x1 = clampx(h_to_x(h)), clampx(h_to_x(h + 1.0))
            if x1 - x0 < 1:
                continue
            col = self._gantt_mix(over, 0.12 + 0.78 * max(0.0, min(1.0, tot / 100.0)), P["lane"])
            cv.create_rectangle(x0, y0 + 1, x1, y1 - 1, fill=col, outline=P["lane"])
            cells.append((h, tot, lo, mid, hi))
        if not cells:
            cv.create_text(LW + 8, (y0 + y1) / 2, anchor="w", fill=P["dim"],
                           font=("Helvetica", 8, "italic"), text="no cloud forecast for this night")
            return
        self._gantt_cloud = {"y0": y0, "y1": y1, "cells": cells, "fetched": fetched}
        clear = clear_stretch([(c[0], c[1]) for c in cells], ax["ds"], ax["de"])
        if clear is not None:
            a, b = clear
            cv.create_text((h_to_x(a) + h_to_x(b)) / 2, (y0 + y1) / 2, fill=P["ok"],
                           font=("Helvetica", 8, "bold"),
                           text=f"clear {_fmt_hm(a)}–{_fmt_hm(b)}")
        else:
            dark = [c[1] for c in cells if ax["ds"] <= c[0] + 0.5 <= ax["de"]]
            txt = "overcast" if dark and min(dark) >= 75 else "no clear hours"
            cv.create_text(h_to_x(ax["ds"]) + 6, (y0 + y1) / 2, anchor="w", fill=P["text"],
                           font=("Helvetica", 8, "bold"), text=txt)

    def _cloud_hover(self, event):
        """Hovering the CLOUD row: that hour's cloud in the toolbar readout."""
        cl = getattr(self, "_gantt_cloud", None)
        item = getattr(self, "_gantt_hover_item", None)
        if not cl or item is None or not (cl["y0"] <= event.y <= cl["y1"]) or event.x < self._G_LW:
            if getattr(self, "_cloud_hovering", False):
                self._cloud_hovering = False
                self._gantt_hover_gi = -1          # force the legend back
                self._gantt_set_hover(None)
            return False
        h = self._gantt_ax_start + (event.x - self._G_LW) / self._gantt_pw * self._gantt_ax_range
        cell = next((c for c in cl["cells"] if c[0] <= h < c[0] + 1.0), None)
        if cell is None:
            return False
        h0, tot, lo, mid, hi = cell
        parts = " · ".join(f"{n} {v:.0f}" for n, v in (("low", lo), ("mid", mid), ("high", hi))
                           if v is not None)
        fetched = datetime.fromtimestamp(cl["fetched"]).strftime("%H:%M")
        cv = self.queue_gantt
        cv.delete("legend")
        self._gantt_hover_gi = None
        self._cloud_hovering = True
        cv.itemconfig(item, fill=self._gantt_palette()["text"],
                      text=f"{_fmt_hm(h0)} · {tot:.0f}% cloud" + (f" ({parts})" if parts else "")
                           + f" · forecast {fetched}")
        return True

    def _gap_picks_on(self):
        return bool(self.data.get("settings", {}).get("gap_picks", True))

    def _lane_rig(self, lane):
        """The rig a target dropped on ``lane`` (scope, camera, reducer)
        joins: the chips' filter set when they show this exact rig's gear,
        else the lane's first plan row's."""
        scope, cam = lane[0], lane[1]
        lane_red = lane[2] if len(lane) > 2 else None
        chips_here = (hasattr(self, "scope_choice") and self.scope_choice.get() == scope
                      and self.camera_choice.get() == cam
                      and (lane_red is None or abs(self._red_float(self.reduction_factor.get())
                                                   - lane_red) < 1e-6))
        if chips_here:
            red = self._red_float(self.reduction_factor.get())
            fm = self.filter_mode.get()
        else:
            row = next((e for e in self._plan_entries
                        if e.get("scope") == scope and e.get("camera") == cam
                        and (lane_red is None or self._lane_key(e) == tuple(lane))), {})
            red = lane_red if lane_red is not None else (
                self._row_reducer(row) if row else 1.0)
            fm = row.get("filter_mode") or self.filter_mode.get()
        filt = "" if self._camera_is_color(cam) else fm
        saved = self._rig_matching(scope, cam, red, filt)
        label = (saved.get("name") if saved
                 else f"{scope} · {self._short_camera(cam)} · {self._red_str(red)}")
        return {"scope": scope, "camera": cam, "reduction": red, "filter_mode": fm,
                "label": label, "saved": saved is not None}

    def _rig_score(self, t, inp, rig):
        """Tonight score of ``t`` on ``rig`` (see _grid_scores, which does
        the same for the active rig)."""
        fov = self._rig_fov(rig["scope"], rig["camera"], rig["reduction"])
        fr = self._target_framing(t, fov[0], fov[1]) if fov and fov[0] > 0 else None
        nb = 0.0
        if not self._camera_is_color(rig["camera"]):
            mem = (self.data.get("filter_sets", {}).get(rig["filter_mode"]) or {}).get("members") or []
            nb = sum(1 for m in mem if m.get("type") == "narrowband") / len(mem) if mem else 0.0
        score, parts = tonight_score(inp, fr["span_pct"] if fr else None,
                                     fr["fits"] if fr else True, nb)
        return score, parts, inp, fr

    def _jd_to_axis_h(self, jd, ax):
        off = _utc_offset_hours()
        return _norm_h((((jd + 0.5) % 1.0) * 24.0 + off) % 24.0, ax["ax0"])

    def _target_window_h(self, t, ax):
        """The target's dark window tonight as (ws, we) on the strip axis,
        or (None, None) — the same calculation the plan rows store."""
        try:
            w0, w1, hrs, _pt, _pa, _d = _calc_best_imaging_window(
                t["ra_deg"], t["dec_deg"], ax["lat"], ax["lon"], min_alt=self._min_alt())
        except Exception:      # noqa: BLE001 — no window rather than no drag
            return None, None
        h0, h1 = self._parse_h(w0), self._parse_h(w1)
        if not hrs or h0 is None or h1 is None:
            return None, None
        ws = _norm_h(h0, ax["ax0"])
        we = h1 if h1 > ws else h1 + 24.0
        while we - ws > 24.0:
            we -= 24.0
        return ws, we

    def _plan_add_on_lane(self, t, rig, start_h, dur_h):
        """Add ``t`` on ``rig`` at ``start_h`` for ``dur_h`` hours (one Undo
        step). False when it's already on that lane."""
        key = (rig["scope"], rig["camera"], round(rig["reduction"], 3))
        if any(e["target_id"] == t["id"] and self._lane_key(e) == key for e in self._plan_entries):
            self._gantt_show_note(f"{t['id']} is already on {rig['label']} — drag its block to move it")
            return False
        self._mark_grid_touched(t["id"])
        self._add_target_to_plan_direct(
            t, rig["scope"], rig["camera"], self.bortle_choice.get(), rig["filter_mode"],
            rig["reduction"], rotation_angle=self._screen_to_sky_pa(0.0),
            framed_ra_deg=None, framed_dec_deg=None, report_text="",
            confirm_short_window=False, alloc_override=dur_h,
            start_override=_fmt_hm(start_h))
        return True

    # gap picks ─────────────────────────────────────────────────────────
    def _gap_candidates(self):
        """Search-list targets (with tonight-score inputs) not yet planned."""
        cache = getattr(self, "_grid_scan_cache", None)
        inputs = getattr(self, "_grid_inputs", None) or {}
        if not cache:
            return []
        planned = {e["target_id"] for e in self._plan_entries}
        return [t for t, _a, _r in cache[1]
                if t["id"] not in planned and (inputs.get(t["id"]) or {}).get("win_jd")]

    def _draw_gap_picks(self, lane, busy, ax, ly0, ly1, h_to_x, P):
        """Dashed '＋ NAME · score' chips in each free gap of 45 min+."""
        cv = self.queue_gantt
        gaps = [g for g in _free_gaps(sorted(busy), ax["ds"], ax["de"])
                if g[1] - g[0] >= SUGGEST_MIN_GAP_H - 1e-9]
        if not gaps:
            return
        cands = self._gap_candidates()
        if not cands:
            return
        rig = self._lane_rig(lane)
        inputs = self._grid_inputs
        default_h = self._get_default_alloc_hrs()
        used = {p["t"]["id"] for p in self._gantt_picks}
        scored = sorted(((self._rig_score(t, inputs[t["id"]], rig), t) for t in cands),
                        key=lambda st: -st[0][0])
        font = ("Helvetica", 8)
        fm = tkfont.Font(family=font[0], size=font[1])
        for a, b in gaps:
            x0, x1 = h_to_x(a) + 5, h_to_x(b) - 5
            if x1 - x0 < 60:
                continue
            ym = (ly0 + ly1) / 2.0
            self._g_rrect(h_to_x(a) + 1, ly0 + 4, h_to_x(b) - 1, ly1 - 4, 6,
                          fill="", outline=P["ok_edge"], dash=(3, 3))
            x, n = x0, 0
            for sc, t in scored:
                if n >= 3 or t["id"] in used or sc[0] <= 0:
                    continue
                inp = sc[2]
                ws = self._jd_to_axis_h(inp["win_jd"][0], ax)
                we = ws + (inp["win_jd"][1] - inp["win_jd"][0]) * 24.0
                fill = gap_fill((a, b), ws, we, default_h)
                if fill is None or fill[1] < min(SUGGEST_MIN_GAP_H, (b - a)) * 0.6:
                    continue
                text = f"＋ {t['id']} · {sc[0]}"
                w = fm.measure(text) + 16
                if x + w > x1:
                    break
                i = len(self._gantt_picks)
                self._gantt_picks.append({"t": t, "rig": rig, "start": fill[0], "dur": fill[1],
                                          "score": sc, "gap": (a, b)})
                used.add(t["id"])
                tag = ("btn:pick:%d" % i,)
                self._g_rrect(x, ym - 9, x + w, ym + 9, 9, fill=P["ok_bg"], outline=P["ok"],
                              dash=(3, 2), tags=tag)
                cv.create_text(x + w / 2.0, ym, text=text, fill=P["ok_ink"], font=font, tags=tag)
                x += w + 6
                n += 1

    def _gap_pick_add(self, i):
        picks = getattr(self, "_gantt_picks", [])
        if not (0 <= i < len(picks)):
            return
        p = picks[i]
        self._gap_tip_hide()
        self._plan_add_on_lane(p["t"], p["rig"], p["start"], p["dur"])

    def _gap_tip_show(self, i, event):
        if i == getattr(self, "_gap_tip_i", None):
            return
        self._gap_tip_hide()
        picks = getattr(self, "_gantt_picks", [])
        if i is None or not (0 <= i < len(picks)):
            return
        p = picks[i]
        t, sc = p["t"], p["score"]
        title = (f"{t['id']} · {sc[0]} on {p['rig']['label']} · "
                 f"{_fmt_hm(p['start'])}–{_fmt_hm(p['start'] + p['dur'])}")
        self._gap_tip_i = i
        self._gap_tip = ScoreTip.popup(self.queue_gantt, event.x_root + 14, event.y_root + 12,
                                       title, self._score_tip_lines(t, sc), self.night_mode)

    def _gap_tip_hide(self):
        tip = getattr(self, "_gap_tip", None)
        self._gap_tip, self._gap_tip_i = None, None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    # dragging a search-list row ────────────────────────────────────────
    def _bind_row_drag(self, widget, t, skip=()):
        """Let a search-list row (and its children, except ``skip``) be
        dragged onto the Night Strip."""
        if widget in skip:
            return
        widget.bind("<ButtonPress-1>", lambda e, tt=t: self._row_drag_press(e, tt), add="+")
        widget.bind("<B1-Motion>", self._row_drag_motion, add="+")
        widget.bind("<ButtonRelease-1>", self._row_drag_release, add="+")
        for c in widget.winfo_children():
            self._bind_row_drag(c, t, skip)

    def _row_drag_press(self, event, t):
        self._row_drag = {"t": t, "x": event.x_root, "y": event.y_root, "on": False,
                          "drop": None}

    def _row_drag_motion(self, event):
        d = getattr(self, "_row_drag", None)
        if d is None:
            return
        if not d["on"]:
            if abs(event.x_root - d["x"]) + abs(event.y_root - d["y"]) < 8:
                return
            self._row_drag_begin(d)
        self._row_drag_update(d, event)

    def _row_drag_begin(self, d):
        """The press became a drag: float a chip and work out the window."""
        d["on"] = True
        # The active rig has no lane yet: offer a "＋ New lane" row to drop on
        scope, cam = self.scope_choice.get(), self.camera_choice.get()
        key = (scope, cam, round(self._red_float(self.reduction_factor.get()), 3))
        if scope and cam and not any(self._lane_key(e) == key for e in self._plan_entries):
            lr = self._lane_rig(key)
            self._gantt_newlane = {"key": key, "label": lr["label"], "saved": lr["saved"]}
        self._draw_queue_gantt()             # new-lane row / note room
        t = d["t"]
        ax = self._gantt_axis()
        d["ax"] = ax if isinstance(ax, dict) else None
        d["ws"], d["we"] = self._target_window_h(t, ax) if d["ax"] else (None, None)
        sc = (getattr(self, "_grid_last_scores", {}) or {}).get(t["id"])
        nm = self.night_mode
        txt = f"{t['id']}" + (f" · {sc[0]}" if sc else "")
        if d["ws"] is None:
            txt += " · not up in the dark tonight"
        chip = tk.Label(self.root, text=txt, font=("Helvetica", 10, "bold"),
                        bg="#1a0000" if nm else "#13202f", fg="#cc0000" if nm else "#e6edf5",
                        padx=10, pady=4, highlightthickness=1,
                        highlightbackground="#661111" if nm else "#38bdf8")
        d["chip"] = chip
        self.root.config(cursor="fleur")

    def _row_drag_update(self, d, event):
        chip = d["chip"]
        chip.place(x=event.x_root - self.root.winfo_rootx() + 14,
                   y=event.y_root - self.root.winfo_rooty() + 10)
        chip.lift()
        d["drop"] = None
        cv = getattr(self, "queue_gantt", None)
        over = cv is not None and self.root.winfo_containing(event.x_root, event.y_root) is cv
        self._drop_overlay_clear()
        if not over or d["ax"] is None or not getattr(self, "_gantt_lane_rects", None):
            return
        cx, cy = event.x_root - cv.winfo_rootx(), event.y_root - cv.winfo_rooty()
        lane_hit = next((r for r in self._gantt_lane_rects if r[1] <= cy <= r[2]), None)
        if lane_hit is None:
            return
        lane, ly0, ly1, busy = lane_hit
        chip.place_forget()          # over a lane the ghost block names the target
        P = self._gantt_palette()
        if self._gantt_preview is not None:
            self._drop_note(cx, ly1, "Apply or Cancel the preview first", P, bad=True)
            return
        if d["ws"] is None:
            self._drop_note(cx, ly1, f"{d['t']['id']} isn't up in the dark tonight", P, bad=True)
            return
        ax0, rng, pw = self._gantt_ax_start, self._gantt_ax_range, self._gantt_pw
        LW = self._G_LW
        to_x = lambda h: LW + (h - ax0) / rng * pw
        cursor_h = ax0 + (cx - LW) / pw * rng
        rig = self._lane_rig(lane)
        default_h = self._get_default_alloc_hrs()
        free = bool(event.state & 0x0001)                        # Shift
        res = plan_drop(cursor_h, d["ws"], d["we"], busy, default_h, free=free)
        # window line + glowing gaps
        cv.create_line(to_x(d["ws"]), ly0 + 3, to_x(d["we"]), ly0 + 3, fill=P["warn"],
                       width=3, tags="dropghost")
        if not free:
            for a, b in _free_gaps([(max(a, d["ws"]), min(b, d["we"])) for a, b in busy
                                    if b > d["ws"] and a < d["we"]], d["ws"], d["we"]):
                if b - a >= DROP_MIN_GAP_H:
                    self._g_rrect(to_x(a) + 1, ly0 + 6, to_x(b) - 1, ly1 - 4, 6, fill=P["ok_bg"],
                                  outline=P["ok"], dash=(3, 3), tags="dropghost")
        if res is None:
            self._drop_note(cx, ly1, f"No free time in {d['t']['id']}'s window on this lane"
                                     " — hold Shift to overlap", P, bad=True)
            return
        st, du = res["start"], res["dur"]
        bad = res["overlap"]
        col = P["red"] if bad else P["accent"]
        self._g_rrect(to_x(st), ly0 + 8, to_x(st + du), ly1 - 6, 7, fill="", outline=col,
                      width=2, dash=(5, 3), tags="dropghost")
        cv.create_text(to_x(st) + 7, ly0 + 12, anchor="nw", fill=col, tags="dropghost",
                       font=("Helvetica", 9, "bold"),
                       text=f"{d['t']['id']}  {_fmt_hm(st)}–{_fmt_hm(st + du)} · {du:.1f}h")
        if bad:
            note = "overlaps a booked block"
        elif res["short"]:
            note = f"fills the {du:.1f}h gap · ⇧ drag keeps {default_h:.1f}h"
        else:
            note = f"{du:.1f}h"
        nl = getattr(self, "_gantt_newlane", None)
        where = (f"new {rig['label']} lane" if nl is not None and nl["key"] == lane
                 else rig["label"])
        self._drop_note(to_x(st), ly1, f"→ {where} · {note}", P, bad=bad)
        d["drop"] = (rig, st, du)

    def _drop_note(self, x, y, text, P, bad=False):
        cv = self.queue_gantt
        item = cv.create_text(x + 8, y + 4, anchor="nw", text=text, tags="dropghost",
                              fill=P["red_ink"] if bad else P["text"], font=("Helvetica", 8))
        x0, y0, x1, y1 = cv.bbox(item)
        r = cv.create_rectangle(x0 - 5, y0 - 2, x1 + 5, y1 + 2, tags="dropghost",
                                fill=P["red_bg"] if bad else P["btn"],
                                outline=P["red_edge"] if bad else P["accent"])
        cv.tag_raise(item, r)

    def _drop_overlay_clear(self):
        cv = getattr(self, "queue_gantt", None)
        if cv is not None:
            cv.delete("dropghost")

    def _row_drag_release(self, event):
        d = getattr(self, "_row_drag", None)
        self._row_drag = None
        if d is None or not d["on"]:
            return
        try:
            d["chip"].destroy()
        except tk.TclError:
            pass
        self.root.config(cursor="")
        self._drop_overlay_clear()
        # Drop only where the pointer is now — let go anywhere off the
        # Night Strip and nothing is added.
        cv = getattr(self, "queue_gantt", None)
        here = None
        try:
            here = self.root.winfo_containing(event.x_root, event.y_root)
        except (tk.TclError, AttributeError):
            pass
        self._gantt_newlane = None
        if d.get("drop") and cv is not None and here is cv:
            rig, st, du = d["drop"]
            if not self._plan_add_on_lane(d["t"], rig, st, du):
                self._draw_queue_gantt()
        else:
            self._draw_queue_gantt()            # back to its normal height, no new-lane row

    # ── Gantt drag interactions ───────────────────────────────────────────────

    def _gantt_hit(self, x, y):
        """Return (group_idx, start_h) if (x, y) is on a draggable block."""
        for y_top, y_bot, group_idx, bar_x1, bar_x2, start_h_norm in self._gantt_row_info:
            if y_top <= y <= y_bot and bar_x1 - 6 <= x <= bar_x2 + 6:
                return group_idx, start_h_norm
        return None, None

    def _gantt_button_at(self, x, y):
        cv = self.queue_gantt
        for item in reversed(cv.find_overlapping(x, y, x, y)):
            for tag in cv.gettags(item):
                if tag.startswith("btn:") and len(tag) > 4:
                    return tag[4:]
        return None

    def _gantt_press(self, event):
        """Click a toolbar/tray button, or begin dragging a block."""
        action = self._gantt_button_at(event.x, event.y)
        if action:
            self._gantt_button(action)
            return
        if self._gantt_preview is not None:
            return
        idx, start_h = self._gantt_hit(event.x, event.y)
        if idx is not None:
            # select the block (the Inspector follows on release)
            g = self._gantt_groups[idx]
            if g.get("member_idxs"):
                self._plan_card_selected = g["member_idxs"][0]
            self._gantt_drag_idx      = idx
            self._gantt_drag_x0       = event.x
            self._gantt_drag_start_h0 = start_h
            self._gantt_press_snap    = [dict(e) for e in self._plan_entries]
            # hold every block's sub-row still while dragging
            self._gantt_frozen_rows = self._gantt_current_rows()

    def _gantt_current_rows(self):
        """Sub-row of every block as currently laid out."""
        ax = self._gantt_axis()
        if not isinstance(ax, dict):
            return {}
        groups, lanes = self._gantt_collect(ax)
        out = {}
        for gis in lanes.values():
            spans = [(gi, groups[gi]["start_h"], groups[gi]["start_h"] + groups[gi]["dur"])
                     for gi in gis if groups[gi]["ws"] is not None]
            out.update(lane_rows(spans)[0])
        return out

    def _gantt_drag(self, event):
        """Move the dragged block — every filter row of that target on that
        rig together — keeping it inside the target's window."""
        if self._gantt_drag_idx is None or not self._gantt_pw:
            return
        dh    = (event.x - self._gantt_drag_x0) / self._gantt_pw * self._gantt_ax_range
        groups = getattr(self, "_gantt_groups", [])
        idx = self._gantt_drag_idx
        if idx >= len(groups):
            return
        g = groups[idx]
        lo, hi = self._gantt_drag_bounds.get(idx, (g["ws"], g["we"]))
        new_h = max(lo, min(hi - g["dur"], self._gantt_drag_start_h0 + dh))
        new_h = max(new_h, lo)              # longer than its window: pin to the start
        new_start = _fmt_hm(new_h)
        for member_idx in g.get("member_idxs", []):
            if member_idx < len(self._plan_entries):
                self._plan_entries[member_idx]["start_time"] = new_start
        self._draw_queue_gantt()

    def _gantt_release(self, event):
        """End a block drag: record it for Undo, re-stack the lanes."""
        if self._gantt_drag_idx is not None:
            snap = self._gantt_press_snap
            if snap is not None and [e.get("start_time") for e in snap] != \
                    [e.get("start_time") for e in self._plan_entries]:
                self._sort_plan_by_start()  # the cards follow the new schedule
                self._gantt_push_undo(snap)
            self._gantt_drag_idx      = None
            self._gantt_drag_x0       = None
            self._gantt_drag_start_h0 = None
            self._gantt_press_snap    = None
            self._gantt_frozen_rows   = None
            # Plan cards show start_time too — refresh once, on release,
            # rather than on every drag motion tick.
            self._refresh_plan_tree()

    def _gantt_motion(self, event):
        """Hand cursor on buttons, move cursor on draggable blocks."""
        act = self._gantt_button_at(event.x, event.y)
        self._gap_tip_show(int(act[5:]) if act and act.startswith("pick:") else None, event)
        if not act and self._cloud_hover(event):
            return
        if act and act.startswith("rmblock:"):
            gi = int(act[8:])
            groups = getattr(self, "_gantt_groups", [])
            item = getattr(self, "_gantt_hover_item", None)
            if item is not None and 0 <= gi < len(groups):
                self._gantt_hover_gi = None
                self.queue_gantt.delete("legend")
                self.queue_gantt.itemconfig(
                    item, fill=self._gantt_palette()["red_ink"],
                    text=f"Remove {groups[gi]['target_id']} from tonight · Undo puts it back")
        if act:
            self.queue_gantt.config(cursor="hand2")
            return
        idx, _ = self._gantt_hit(event.x, event.y)
        self.queue_gantt.config(cursor="fleur" if idx is not None else "")
        self._gantt_set_hover(idx)

    def _gantt_set_hover(self, idx):
        """Swap the toolbar legend for the hovered block's details."""
        if idx == getattr(self, "_gantt_hover_gi", None):
            return
        self._gantt_hover_gi = idx
        cv, item = self.queue_gantt, getattr(self, "_gantt_hover_item", None)
        if item is None:
            return
        P = self._gantt_palette()
        if idx is None or idx >= len(getattr(self, "_gantt_groups", [])):
            cv.itemconfig(item, text="")
            cw = cv.winfo_width()
            self._gantt_legend(cw - self._G_RM, cv.coords(item)[1], P)
        else:
            cv.delete("legend")
            cv.itemconfig(item, text=self._gantt_hover_text(idx), fill=P["text"])

    # ═══════════════════════════════════════════════════════════════════
    # SEARCH SUGGESTIONS — floating auto-complete popup
    # ═══════════════════════════════════════════════════════════════════

    def _update_floating_suggestions(self, entry=None, on_select=None):
        """Build and show/hide the floating suggestion popup below the search entry.

        Respects self.catalog_filter — targets whose `catalogs` set has no
        overlap with the user's enabled catalogs are excluded from results.

        When ``entry`` is the Plan tab's search box, also respects that
        tab's own Type dropdown (``self._grid_type_var`` — Galaxy, Nebula,
        etc.), so the suggestion popup matches what the browsing grid below
        it would show for the same object type. That dropdown has no
        meaning for the other search entries this popup is reused for (the
        Explore tab's search), so it's only
        applied for the Plan tab's own box.

        ``entry`` / ``on_select`` name the search box and its select
        handler (the Plan and Explore tabs each pass their own); both are
        required.
        """
        if entry is None:
            return
        typed = entry.get().upper().replace(" ", "")
        if not typed:
            self._hide_suggestions()
            return
        if typed.startswith('M') and typed[1:].isdigit():
            typed = f"M{int(typed[1:])}"

        enabled = {c for c, on in self.catalog_filter.items() if on}

        grid_obj_type = None
        if entry is getattr(self, "plan_search", None) and hasattr(self, "_grid_type_var"):
            grid_obj_type = self._grid_type_var.get()
            if grid_obj_type == "All Types":
                grid_obj_type = None

        matches = []
        for name in self.searchable_names:
            if typed in name.upper().replace(" ", ""):
                clean = name.upper().replace(" ", "")
                lkp = f"M{int(clean[1:])}" if clean.startswith('M') and clean[1:].isdigit() else clean
                t = self.targets.get(lkp) or self.common_names_map.get(lkp)
                if t and t not in [m[1] for m in matches]:
                    # Catalog filter: include only when the target's catalog
                    # tags have at least one entry in the user's enabled set.
                    # No "rides along" exception — if the user unchecks
                    # everything except Messier, only Messier entries show.
                    t_cats = t.get("catalogs") or {"Other"}
                    if not (t_cats & enabled):
                        continue
                    # Plan tab's Type dropdown, when set to something other
                    # than "All Types" — same field the grid itself filters on.
                    if grid_obj_type and t.get("obj_type") != grid_obj_type:
                        continue
                    display = f"{t['id']}  —  {t['common'].split(';')[0].strip()}" if t['common'] else t['id']
                    matches.append((display, t))
            if len(matches) >= 12:
                break

        if not matches:
            self._hide_suggestions()
            return

        self._show_suggestion_popup(matches, entry=entry, on_select=on_select)

    def _show_suggestion_popup(self, matches, entry=None, on_select=None):
        """Show or update the floating suggestion Toplevel below ``entry``
        (required, with ``on_select``)."""
        if entry is None or on_select is None:
            return
        # Destroy old popup if it exists
        if self._suggestion_popup and self._suggestion_popup.winfo_exists():
            self._suggestion_popup.destroy()

        popup = tk.Toplevel(self.root)
        popup.wm_overrideredirect(True)
        popup.wm_attributes("-topmost", True)
        self._suggestion_popup = popup

        # Position below the search entry
        entry.update_idletasks()
        x = entry.winfo_rootx()
        y = entry.winfo_rooty() + entry.winfo_height()
        # Extra width: ~80px for type badge + magnitude, plus ~100px for the
        # catalog badges that can appear (Messier/Caldwell/NGC/IC/Sharpless)
        w = entry.winfo_width() + 180

        popup.wm_geometry(f"{w}x{min(len(matches) * 28 + 4, 340)}+{x}+{y}")
        popup.configure(bg="#1e2d3e")

        container = tk.Frame(popup, bg="#1e2d3e", highlightthickness=1,
                              highlightbackground="#2e4a63")
        container.pack(fill="both", expand=True)

        # Per-catalog badge colors (fg / bg pairs). Picked to read well on
        # the dark popup chrome and to be distinct from the type badge palette.
        CATALOG_COLORS = {
            "NGC":      ("#aed0ed", "#1d4972"),
            "IC":       ("#9fd8c7", "#1d6258"),
            "Messier":  ("#fad29a", "#8a5a18"),
            "Caldwell": ("#d6c5ef", "#5d3b8a"),
            "Sharpless":("#efb6a0", "#8c4528"),
        }
        # Show badges in a stable order so multi-catalog targets read consistently
        # (e.g. M31 always shows M then NGC; never NGC then M one row, M then NGC the next).
        CATALOG_ORDER = ["Messier", "Caldwell", "NGC", "IC", "Sharpless"]
        # Short labels for the badges (saves horizontal space in the popup)
        CATALOG_LABELS = {
            "NGC": "NGC", "IC": "IC", "Messier": "M",
            "Caldwell": "C", "Sharpless": "Sh2",
        }

        for i, (display, t) in enumerate(matches):
            bg = "#263545" if i == 0 else "#1e2d3e"
            row = tk.Frame(container, bg=bg, cursor="hand2")
            row.pack(fill="x", padx=2, pady=1)

            # Target name and common name
            name_lbl = tk.Label(row, text=display, bg=bg,
                                 fg="#ffffff" if i == 0 else "#cccccc",
                                 font=("Helvetica", 11), anchor="w")
            name_lbl.pack(side="left", padx=(8, 4), pady=3)

            # Magnitude
            mag_str = ""
            if t.get("v_mag") is not None:
                mag_str = f"{t['v_mag']:.1f}"
            if mag_str:
                mag_lbl = tk.Label(row, text=mag_str, bg=bg, fg="#556677",
                                    font=("Helvetica", 9))
                mag_lbl.pack(side="right", padx=(0, 8))

            # Type badge
            obj_type = t.get("obj_type", "Other")
            # Same color as the type chip on the grid rows (_TYPE_CHIP).
            badge_color = self._TYPE_CHIP.get(obj_type, self._TYPE_CHIP_DEFAULT)[1]
            badge_bg = "#2a3520" if "Nebula" in obj_type else (
                "#1e2a3a" if obj_type == "Galaxy" else "#2a2035" if "Cluster" in obj_type else "#222830")
            type_lbl = tk.Label(row, text=obj_type, bg=badge_bg, fg=badge_color,
                                 font=("Helvetica", 8), padx=6, pady=1)
            type_lbl.pack(side="right", padx=(0, 4))

            # Catalog badges (small, between name and type badge).
            # Pack right-to-left so they appear in CATALOG_ORDER reading
            # left-to-right against the type badge.
            cats = t.get("catalogs") or set()
            cat_widgets = []
            for cat in reversed(CATALOG_ORDER):
                if cat in cats:
                    fg, bgc = CATALOG_COLORS[cat]
                    cat_lbl = tk.Label(row, text=CATALOG_LABELS[cat],
                                        bg=bgc, fg=fg,
                                        font=("Helvetica", 8, "bold"),
                                        padx=4, pady=1)
                    cat_lbl.pack(side="right", padx=(0, 3))
                    cat_widgets.append(cat_lbl)

            # Click binding — bind to all sub-widgets
            target_id = t['id']
            for widget in (row, name_lbl, type_lbl, *cat_widgets):
                widget.bind("<Button-1>", lambda e, tid=target_id: on_select(tid))
            if mag_str:
                mag_lbl.bind("<Button-1>", lambda e, tid=target_id: on_select(tid))

    def _hide_suggestions(self):
        """Destroy the floating suggestion popup if it exists."""
        if self._suggestion_popup and self._suggestion_popup.winfo_exists():
            self._suggestion_popup.destroy()
        self._suggestion_popup = None

    # ─────────────────────────────────────────────────────────────────────
    # CATALOG FILTER — state + persistence only. The checkbox UI itself now
    # lives inside the Plan tab's consolidated "⚙ Filters" popover (see
    # _show_unified_filters_popup) rather than a standalone popup.
    # ─────────────────────────────────────────────────────────────────────
    def _on_catalog_filter_change(self, catalog):
        """User toggled a catalog checkbox — persist + re-run suggestions."""
        if hasattr(self, "_catalog_filter_vars") and catalog in self._catalog_filter_vars:
            self.catalog_filter[catalog] = self._catalog_filter_vars[catalog].get()
        # Persist to settings so the choice survives restart
        self.data.setdefault("settings", {})["catalog_filter"] = dict(self.catalog_filter)
        try:
            self.save_data()
        except Exception:
            pass
        # Refresh button label and whichever search box has a live suggestion
        # popup open right now.
        self._update_unified_filters_btn_label()
        if hasattr(self, "explore_search") and self.explore_search.get().strip():
            self._update_floating_suggestions(entry=self.explore_search,
                                               on_select=self._explore_select_suggestion)
        if hasattr(self, "plan_search") and self.plan_search.get().strip():
            self._update_floating_suggestions(entry=self.plan_search,
                                               on_select=self._plan_select_suggestion)
        self._refresh_visible_grid()

    def _set_all_catalog_filters(self, value):
        """Set every catalog filter to value (True for All, False for None).

        Backs the "All" / "None" mini-buttons in the filter popup's
        Catalogs section. Updates both the live BooleanVars (so the
        checkboxes redraw) and self.catalog_filter, then runs the same
        persist + refresh path as a single-checkbox toggle.
        """
        for cat in self.catalog_filter:
            self.catalog_filter[cat] = value
        # Sync the visible BooleanVars if the popup is currently shown
        if hasattr(self, "_catalog_filter_vars"):
            for var in self._catalog_filter_vars.values():
                var.set(value)
        # Persist + UI refresh — same code path as _on_catalog_filter_change
        self.data.setdefault("settings", {})["catalog_filter"] = dict(self.catalog_filter)
        try:
            self.save_data()
        except Exception:
            pass
        self._update_unified_filters_btn_label()
        if hasattr(self, "explore_search") and self.explore_search.get().strip():
            self._update_floating_suggestions(entry=self.explore_search,
                                               on_select=self._explore_select_suggestion)
        if hasattr(self, "plan_search") and self.plan_search.get().strip():
            self._update_floating_suggestions(entry=self.plan_search,
                                               on_select=self._plan_select_suggestion)
        self._refresh_visible_grid()

    def _bind_link_hover(self, label_widget,
                          normal="#6a8aa8", hover="#cbd9e5"):
        """Wire Enter/Leave to brighten a Label that's acting as a link.

        Used by the All/None mini-buttons in the catalog filter popup.
        Two-color flip — same `add="+"` discipline as ToolTip so it
        coexists with any other bindings on the label.
        """
        label_widget.bind("<Enter>",
                          lambda e: label_widget.config(fg=hover), add="+")
        label_widget.bind("<Leave>",
                          lambda e: label_widget.config(fg=normal), add="+")

    def _count_targets_by_catalog(self):
        """Return a dict of catalog → unique-target count.

        Walks self.targets (deduped by id) and tallies by `catalogs` tag.
        Skips OpenNGC letter-suffixed sub-components (NGC0247A/B/C/D, which
        are sub-knots of NGC 247) so the displayed count matches the
        canonical catalog sizes astronomers expect — e.g. 109 Caldwell,
        not 122 (the +13 are all sub-components of objects already counted).

        Used both by the filter popup row counts and by the settings panel
        per-catalog status breakdown.
        """
        counts = {"NGC": 0, "IC": 0, "Messier": 0,
                  "Caldwell": 0, "Sharpless": 0, "Other": 0}
        seen = set()
        for t in self.targets.values():
            tid = t.get("id")
            if not tid or tid in seen:
                continue
            seen.add(tid)
            # OpenNGC sub-component names end with one or more letters
            # following digits (e.g. NGC0247A). The primary object is
            # already counted; skip the variants.
            if re.search(r'\d+[A-Z]+$', tid):
                continue
            for cat in (t.get("catalogs") or {"Other"}):
                if cat in counts:
                    counts[cat] += 1
        return counts

    # ═══════════════════════════════════════════════════════════════════
    # EQUIPMENT MANAGEMENT — add / edit / delete cameras & scopes
    # ═══════════════════════════════════════════════════════════════════

    def on_camera_select(self, event):
        """Double-click handler: populate the camera form from the selected inventory row."""
        sel = self.cam_tree.selection()
        if not sel:
            return
        n = self.cam_tree.item(sel[0], "values")[0]
        self._editing_camera = n
        c = self.data["cameras"].get(n, {})
        for f, v in zip(
            ["Name:", "Pixel Size (μm):", "Read Noise (e-):", "QE (0-1):",
             "Sensor Width (mm):", "Sensor Height (mm):"],
            [n, c.get("pixel_size"), c.get("read_noise"), c.get("qe"),
             c.get("sensor_w"), c.get("sensor_h")],
        ):
            self.cam_entries[f].delete(0, tk.END)
            self.cam_entries[f].insert(0, str(v))
        self.is_color.set(c.get("is_color", True))

    def on_scope_select(self, event):
        """Double-click handler: populate the scope form from the selected inventory row."""
        sel = self.scope_tree.selection()
        if not sel:
            return
        n = self.scope_tree.item(sel[0], "values")[0]
        self._editing_scope = n
        s = self.data["scopes"].get(n, {})
        for f, v in zip(
            ["Name:", "Aperture (mm):", "Native Focal Length (mm):"],
            [n, s.get("aperture"), s.get("native_fl")],
        ):
            self.scope_entries[f].delete(0, tk.END)
            self.scope_entries[f].insert(0, str(v))

    @staticmethod
    def _form_number(entries, label):
        """Read a numeric equipment-form field or raise ValueError naming it."""
        try:
            return float(entries[label].get().strip())
        except ValueError:
            raise ValueError(f"'{label.rstrip(':')}' must be a number.") from None

    def add_camera(self):
        """Validate the camera form, save to the gear JSON, and refresh the inventory.

        Double-clicking a camera loads it into the form; saving under a new
        name then renames it (or saves a copy) — see _commit_gear_record."""
        e = self.cam_entries
        try:
            n = e["Name:"].get().strip()
            if not n:
                raise ValueError("Please enter a camera name.")
            ps = self._form_number(e, "Pixel Size (μm):")
            sw = self._form_number(e, "Sensor Width (mm):")
            sh = self._form_number(e, "Sensor Height (mm):")
            rn = self._form_number(e, "Read Noise (e-):")
            qe = self._form_number(e, "QE (0-1):")
            if ps <= 0 or sw <= 0 or sh <= 0:
                raise ValueError("Pixel size and sensor size must be greater than zero.")
            if rn < 0:
                raise ValueError("Read noise can't be negative.")
            if not 0 < qe <= 1:
                raise ValueError("QE must be between 0 and 1 (for example 0.80).")
        except ValueError as err:
            messagebox.showerror("Check camera details", str(err))
            return
        px_w = int((sw * 1000) / ps)
        px_h = int((sh * 1000) / ps)
        record = {
            "pixel_size": ps, "read_noise": rn, "qe": qe,
            "sensor_w": sw, "sensor_h": sh,
            "px_w": px_w, "px_h": px_h, "mp": round(px_w * px_h / 1_000_000, 1),
            "is_color": self.is_color.get(),
        }
        if not self._commit_gear_record("cameras", "camera", n, record,
                                        getattr(self, "_editing_camera", None)):
            return
        self._editing_camera = None
        # Clear form so the user can add another camera without manually
        # wiping fields.  To edit an existing camera, double-click it in
        # the inventory table — that re-populates the form.
        for entry in e.values():
            entry.delete(0, tk.END)
        self.is_color.set(True)
        e["Name:"].focus_set()

    def add_scope(self):
        """Validate the scope form, save to the gear JSON, and refresh the inventory."""
        e = self.scope_entries
        try:
            n = e["Name:"].get().strip()
            if not n:
                raise ValueError("Please enter a telescope name.")
            fl = self._form_number(e, "Native Focal Length (mm):")
            ap = self._form_number(e, "Aperture (mm):")
            if fl <= 0 or ap <= 0:
                raise ValueError("Focal length and aperture must be greater than zero.")
        except ValueError as err:
            messagebox.showerror("Check telescope details", str(err))
            return
        record = {"aperture": ap, "native_fl": fl, "native_f_ratio": fl / ap}
        if not self._commit_gear_record("scopes", "scope", n, record,
                                        getattr(self, "_editing_scope", None)):
            return
        self._editing_scope = None
        # Clear form so the user can add another scope without manually
        # wiping fields.  To edit an existing scope, double-click it in
        # the inventory table — that re-populates the form.
        for entry in e.values():
            entry.delete(0, tk.END)
        e["Name:"].focus_set()

    # kind → (key in saved rigs, key in plan rows / last session, live vars)
    _GEAR_REF_KEYS = {
        "scope":  ("scope",  "scope",       ("scope_choice", "explore_scope_var")),
        "camera": ("camera", "camera",      ("camera_choice", "explore_camera_var")),
        "filter": ("filter", "filter_mode", ("filter_mode", "explore_filter_var")),
    }

    def _rename_gear_refs(self, kind, old, new):
        """Point every saved reference to scope/camera/Filter Set ``old`` at
        ``new``: saved rigs, tonight's plan rows, the last session, and the
        live selections in the Plan drawer and Explore. Returns the number
        of rigs + plan rows changed."""
        rig_key, entry_key, var_names = self._GEAR_REF_KEYS[kind]
        changed = 0
        for rig in self.data.get("settings", {}).get("rigs", []):
            if rig.get(rig_key) == old:
                rig[rig_key] = new
                changed += 1
        for e in self._plan_entries:
            if e.get(entry_key) == old:
                e[entry_key] = new
                changed += 1
        sess = self.data.get("session")
        if isinstance(sess, dict) and sess.get(entry_key) == old:
            sess[entry_key] = new
        for vn in var_names:
            var = getattr(self, vn, None)
            try:
                if var is not None and var.get() == old:
                    var.set(new)
            except tk.TclError:
                pass
        return changed

    def _gear_usage(self, kind, name):
        """Return (n_rigs, n_plan_rows) that reference scope/camera ``name``."""
        rig_key, entry_key, _ = self._GEAR_REF_KEYS[kind]
        n_rigs = sum(1 for r in self.data.get("settings", {}).get("rigs", [])
                     if r.get(rig_key) == name)
        n_rows = sum(1 for e in self._plan_entries if e.get(entry_key) == name)
        return n_rigs, n_rows

    def _commit_gear_record(self, category, kind, new_name, record, editing):
        """Save an equipment record from the form, handling renames.

        ``editing`` is the name that was double-clicked into the form (or
        None). Typing a different name then asks whether to rename that
        record (updating rigs and plan rows) or save a new one. Names match
        ignoring case and extra spaces (see _name_key). Returns True when
        something was saved."""
        store = self.data.setdefault(category, {})
        renamed = False
        match = _find_name_key(store, new_name)   # existing record with this name
        if editing and editing in store and editing != new_name:
            if match is not None and match != editing:
                messagebox.showerror(
                    "Name in use",
                    f"A {kind} named '{match}' already exists — choose another name.")
                return False
            if match == editing:
                # Only the capitalization/spacing changed — same record, renamed.
                del store[editing]
                self._rename_gear_refs(kind, editing, new_name)
                store[new_name] = record
                self.save_data()
                self._refresh_plan_tree()
                return True
            choice = messagebox.askyesnocancel(
                f"Rename {kind}?",
                f"Rename '{editing}' to '{new_name}'?\n\n"
                f"Yes — rename it; rigs and plan rows that use it are updated.\n"
                f"No — keep '{editing}' and save '{new_name}' as a new {kind}.")
            if choice is None:
                return False
            if choice:
                del store[editing]
                self._rename_gear_refs(kind, editing, new_name)
                renamed = True
        elif match is not None and match != editing:
            if not messagebox.askyesno(
                    f"Replace {kind}?",
                    f"A {kind} named '{match}' already exists.\n\nReplace its settings?"):
                return False
            new_name = match      # keep the existing record's name
        store[new_name] = record
        self.save_data()
        if renamed:
            self._refresh_plan_tree()
        return True

    def delete_item(self, category, tree):
        """Delete the selected equipment item after confirmation."""
        sel = tree.selection()
        if not sel:
            return
        name = tree.item(sel[0], "values")[0]
        kind = "camera" if category == "cameras" else "scope"
        n_rigs, n_rows = self._gear_usage(kind, name)
        used = []
        if n_rigs:
            used.append(f"{n_rigs} saved rig{'s' if n_rigs != 1 else ''}")
        if n_rows:
            used.append(f"{n_rows} row{'s' if n_rows != 1 else ''} in tonight's plan")
        warn = (f"\n\nIt is used by {' and '.join(used)}, which will no longer "
                f"find it.") if used else ""
        if messagebox.askyesno("Confirm Delete", f"Delete '{name}'?{warn}"):
            if name in self.data[category]:
                del self.data[category][name]
                self.save_data()

    def refresh_inventory_tables(self):
        """Repopulate the camera and scope Treeview widgets from the gear JSON."""
        for t in [self.cam_tree, self.scope_tree]:
            for i in t.get_children():
                t.delete(i)
        for n in sorted(self.data["cameras"].keys()):
            v = self.data["cameras"][n]
            res_str = f"{v.get('px_w', '?')}x{v.get('px_h', '?')} ({v.get('mp', '?')}MP)"
            self.cam_tree.insert("", "end", values=(n, v["pixel_size"], f"{v['sensor_w']}x{v['sensor_h']}", res_str, "Color" if v["is_color"] else "Mono"))
        for n in sorted(self.data["scopes"].keys()):
            v = self.data["scopes"][n]
            self.scope_tree.insert("", "end", values=(n, v.get("aperture", 0), v.get("native_fl", 0), f"f/{v.get('native_f_ratio', 0):.1f}"))
        # Rig Library panel's ★ marker can go stale if the active rig changed
        # via the Plan tab's equipment drawer/chip (which updates the chip
        # label but not this panel) — resync it whenever this tab redraws.
        if hasattr(self, "_equip_rig_refresh"):
            self._equip_rig_refresh(preserve_name=self.data.get("settings", {}).get("active_rig", ""))
        # Filter Library panel — same resync-on-redraw reasoning as the Rig
        # Library line above (e.g. a NINA import can add filters while this
        # tab isn't the active one).
        if hasattr(self, "_equip_filter_refresh"):
            self._equip_filter_refresh()

    def refresh_dropdowns(self):
        """Repopulate the scope/camera/filter Combobox values and restore last-session choices."""
        self._scope_names  = sorted(self.data["scopes"].keys())
        self._camera_names = sorted(self.data["cameras"].keys())

        # Equipment drawer (Phase 3) has its own scope/camera comboboxes
        # bound to the same StringVars — keep their option lists in sync
        # too, same pattern as the Explore tab dropdowns just below.
        if getattr(self, "_drawer_scope_dd", None) is not None and self._drawer_scope_dd.winfo_exists():
            self._drawer_scope_dd['values'] = self._scope_names
        if getattr(self, "_drawer_camera_dd", None) is not None and self._drawer_camera_dd.winfo_exists():
            self._drawer_camera_dd['values'] = self._camera_names

        # Explore tab shares the same inventory — keep its dropdowns in sync
        # and seed sensible defaults from the last session when unset.
        if hasattr(self, "explore_scope_dropdown"):
            self.explore_scope_dropdown['values'] = self._scope_names
            self.explore_camera_dropdown['values'] = self._camera_names
            _sess = self.data.get("session", {})
            if (not self.explore_scope_var.get()
                    or self.explore_scope_var.get() not in self.data["scopes"]):
                if _sess.get("scope") in self.data["scopes"]:
                    self.explore_scope_var.set(_sess["scope"])
                else:
                    self.explore_scope_var.set("")
            if (not self.explore_camera_var.get()
                    or self.explore_camera_var.get() not in self.data["cameras"]):
                if _sess.get("camera") in self.data["cameras"]:
                    self.explore_camera_var.set(_sess["camera"])
                else:
                    self.explore_camera_var.set("")

        # Rebuild filter dropdown from the Filter Library (self.data["filter_sets"])
        # — Mono Lum plus every user-managed Filter Set name.
        _filter_choices = self._filter_mode_choices()
        self._filter_choices = _filter_choices
        if hasattr(self, "explore_filter_dropdown"):
            self.explore_filter_dropdown["values"] = _filter_choices
        # The drawer's filter combo previously missed this resync, so a
        # filter set added while the drawer was open didn't appear in it.
        if getattr(self, "_drawer_filter_dd", None) is not None and self._drawer_filter_dd.winfo_exists():
            self._drawer_filter_dd["values"] = _filter_choices
        # Equipment tab's inline Filter Library panel mirrors the same data
        if hasattr(self, "_equip_filter_refresh"):
            self._equip_filter_refresh()

        # Restore equipment chips -- ONCE, on the first call at startup.
        #
        # Two sources exist: the named "active rig" (settings.active_rig,
        # kept up to date whenever a saved rig is picked from the rig
        # dropdown) and a per-field "session" snapshot written each time the
        # Frame dialog's analysis runs (or Bortle changes). The session only
        # reflects the rig last used to FRAME something, not a rig picked
        # since — so it's kept as the fallback for installs that predate
        # the rig-preset feature. Preferring
        # active_rig here is what makes the chips (and therefore the rig
        # dropdown's name-vs-"Custom…" indicator) agree at startup.
        #
        # refresh_dropdowns() also runs mid-session, any time equipment is
        # added or edited (via save_data()) -- restoring again there would
        # overwrite whatever rig/chips the user has active *right now* with
        # this stale snapshot, so the whole block is guarded to run only once.
        if not self._equipment_chips_restored:
            sess = self.data.get("session", {})
            active_name = self.data.get("settings", {}).get("active_rig", "")
            active_rig = self._find_rig(active_name) if active_name else None

            if active_rig and active_rig.get("scope") in self.data["scopes"]:
                self.scope_choice.set(active_rig["scope"])
            elif sess.get("scope") in self.data["scopes"]:
                self.scope_choice.set(sess["scope"])

            if active_rig and active_rig.get("camera") in self.data["cameras"]:
                self.camera_choice.set(active_rig["camera"])
            elif sess.get("camera") in self.data["cameras"]:
                self.camera_choice.set(sess["camera"])

            # Bortle isn't part of a rig anymore (it's a decoupled, global
            # "sky conditions" setting) — restore it from session state only.
            if sess.get("bortle") in BORTLE_FACTORS:
                self.bortle_choice.set(sess["bortle"])

            saved_red = (active_rig or {}).get("reduction") or sess.get("reduction")
            if saved_red:
                # Migrate old plain-numeric saves (e.g. "1.0") to the new "×" format
                if not saved_red.endswith("×"):
                    try:
                        val = float(saved_red)
                        _red_map = {0.63: "0.63×", 0.67: "0.67×", 0.70: "0.70×", 0.75: "0.75×",
                                    0.80: "0.80×", 1.0: "1.0×", 1.5: "1.5×", 2.0: "2.0×",
                                    2.5: "2.5×", 3.0: "3.0×"}
                        saved_red = _red_map.get(round(val, 2), "1.0×")
                    except ValueError:
                        saved_red = "1.0×"
                self.reduction_factor.set(saved_red)

            if sess.get("target"):
                self._set_active_target(sess["target"])

            saved_fm = (active_rig or {}).get("filter") or sess.get("filter_mode")
            if saved_fm in self._filter_choices:
                self.filter_mode.set(saved_fm)

            self._equipment_chips_restored = True

        self._refresh_rig_dropdown()
        self._refresh_plan_tree()

if __name__ == "__main__":
    # Sky-map viewer subprocess: when relaunched with --skymap-url, show the
    # interactive map in its own pywebview window (separate process so its GUI
    # loop doesn't collide with Tkinter's), then exit before any Tk starts.
    if "--skymap-url" in sys.argv:
        _run_skymap_child(sys.argv[sys.argv.index("--skymap-url") + 1])
        sys.exit(0)

    root = tk.Tk()
    app = AstroApp(root)
    root.mainloop()
