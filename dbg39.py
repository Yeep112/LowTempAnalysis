import sys, time, collections, threading
sys.argv = ["lta", "selftest", "--only", "很多筆"]
from lta.gui import app_db as D, widgets as W
why = collections.Counter(); spent = collections.Counter(); motions = []; calls = []
T = W.Tooltip
real_motion = T._note_motion
def note(event=None):
    motions.append((round(time.monotonic(), 3), getattr(event, "x_root", None), getattr(event, "y_root", None), str(getattr(event, "widget", ""))[-30:]))
    real_motion(event)
T._note_motion = staticmethod(note)
def _bg_yield(self, st):
    t0 = time.monotonic(); end = t0 + 0.8; n = 0; r = collections.Counter()
    while time.monotonic() < end and st["gen"] == self._gen and not self._dead:
        a, u = self._at_work(), time.monotonic() - T.last_user <= 0.4
        if not a and not u: break
        r[("work" if a else "") + ("+user" if u else "")] += 1
        time.sleep(0.03); n += 1
    time.sleep(0.002)
    dt = time.monotonic() - t0
    calls.append(round(dt, 3)); spent["yield"] += dt
    for k, v in r.items(): why[k] += v
D.DbMixin._bg_yield = _bg_yield
real_one = D.DbMixin._bg_one
def one(self, st, rid, full):
    t = time.monotonic()
    try: return real_one(self, st, rid, full)
    finally: spent["one"] += time.monotonic() - t; spent["n"] += 1
D.DbMixin._bg_one = one
import runpy
try:
    runpy.run_module("lta", run_name="__main__", alter_sys=False)
except SystemExit as e:
    print("exit", e.code)
print("why", dict(why)); print("spent", {k: round(v, 2) for k, v in spent.items()}); print("calls", calls[:40], len(calls))
print("motions", len(motions), motions[:6], motions[-4:]); print("distinct", len({m[1:3] for m in motions}))
import tkinter; print("tk", tkinter.TkVersion, tkinter.Tcl().eval("info patchlevel"), sys.version)
