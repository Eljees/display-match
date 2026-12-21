"""A compact Windows desk panel for comparing two displays."""

import argparse
import json
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox, ttk

from brightness import PanelBrightness
from match_state import Adjustment, BacklightAdjustment, MonitorColorAdjustment, Presets, Settings
from windows_display import DisplayError, WindowsDisplays

BASE = "#232426"
SURFACE = "#303236"
INK = "#f0f1f2"
MUTED = "#b5b8bd"
FOCUS = "#afc9f4"


class MatchWindow:
    def __init__(self, root, backend, panel=None, presets=None):
        self.root = root
        self.backend = backend
        self.panel = panel or PanelBrightness(backend)
        self.presets = presets or Presets()
        self.color = Adjustment(backend)
        self.backlight = BacklightAdjustment(backend, self.panel)
        self.monitor_color = MonitorColorAdjustment(backend, self.panel)
        self.screens = {}
        self.patterns = []
        self.timer = None
        self.reference = tk.StringVar()
        self.target = tk.StringVar()
        self.slot = tk.StringVar(value="Day")
        self.message = tk.StringVar()
        self.capability = tk.StringVar()
        self.hardware_on = tk.BooleanVar()
        self.values = {name: tk.IntVar(value=value) for name, value in
                       {"white": 100, "warmth": 0, "tint": 0, "midtones": 100, "brightness": 75}.items()}
        self.controls = {}
        self.color_route = None
        self._build()
        self.refresh()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda _event: self.restore())

    def _build(self):
        root = self.root
        root.title("Display Match")
        root.configure(bg=BASE)
        root.option_add("*Font", "{Segoe UI} 10")
        root.minsize(460, 540)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TButton", padding=(10, 6), background=SURFACE, foreground=INK,
                        bordercolor="#56595e", focuscolor=FOCUS, lightcolor=SURFACE, darkcolor=SURFACE)
        style.map("TButton", foreground=[("disabled", "#909297")],
                  background=[("active", "#45484e"), ("disabled", "#28292c")])
        style.configure("Primary.TButton", background=FOCUS, foreground="#17233a", focuscolor="#17233a")
        style.map("Primary.TButton", background=[("active", "#c7d9f8")])
        style.configure("TCombobox", fieldbackground=SURFACE, background="#d4d7db", foreground=INK,
                        selectbackground=SURFACE, selectforeground=INK, foregroundcolor=INK)
        style.map("TCombobox", fieldbackground=[("readonly", SURFACE)],
                  foreground=[("readonly", INK)])
        style.configure("TCheckbutton", background=BASE, foreground=INK, focuscolor=FOCUS)
        style.map("TCheckbutton", background=[("active", BASE)])

        body = tk.Frame(root, bg=BASE, padx=20, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Display Match", bg=BASE, fg=INK,
                 font=("Segoe UI Semibold", 23)).pack(anchor="w")
        tk.Label(body, text="Choose the screen you like. Tune the other one by eye.",
                 bg=BASE, fg=MUTED).pack(anchor="w", pady=(0, 12))

        pair = tk.Frame(body, bg=BASE)
        pair.pack(fill="x")
        pair.grid_columnconfigure(0, weight=1, uniform="screen")
        pair.grid_columnconfigure(2, weight=1, uniform="screen")
        for column, label, variable in ((0, "Reference screen", self.reference), (2, "Screen to adjust", self.target)):
            tk.Label(pair, text=label, bg=BASE, fg=INK).grid(row=0, column=column, sticky="w")
            field = ttk.Combobox(pair, textvariable=variable, state="readonly", width=19)
            field.grid(row=1, column=column, sticky="ew", pady=(4, 0))
            field.bind("<<ComboboxSelected>>", self.selection_changed)
            self.controls[label] = field
        ttk.Button(pair, text="Swap", command=self.swap).grid(row=1, column=1, padx=8)
        group = tk.Frame(body, bg=BASE)
        group.pack(fill="x", pady=(8, 6))
        ttk.Button(group, text="Show test patterns", command=self.show_patterns).pack(side="left")
        ttk.Button(group, text="Refresh displays", command=self.refresh).pack(side="left", padx=8)
        ttk.Button(group, text="Read brightness", command=self.read_brightness).pack(side="left")
        tk.Label(body, textvariable=self.capability, bg=BASE, fg=MUTED,
                 anchor="w", justify="left", wraplength=470).pack(fill="x", pady=(0, 8))

        knobs = tk.Frame(body, bg=BASE)
        knobs.pack(fill="x")
        knobs.columnconfigure(1, weight=1)
        for index, (name, label, low, high) in enumerate((
            ("white", "Color white level", 70, 100),
            ("warmth", "Cool → warm", -25, 25),
            ("tint", "Magenta → green", -20, 20),
            ("midtones", "Midtones", 80, 120),
            ("brightness", "Panel brightness", 25, 100),
        )):
            tk.Label(knobs, text=label, bg=BASE, fg=INK, anchor="w").grid(
                row=index, column=0, sticky="w", padx=(0, 12))
            scale = tk.Scale(knobs, from_=low, to=high, orient="horizontal", showvalue=False,
                             variable=self.values[name], sliderlength=18, width=12,
                             bg=BASE, fg=INK, troughcolor="#565a61", activebackground=FOCUS,
                             highlightcolor=FOCUS, highlightbackground=BASE, highlightthickness=1, bd=0)
            scale.grid(row=index, column=1, sticky="ew")
            tk.Label(knobs, width=4, textvariable=self.values[name], bg=BASE, fg=INK,
                     font=("Consolas", 10)).grid(row=index, column=2)
            self.controls[name] = scale
        ttk.Checkbutton(body, text="Adjust panel brightness in the preview", variable=self.hardware_on,
                        command=self.update_controls).pack(anchor="w", pady=(3, 8))

        actions = tk.Frame(body, bg=BASE)
        actions.pack(fill="x")
        ttk.Button(actions, style="Primary.TButton", text="Preview for 15 seconds",
                   command=self.preview).pack(side="left")
        self.keep_button = ttk.Button(actions, text="Keep for this session", command=self.keep, state="disabled")
        self.keep_button.pack(side="left", padx=7)
        ttk.Button(actions, text="Restore", command=self.restore).pack(side="left")

        presets = tk.Frame(body, bg=BASE)
        presets.pack(fill="x", pady=(9, 3))
        ttk.Combobox(presets, state="readonly", textvariable=self.slot, values=("Day", "Night"),
                     width=7).pack(side="left")
        ttk.Button(presets, text="Load preset", command=self.load_preset).pack(side="left", padx=6)
        ttk.Button(presets, text="Save preset", command=self.save_preset).pack(side="left")
        ttk.Button(presets, text="Display settings", command=self.settings).pack(side="right")

        tk.Label(body, textvariable=self.message, anchor="w", justify="left", bg=BASE, fg=FOCUS,
                 wraplength=475).pack(fill="x", pady=(6, 0))

    def _pair(self):
        reference = self.screens.get(self.reference.get())
        target = self.screens.get(self.target.get())
        if not reference or not target or reference.source == target.source:
            raise DisplayError("Choose two different screens first.")
        return reference, target

    def refresh(self):
        if not self.restore(quiet=True):
            return
        self._clear_patterns()
        try:
            self.screens = {item.label: item for item in self.backend.displays()}
        except DisplayError as error:
            self.message.set(str(error))
            return
        labels = list(self.screens)
        for name in ("Reference screen", "Screen to adjust"):
            self.controls[name]["values"] = labels
        if self.reference.get() not in labels:
            self.reference.set(labels[0] if labels else "")
        if self.target.get() not in labels or self.target.get() == self.reference.get():
            self.target.set(next((name for name in labels if name != self.reference.get()), ""))
        self.selection_changed()

    def selection_changed(self, _event=None):
        if not self.restore(quiet=True):
            return
        self._clear_patterns()
        self.color_route = None
        target = self.screens.get(self.target.get())
        if target and len(self.screens) >= 2:
            if all(display.advanced is False and display.identity and not display.shared
                   for display in self.screens.values()):
                self.color_route = "sdr"
            elif target.identity and target.advanced is False and not target.internal and not target.shared:
                try:
                    self.panel.read_color(target)
                    self.color_route = "monitor"
                except DisplayError:
                    pass
        for name, number in (("white", 100), ("warmth", 0), ("tint", 0), ("midtones", 100)):
            self.values[name].set(number)
        self.hardware_on.set(False)
        self.update_controls()
        if len(self.screens) < 2:
            self.capability.set("Connect a second display and select Extend in Windows.")
        elif self.color_route == "sdr":
            self.capability.set("Compare the white and gray strips first, then check the colors.")
        elif self.color_route == "monitor":
            self.capability.set("This monitor supports RGB gain. Midtones need an SDR Windows desktop.")
        else:
            self.capability.set("Color preview is unavailable in the current Windows display modes. Compare the patterns or adjust panel brightness.")
        self.message.set("")

    def swap(self):
        try:
            reference, target = self._pair()
        except DisplayError as error:
            self.message.set(str(error))
            return
        self.reference.set(target.label)
        self.target.set(reference.label)
        self.selection_changed()

    def update_controls(self):
        for name in ("white", "warmth", "tint"):
            self.controls[name]["state"] = "normal" if self.color_route else "disabled"
        self.controls["midtones"]["state"] = "normal" if self.color_route == "sdr" else "disabled"
        self.controls["brightness"]["state"] = "normal" if self.hardware_on.get() else "disabled"

    def read_brightness(self):
        try:
            reference, target = self._pair()
            connected = {(screen.identity, screen.source): screen for screen in self.backend.displays()}
            live_reference = connected.get((reference.identity, reference.source))
            live_target = connected.get((target.identity, target.source))
            if not live_reference or not live_target:
                raise DisplayError("The displays changed. Refresh them and try again.")
            current = self.panel.read(live_target).percent
            self.values["brightness"].set(max(25, current))
            try:
                reference_value = f"{self.panel.read(live_reference).percent}%"
            except DisplayError:
                reference_value = "unavailable"
            self.message.set(f"Reference brightness {reference_value}. Target brightness {current}%.")
        except DisplayError as error:
            self.message.set(str(error))

    def settings(self):
        try:
            os.startfile("ms-settings:display")
        except OSError:
            self.message.set("Open Windows Settings → System → Display.")

    def _clear_patterns(self):
        for pattern in self.patterns:
            if pattern.winfo_exists():
                pattern.destroy()
        self.patterns.clear()

    def show_patterns(self):
        try:
            reference, target = self._pair()
        except DisplayError as error:
            self.message.set(str(error))
            return
        self._clear_patterns()
        for display, label in ((reference, "Reference"), (target, "Adjust this screen")):
            window = tk.Toplevel(self.root, bg="#292929")
            window.title(f"{label} · {display.label}")
            window.attributes("-topmost", True)
            window.resizable(False, False)
            tk.Label(window, text=f"{label}  |  {display.label}", bg="#292929", fg="#ffffff",
                     font=("Segoe UI Semibold", 11)).pack(anchor="w", padx=10, pady=(5, 0))
            chart = tk.Canvas(window, bg="#292929", width=410, height=128, highlightthickness=0)
            chart.pack(fill="both", expand=True, padx=10, pady=(3, 7))
            chart.bind("<Configure>", self._draw)
            self.backend.place(window, display.area, 445, 182)
            self.patterns.append(window)

    @staticmethod
    def _draw(event):
        canvas = event.widget
        canvas.delete("all")
        palettes = (
            ("#080808", "#181818", "#303030", "#505050", "#808080", "#b0b0b0", "#dfdfdf", "#ffffff"),
            ("#b43b42", "#c7834f", "#d3b75e", "#6b995a", "#4c9b9f", "#4b70a8", "#7864a5", "#bd7792"),
        )
        for row, palette in enumerate(palettes):
            for index, color in enumerate(palette):
                left = index * event.width / len(palette)
                right = (index + 1) * event.width / len(palette)
                top = row * event.height / len(palettes)
                bottom = (row + 1) * event.height / len(palettes)
                canvas.create_rectangle(left, top, right, bottom, fill=color, outline="", width=0)

    def _settings(self):
        values = {key: self.values[key].get() for key in ("white", "warmth", "tint", "midtones")}
        return Settings(**values, brightness=self.values["brightness"].get() if self.hardware_on.get() else None)

    def preview(self):
        if not self.restore(quiet=True):
            return
        try:
            reference, target = self._pair()
            settings = self._settings()
            color_requested = (settings.white, settings.warmth, settings.tint, settings.midtones) != (100, 0, 0, 100)
            changed = False
            if color_requested:
                if self.color_route == "sdr":
                    changed = self.color.apply(reference, target, settings)
                elif self.color_route == "monitor" and settings.midtones == 100:
                    changed = self.monitor_color.apply(target, settings)
                else:
                    raise DisplayError("This preset needs Windows SDR color controls. Set the displays to SDR to use it.")
            if settings.brightness is not None:
                changed = self.backlight.apply(target, settings.brightness) or changed
            if not changed:
                self.message.set("No adjustment to preview. Choose a color setting or enable panel brightness.")
                return
        except (DisplayError, ValueError) as error:
            if self.restore(quiet=True):
                self.message.set(str(error))
            else:
                self.message.set(f"{error} {self.message.get()}")
            return
        self.keep_button["state"] = "normal"
        self._countdown(time.monotonic() + 15)

    def _countdown(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self.timer = None
            if self.restore(quiet=True):
                self.message.set("Preview ended. Previous settings restored.")
            return
        seconds = int(remaining + 0.999)
        self.message.set(f"Preview active. Keep it or restore in {seconds} seconds.")
        self.timer = self.root.after(max(1, min(1000, round(remaining * 1000))), self._countdown, deadline)

    def _stop_timer(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.keep_button["state"] = "disabled"

    def keep(self):
        self._stop_timer()
        self.message.set("Adjustment active until you restore it or close Display Match.")

    def restore(self, quiet=False):
        self._stop_timer()
        errors = []
        for adjustment in (self.color, self.monitor_color, self.backlight):
            try:
                adjustment.restore()
            except DisplayError as error:
                errors.append(str(error))
        if errors:
            self.message.set(" ".join(errors))
        elif not quiet:
            self.message.set("Previous settings restored.")
        return not errors

    def load_preset(self):
        try:
            reference, target = self._pair()
            setting = self.presets.get(reference, target, self.slot.get())
            if setting is None:
                self.message.set(f"No {self.slot.get().lower()} preset saved for this direction.")
                return
            for key in ("white", "warmth", "tint", "midtones"):
                self.values[key].set(getattr(setting, key))
            self.hardware_on.set(setting.brightness is not None)
            if setting.brightness is not None:
                self.values["brightness"].set(setting.brightness)
            self.update_controls()
            self.message.set("Preset loaded. Preview it to apply the adjustment.")
        except (DisplayError, OSError, ValueError) as error:
            self.message.set(str(error))

    def save_preset(self):
        try:
            reference, target = self._pair()
            self.presets.put(reference, target, self.slot.get(), self._settings())
            self.message.set(f"{self.slot.get()} preset saved for this pair and direction.")
        except (DisplayError, OSError, ValueError) as error:
            self.message.set(str(error))

    def close(self):
        if self.restore(quiet=True) or messagebox.askyesno(
            "Close Display Match?", f"{self.message.get()}\n\nClose anyway?", parent=self.root
        ):
            self._clear_patterns()
            self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detect", action="store_true", help="Read display capabilities without changing them")
    parser.add_argument("--json", action="store_true", help="Print --detect results as JSON")
    args = parser.parse_args(argv)
    if args.json and not args.detect:
        parser.error("--json requires --detect")
    try:
        backend = WindowsDisplays()
        backend.enable_dpi()
        if args.detect:
            panel = PanelBrightness(backend)
            readings = []
            for item in backend.displays():
                color = "advanced color active" if item.advanced is True else "SDR" if item.advanced is False else "color mode unknown"
                try:
                    percent = panel.read(item).percent
                    level = f"{percent}% panel brightness"
                except DisplayError as error:
                    percent = None
                    level = str(error)
                if args.json:
                    readings.append({"name": item.name, "primary": item.primary,
                                     "color_mode": color, "brightness_percent": percent})
                else:
                    print(f"{item.label} | {color} | {level}")
            if args.json:
                print(json.dumps(readings))
            return 0
        root = tk.Tk()
        MatchWindow(root, backend)
        root.mainloop()
    except (DisplayError, OSError, tk.TclError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
