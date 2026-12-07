"""Live display for the XM125 distance readout coming from the ESP32 over USB serial.

The ESP32 (esp32_distance firmware) prints one line per reading. First token: distance in mm, or NONE.
Then key=value diagnostics: strength (dB), peaks, edge (1 = object at the start of the range, no clear peak),
temp (C), speed (m/s from change in distance, negative = toward the sensor; missing right after a gap).
The display shows meters; NONE with edge=1 is shown separately as NEAR EDGE.
Lines starting with '#' are diagnostics and are shown in the status line, not plotted.

Window:
  1. Big number: the newest reading.
  2. Beam bar: 0 to the max range (m), with a dot at the target. The grey part is below the start of the range.
  3. History: the last 30 s, to spot noise, dropouts (NONE / NEAR EDGE) and jitter; faint line = strength (dB, right axis).

Usage:
  python radar_display.py [port]                 live window (default port /dev/cu.usbserial-0001)
  python radar_display.py [port] --snapshot f.png  read for 8 s, save one picture, exit (for testing)

Close the Arduino serial monitor (or anything else using the port) first.
"""
import sys
import time
from collections import deque

import serial

START_MM, END_MM = 250, 3000          # must match the firmware's range
HISTORY_S = 30
STALE_S = 2.0                         # no line for this long: show "no data"
PORT_DEFAULT = "/dev/cu.usbserial-0001"


class Feed:
    """Reads the serial port without blocking; reconnects if the board is unplugged."""

    def __init__(self, port):
        self.port, self.ser, self.buf = port, None, b""
        self.history = deque()          # (time, mm or None, info dict)
        self.latest = None              # (time, mm or None, info dict)
        self.status = "connecting"
        self.next_try = 0.0

    def _open(self):
        s = serial.Serial()
        s.port, s.baudrate, s.timeout = self.port, 115200, 0
        s.dtr = s.rts = False           # don't hold the ESP32 in reset or boot mode
        s.open()
        self.ser, self.buf, self.status = s, b"", "connected, waiting for readings"

    def poll(self):
        now = time.time()
        if self.ser is None:
            if now < self.next_try:
                return
            try:
                self._open()
            except (serial.SerialException, OSError) as e:
                self.status, self.next_try = f"port unavailable: {e.strerror or e}", now + 1
                return
        try:
            self.buf += self.ser.read(self.ser.in_waiting or 1)
        except (serial.SerialException, OSError):
            self.ser.close()
            self.ser, self.status, self.next_try = None, "disconnected", now + 1
            return
        *lines, self.buf = self.buf.split(b"\n")      # handle every complete line waiting
        for raw in lines:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            if line.startswith("#"):
                self.status = line[1:].strip()
            else:
                first, *rest = line.split()
                info = {}
                for kv in rest:
                    k, _, v = kv.partition("=")
                    try:
                        info[k] = float(v)
                    except ValueError:
                        pass
                if first == "NONE":
                    self._add(now, None, info)
                elif first.isdigit():
                    self._add(now, int(first), info)
        while self.history and now - self.history[0][0] > HISTORY_S:
            self.history.popleft()

    def _add(self, t, mm, info):
        self.latest = (t, mm, info)
        self.history.append((t, mm, info))


