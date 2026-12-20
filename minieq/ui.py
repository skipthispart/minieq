"""One small always-on-top Tk window."""

import math
import tkinter as tk

from .config import (
    APP_NAME, BG, PANEL, TROUGH, FG, MUTED, ACCENT, WARN, DANGER,
    FONT_S, FONT_XS, FONT_TITLE, METER_W, METER_H,
    BAND_LABELS, NBANDS, BAND_RANGE_DB, PRESETS,
    LAYER_NAMES, LAYER_MIN, LAYER_MAX, LAYER_UNITY,
    VOL_MIN, VOL_MAX, VOL_UNITY, HALL_DEFAULT_PCT,
)


class MiniEQWindow(tk.Tk):
    def __init__(self, engine, graph, stop_event, topmost=True):
        super().__init__()
        self.engine = engine
        self.graph = graph
        self.stop_event = stop_event
        self._closing = False

        self.title(APP_NAME)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.attributes("-topmost", bool(topmost))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Control-q>", lambda _e: self.close())

        self._build()
        self.after(60, self._tick)

    # ------------------------------------------------------------------
    def _sk(self, bg):
        return dict(bg=bg, fg=FG, troughcolor=TROUGH, highlightthickness=0,
                    bd=0, sliderrelief="flat", activebackground=ACCENT,
                    showvalue=False)

    def _btn(self, parent, text, cmd, fg=FG):
        return tk.Button(parent, text=text, command=cmd, bg=TROUGH, fg=fg,
                         activebackground=ACCENT, activeforeground=BG,
                         bd=0, highlightthickness=0, font=FONT_XS, padx=7, pady=2)

    def _chk(self, parent, text, var, cmd):
        return tk.Checkbutton(parent, text=text, variable=var, command=cmd,
                              bg=BG, fg=MUTED, selectcolor=PANEL,
                              activebackground=BG, activeforeground=FG,
                              highlightthickness=0, bd=0, font=FONT_XS)

    # ------------------------------------------------------------------
    def _build(self):
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(head, text=APP_NAME, bg=BG, fg=ACCENT, font=FONT_TITLE).pack(side="left")

        self.v_top = tk.IntVar(value=1 if self.attributes("-topmost") else 0)
        self.v_byp = tk.IntVar(value=0)
        self.v_lay = tk.IntVar(value=0)
        self._chk(head, "on top", self.v_top, self._on_top).pack(side="right", padx=3)
        self._chk(head, "bypass", self.v_byp, self._on_bypass).pack(side="right", padx=3)
        self.c_lay = self._chk(head, "layers", self.v_lay, self._on_layers)
        self.c_lay.pack(side="right", padx=3)

        vol = tk.Frame(self, bg=PANEL)
        vol.pack(fill="x", padx=10, pady=4)
        tk.Label(vol, text="VOL", bg=PANEL, fg=MUTED, font=FONT_S).pack(side="left", padx=(8, 4))
        self.s_vol = tk.Scale(vol, from_=VOL_MIN, to=VOL_MAX, orient="horizontal",
                              length=240, resolution=1, sliderlength=18, width=12,
                              command=self._on_vol, **self._sk(PANEL))
        self.s_vol.set(VOL_UNITY)
        self.s_vol.pack(side="left", pady=6)
        self.l_vol = tk.Label(vol, text="100%", bg=PANEL, fg=FG, font=FONT_S, width=6)
        self.l_vol.pack(side="left")
        self._btn(vol, "100%", lambda: self.set_volume(VOL_UNITY)).pack(side="left", padx=3)
        self._btn(vol, "2x", lambda: self.set_volume(VOL_MAX), fg=WARN).pack(side="left", padx=3)

        bands = tk.Frame(self, bg=BG)
        bands.pack(padx=10, pady=2)
        self.band_labels, self.band_scales = [], []
        step = 2.0 * BAND_RANGE_DB / 100.0
        for i in range(NBANDS):
            col = tk.Frame(bands, bg=BG)
            col.grid(row=0, column=i, padx=2)
            lab = tk.Label(col, text="0.0", bg=BG, fg=MUTED, font=FONT_XS, width=5)
            lab.pack()
            sc = tk.Scale(col, from_=100, to=0, orient="vertical", length=125,
                          width=11, sliderlength=14, resolution=1,
                          command=lambda v, i=i: self._on_band(i, v), **self._sk(BG))
            sc.set(50)
            sc.pack()
            sc.bind("<Button-3>", lambda _e, s=sc: s.set(50))
            tk.Label(col, text=BAND_LABELS[i], bg=BG, fg=FG, font=FONT_XS).pack()
            self.band_labels.append(lab)
            self.band_scales.append(sc)
        self._step = step

        lay = tk.Frame(self, bg=BG)
        lay.pack(fill="x", padx=10, pady=(2, 2))
        self.l_lay = tk.Label(lay, text="LAYERS", bg=BG, fg=MUTED, font=FONT_XS)
        self.l_lay.pack(side="left", padx=(0, 6))
        self.layer_labels, self.layer_scales = [], []
        self._last_layer_pct = [LAYER_UNITY] * len(LAYER_NAMES)
        for i, name in enumerate(LAYER_NAMES):
            col = tk.Frame(lay, bg=BG)
            col.pack(side="left", padx=2)
            lab = tk.Label(col, text=f"{LAYER_UNITY}%", bg=BG, fg=MUTED,
                           font=FONT_XS, width=5)
            lab.pack()
            sc = tk.Scale(col, from_=LAYER_MIN, to=LAYER_MAX, orient="vertical",
                          length=64, width=10, sliderlength=12, resolution=1,
                          command=lambda v, i=i: self._on_layer(i, v), **self._sk(BG))
            sc.set(LAYER_UNITY)
            sc.pack()
            sc.bind("<Button-3>", lambda _e, i=i: self._set_layer(i, LAYER_UNITY))
            tk.Label(col, text=name, bg=BG, fg=FG, font=FONT_XS).pack()
            self.layer_labels.append(lab)
            self.layer_scales.append(sc)
        self._btn(lay, "reset", self._reset_layers, fg=MUTED).pack(side="left", padx=(10, 0))

        pre = tk.Frame(self, bg=BG)
        pre.pack(fill="x", padx=10, pady=(4, 2))
        for name, values in PRESETS.items():
            self._btn(pre, name, lambda v=values: self._apply(v)).pack(side="left", padx=2)
        self._btn(pre, "reset", self._reset, fg=MUTED).pack(side="left", padx=(8, 2))
        self._btn(pre, "route", self.graph.route, fg=MUTED).pack(side="right")

        hall = tk.Frame(self, bg=BG)
        hall.pack(fill="x", padx=10, pady=(2, 2))
        self.v_hall = tk.IntVar(value=0)
        self.c_hall = self._chk(hall, "concert hall", self.v_hall, self._on_hall)
        self.c_hall.pack(side="left")
        self.s_hall = tk.Scale(hall, from_=0, to=100, orient="horizontal",
                               length=150, resolution=1, sliderlength=14,
                               width=10, command=self._on_hall_slider,
                               **self._sk(BG))
        self.s_hall.set(HALL_DEFAULT_PCT)
        self.s_hall.pack(side="left", padx=(8, 4))
        self.s_hall.bind("<Button-3>",
                         lambda _e: self._set_hall_amount(HALL_DEFAULT_PCT))
        self.l_hall = tk.Label(hall, text=f"{HALL_DEFAULT_PCT}%", bg=BG,
                               fg=MUTED, font=FONT_XS, width=5)
        self.l_hall.pack(side="left")
        self._last_hall_pct = HALL_DEFAULT_PCT

        stat = tk.Frame(self, bg=BG)
        stat.pack(fill="x", padx=10, pady=(2, 8))
        self.meter = tk.Canvas(stat, width=METER_W, height=METER_H, bg=PANEL,
                               highlightthickness=0)
        self.meter.pack(side="left")
        self.status = tk.Label(stat, text="", bg=BG, fg=MUTED, font=FONT_XS)
        self.status.pack(side="left", padx=8)

    # ------------------------------------------------------------------
    def _on_top(self):
        self.attributes("-topmost", bool(self.v_top.get()))

    def _on_bypass(self):
        self.engine.bypass = bool(self.v_byp.get())

    def _set_layers(self, on):
        on = bool(on)
        if bool(self.v_lay.get()) != on:
            self.v_lay.set(1 if on else 0)
        if on and not self.engine.layers_on:
            self.engine.layers.reset()
        self.engine.layers_on = on
        col = ACCENT if on else MUTED
        self.c_lay.config(fg=col)
        self.l_lay.config(fg=col)

    def _on_layers(self):
        self._set_layers(bool(self.v_lay.get()))

    def _on_layer(self, i, value, auto_enable=True):
        pct = int(float(value))
        changed = pct != self._last_layer_pct[i]
        self._last_layer_pct[i] = pct
        self.engine.layer_target[i] = pct / 100.0
        self.layer_labels[i].config(
            text=f"{pct}%", fg=ACCENT if pct != LAYER_UNITY else MUTED)
        # Moving a layer slider turns the separator on automatically on the
        # first real change.  (Tk fires Scale callbacks once at map time with
        # the initial value - the `changed` check keeps that from turning
        # layers on by itself.)
        if auto_enable and changed and not self.engine.layers_on:
            self._set_layers(True)

    def _set_layer(self, i, pct):
        self.layer_scales[i].set(pct)
        self._on_layer(i, pct, auto_enable=False)  # set() does not fire command

    def _reset_layers(self):
        for i in range(len(self.layer_scales)):
            self._set_layer(i, LAYER_UNITY)

    def _set_hall(self, on):
        on = bool(on)
        if bool(self.v_hall.get()) != on:
            self.v_hall.set(1 if on else 0)
        self.engine.hall_on = on
        col = ACCENT if on else MUTED
        self.c_hall.config(fg=col)
        self.l_hall.config(fg=ACCENT if on else MUTED)

    def _on_hall(self):
        self._set_hall(bool(self.v_hall.get()))

    def _on_hall_slider(self, value, auto_enable=True):
        pct = int(float(value))
        changed = pct != self._last_hall_pct
        self._last_hall_pct = pct
        self.engine.hall_amount = pct / 100.0
        self.l_hall.config(
            text=f"{pct}%", fg=ACCENT if pct != HALL_DEFAULT_PCT else MUTED)
        # Moving the amount slider turns the hall on automatically on the
        # first real change (same guard as the layer sliders: Tk fires Scale
        # callbacks once at map time with the initial value).
        if auto_enable and changed and not self.engine.hall_on:
            self._set_hall(True)

    def _set_hall_amount(self, pct):
        self.s_hall.set(pct)
        self._on_hall_slider(pct, auto_enable=False)

    def set_volume(self, pct):
        """Set slider AND the engine. tk.Scale.set() never fires `command`,
        so programmatic changes have to call the handler explicitly."""
        self.s_vol.set(pct)
        self._on_vol(pct)

    def _on_vol(self, value):
        pct = int(float(value))
        self.engine.target_gain = pct / 100.0
        self.l_vol.config(text=f"{pct}%", fg=WARN if pct > VOL_UNITY else FG)

    def _on_band(self, i, value):
        db = (int(float(value)) - 50) * self._step
        self.engine.target_db[i] = db
        self.band_labels[i].config(text=f"{db:+.1f}",
                                   fg=ACCENT if abs(db) > 0.05 else MUTED)

    def _apply(self, values):
        for i, (sc, v) in enumerate(zip(self.band_scales, values)):
            sc.set(v)
            self._on_band(i, v)          # set() does not fire `command`

    def _reset(self):
        self._apply([50] * NBANDS)
        self.set_volume(VOL_UNITY)

    # ------------------------------------------------------------------
    def _tick(self):
        if self._closing:
            return
        if self.stop_event.is_set():
            self.close()
            return

        eng = self.engine
        db = 20.0 * math.log10(max(eng.peak, 1e-6))
        frac = max(0.0, min(1.0, (db + 48.0) / 48.0))
        self.meter.delete("all")
        self.meter.create_rectangle(0, 0, METER_W * frac, METER_H,
                                    fill=WARN if eng.peak > 0.99 else ACCENT, width=0)

        if not self.graph.alive:
            txt, col = "audio stream stopped - restart MiniEQ", DANGER
        elif eng.bypass:
            txt, col = "bypass", MUTED
        elif eng.clean:
            txt, col = "bit-perfect (no DSP)", ACCENT
        else:
            extra = ""
            if eng.layers_on:
                extra += "   layers"
            if eng.hall_on:
                extra += f"   hall {int(round(eng.hall_amount * 100))}%"
            txt, col = f"peak {db:5.1f} dB   limiter {eng.gr:4.1f} dB{extra}", MUTED
        self.status.config(text=txt, fg=col)
        self.after(60, self._tick)

    # ------------------------------------------------------------------
    def close(self):
        if self._closing:
            return
        self._closing = True
        self.stop_event.set()
        try:
            self.graph.stop()
        finally:
            self.destroy()
