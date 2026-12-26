"""Placement mode bar for Workspace 1. It only drives existing Params fields."""
import tkinter as tk
from tkinter import ttk

SECTIONS = {"outer": "Border", "inner": "Inner"}


class PlacementBar(ttk.Frame):
    def __init__(self, master, ws):
        super().__init__(master, padding=(6, 2))
        self.ws = ws
        self.mode = tk.StringVar(value="separate")
        for text, v in (("Combined Fill", "combined"), ("Separate (Border + Inner)", "separate")):
            ttk.Radiobutton(self, text=text, value=v, variable=self.mode,
                            command=self.apply).grid(row=0, column=len(self.grid_slaves()), sticky="w")
        self.rows = {}
        for r, z in enumerate(SECTIONS, 1):
            how, val, out = tk.StringVar(value="pitch"), tk.StringVar(), tk.StringVar()
            name = ttk.Label(self, text=SECTIONS[z])
            name.grid(row=r, column=0, sticky="w")
            a = ttk.Radiobutton(self, text="Auto by Spacing (mm)", value="pitch", variable=how,
                                command=lambda z=z: self.switch(z))
            b = ttk.Radiobutton(self, text="Auto by LED Count", value="target", variable=how,
                                command=lambda z=z: self.switch(z))
            e = ttk.Entry(self, textvariable=val, width=9)
            e.bind("<Return>", lambda _e: self.apply())
            e.bind("<FocusOut>", lambda _e: self.apply())
            res = ttk.Label(self, textvariable=out)
            for c, w in enumerate((a, b, e, res), 1):
                w.grid(row=r, column=c, sticky="w", padx=4)
            self.rows[z] = (how, val, out, [name, a, b, e, res])
        self.counts = {}

    def switch(self, z):
        """Carry the current result over, so changing method does not jump the design."""
        how, val, _out, _w = self.rows[z]
        p = self.ws.collect_params() or self.ws.cur_params
        if how.get() == "pitch":
            val.set(f"{getattr(p, z + '_pitch'):g}")
        else:
            val.set(str(self.counts.get(z) or 60))
        self.apply()

    def apply(self):
        combined = self.mode.get() == "combined"
        p = self.ws.collect_params() or self.ws.cur_params
        new = {"outer_enabled": not combined, "inner_enabled": True}
        for z, (how, val, _out, _w) in self.rows.items():
            if combined and z == "outer":
                continue
            try:
                x = float(val.get())
            except ValueError:
                continue
            if x <= 0:
                continue
            if how.get() == "pitch":
                new[z + "_pitch"], new[z + "_target"] = x, 0
            else:
                new[z + "_target"] = int(x)
        changed = {k: v for k, v in new.items() if getattr(p, k) != v}
        if not changed:
            return
        for k, v in dict(changed, module_count=0).items():
            self.ws.panel.set_value(k, v)
        self.ws._on_change(next(iter(changed)))

    def show(self, p, total_by_zone, info):
        combined = not p.outer_enabled
        self.mode.set("combined" if combined else "separate")
        self.counts = total_by_zone
        for z, (how, val, out, widgets) in self.rows.items():
            for w in widgets:
                w.grid_remove() if combined and z == "outer" else w.grid()
            widgets[0].config(text="Fill" if combined else SECTIONS[z])
            target = getattr(p, z + "_target")
            how.set("target" if target else "pitch")
            val.set(str(target) if target else f"{getattr(p, z + '_pitch'):g}")
            pitch = info.get(z[0] + "_pitch", 0)
            out.set(f"Spacing: {pitch:.1f} mm ({total_by_zone[z]} LEDs)" if target
                    else f"LEDs: {total_by_zone[z]}")