def build(feed, snapshot=None):
    import matplotlib
    if snapshot:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation

    plt.rcParams.update({"font.family": "Helvetica", "font.size": 11})
    bg, fg, dim, accent, warn, edgec = "#111418", "#e8ecf0", "#7d8794", "#4fc3f7", "#ffb74d", "#ce93d8"
    fig = plt.figure(figsize=(9, 6.5), facecolor=bg)
    fig.canvas.manager.set_window_title("XM125 radar") if hasattr(fig.canvas, "manager") and fig.canvas.manager else None
    gs = fig.add_gridspec(3, 1, height_ratios=[1.3, 0.55, 2.2], hspace=0.55, left=0.08, right=0.92, top=0.95, bottom=0.09)

    ax_num = fig.add_subplot(gs[0]); ax_num.axis("off")
    big = ax_num.text(0.5, 0.55, "", ha="center", va="center", fontsize=54, fontweight="bold", color=fg)
    sub = ax_num.text(0.5, 0.02, "", ha="center", va="bottom", fontsize=11, color=dim)
    stat = ax_num.text(0.0, 1.0, "", ha="left", va="top", fontsize=9, color=dim)

    ax_bar = fig.add_subplot(gs[1], facecolor=bg)
    ax_bar.set_xlim(0, END_MM / 1000); ax_bar.set_ylim(-1, 1); ax_bar.set_yticks([])
    ax_bar.axvspan(0, START_MM / 1000, color="#2a2f36")
    ax_bar.axhline(0, color="#2e3742", lw=10, solid_capstyle="round", zorder=1)
    beam, = ax_bar.plot([0, 0], [0, 0], color=accent, lw=10, alpha=0.35, solid_capstyle="round", zorder=2)
    dot, = ax_bar.plot([], [], "o", ms=16, color=accent, zorder=3)
    ax_bar.set_xlabel("distance from sensor (m)", color=dim)

    ax_hist = fig.add_subplot(gs[2], facecolor=bg)
    ax_hist.set_xlim(-HISTORY_S, 0); ax_hist.set_ylim(0, END_MM / 1000)
    ax_hist.axhspan(0, START_MM / 1000, color="#2a2f36")
    ax_hist.set_xlabel("seconds ago", color=dim); ax_hist.set_ylabel("m", color=dim)
    ax_hist.grid(color="#262c33", lw=0.8)
    line, = ax_hist.plot([], [], color=accent, lw=1.6, marker="o", ms=2.5)
    nones, = ax_hist.plot([], [], "x", color=warn, ms=6, label="NONE (no target)")
    edges, = ax_hist.plot([], [], "^", color=edgec, ms=6, label="NEAR EDGE (at range start, no clear peak)")
    ax_hist.legend(loc="upper left", facecolor=bg, edgecolor="#2e3742", labelcolor=dim, fontsize=9)
    ax_str = ax_hist.twinx()
    ax_str.set_ylim(-30, 30); ax_str.set_ylabel("strength (dB)", color=dim)
    strength_line, = ax_str.plot([], [], color=fg, lw=1, alpha=0.3)

    for ax in (ax_bar, ax_hist, ax_str):
        ax.tick_params(colors=dim)
        for s in ax.spines.values():
            s.set_color("#2e3742")

    def update(_):
        feed.poll()
        now = time.time()
        stat.set_text(f"{feed.port}  ·  {feed.status}")
        if feed.latest is None or now - feed.latest[0] > STALE_S:
            big.set_text("no data"); big.set_color(dim)
            sub.set_text("waiting for the ESP32" if feed.latest is None else f"last reading {now - feed.latest[0]:.0f} s ago")
            dot.set_data([], []); beam.set_data([0, 0], [0, 0])
        else:
            mm, info = feed.latest[1], feed.latest[2]
            pts = [m for _, m, _i in feed.history]
            found = [m for m in pts if m is not None]
            n_edge = sum(1 for _, m, i in feed.history if m is None and i.get("edge") == 1)
            rate = len(pts) / max(1e-6, min(HISTORY_S, now - feed.history[0][0])) if len(pts) > 1 else 0
            if mm is None and info.get("edge") == 1:
                big.set_text("NEAR EDGE"); big.set_color(edgec)
                dot.set_data([START_MM / 1000], [0]); beam.set_data([0, 0], [0, 0])
                now_txt = "object at the start of the range, no clear peak"
            elif mm is None:
                big.set_text("NONE"); big.set_color(warn)
                dot.set_data([], []); beam.set_data([0, 0], [0, 0])
                now_txt = "no target"
            else:
                big.set_text(f"{mm / 1000:.2f} m"); big.set_color(fg)
                dot.set_data([mm / 1000], [0]); beam.set_data([0, mm / 1000], [0, 0])
                st, pk, sp = info.get("strength"), info.get("peaks"), info.get("speed")
                now_txt = (f"strength {st:.1f} dB" if st is not None else "strength unavailable") + \
                          (f"  ·  {int(pk)} peak{'s' if pk != 1 else ''}" if pk is not None else "") + \
                          ("  ·  speed measuring" if sp is None else
                           f"  ·  speed {sp:+.2f} m/s" + (" toward" if sp < -0.02 else " away" if sp > 0.02 else " still"))
            spread = f"  ·  spread {(max(found) - min(found)) / 1000:.3f} m" if len(found) > 1 else ""
            sub.set_text(f"{now_txt}\n{rate:.1f} readings/s  ·  last {HISTORY_S} s: {len(found)} hits, "
                         f"{n_edge} near edge, {len(pts) - len(found) - n_edge} NONE{spread}")
        xs = [t - now for t, m, _ in feed.history if m is not None]
        ys = [m / 1000 for t, m, _ in feed.history if m is not None]
        line.set_data(xs, ys)
        strength_line.set_data(xs, [i.get("strength", float("nan")) for t, m, i in feed.history if m is not None])
        nx = [t - now for t, m, i in feed.history if m is None and i.get("edge") != 1]
        nones.set_data(nx, [START_MM / 2000] * len(nx))
        ex = [t - now for t, m, i in feed.history if m is None and i.get("edge") == 1]
        edges.set_data(ex, [START_MM / 1000] * len(ex))
        return big, sub, stat, dot, beam, line, nones, edges, strength_line

    if snapshot:
        t_end = time.time() + 8
        while time.time() < t_end:
            update(None); time.sleep(0.05)
        fig.savefig(snapshot, dpi=110, facecolor=bg)
        return
    anim = FuncAnimation(fig, update, interval=50, blit=False, cache_frame_data=False)
    plt.show()
    return anim


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    snap = sys.argv[sys.argv.index("--snapshot") + 1] if "--snapshot" in sys.argv else None
    if snap in args:
        args.remove(snap)
    build(Feed(args[0] if args else PORT_DEFAULT), snapshot=snap)
