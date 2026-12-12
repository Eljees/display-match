"""Bounded display adjustments and the reversible preview transaction."""

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from windows_display import DisplayError


@dataclass(frozen=True)
class Settings:
    white: int = 100
    warmth: int = 0
    tint: int = 0
    midtones: int = 100
    brightness: int | None = None

    def __post_init__(self):
        limits = ((self.white, 70, 100), (self.warmth, -25, 25),
                  (self.tint, -20, 20), (self.midtones, 80, 120))
        if any(type(value) is not int or not low <= value <= high for value, low, high in limits):
            raise ValueError("Preset settings fall outside the supported ranges.")
        if self.brightness is not None and (type(self.brightness) is not int or not 25 <= self.brightness <= 100):
            raise ValueError("Hardware brightness must be from 25% to 100%.")


def channel_gains(settings):
    white = settings.white / 100
    warm, tint = settings.warmth / 100, settings.tint / 100
    return (
        white * (1 + min(0, warm)) * (1 - max(0, tint)),
        white * (1 + min(0, tint)),
        white * (1 - max(0, warm)) * (1 - max(0, tint)),
    )


def transform(base, settings):
    """Composite the adjustment onto the existing three channel curves."""
    if len(base) != 768:
        raise ValueError("A display ramp needs 768 samples.")
    if (settings.white, settings.warmth, settings.tint, settings.midtones) == (100, 0, 0, 100):
        return tuple(base)
    gains = channel_gains(settings)
    result = []
    for channel, gain in enumerate(gains):
        table = base[channel * 256:(channel + 1) * 256]
        for index in range(256):
            position = 255 * (index / 255) ** (100 / settings.midtones)
            lo = min(255, math.floor(position))
            hi = min(255, lo + 1)
            sample = table[lo] + (table[hi] - table[lo]) * (position - lo)
            result.append(round(sample * gain))
    return tuple(result)


def equivalent(left, right):
    # Drivers may expose only the high bits of a 16-bit ramp sample.
    return len(left) == len(right) and all(abs(a - b) <= 384 for a, b in zip(left, right))


def screen_key(display):
    return display.identity, display.source


class Adjustment:
    def __init__(self, backend):
        self.backend = backend
        self.before = {}
        self.after = {}

    def apply(self, reference, target, settings):
        if self.before:
            self.restore()
        connected = self.backend.displays()
        keys = {screen_key(display) for display in connected}
        if reference.source == target.source or not {screen_key(reference), screen_key(target)} <= keys:
            raise DisplayError("Select two distinct connected displays, then show the patterns again.")
        if len(keys) != len(connected) or any(
            not display.identity or display.shared or display.advanced is not False
            for display in connected
        ):
            raise DisplayError("Color preview needs extended SDR displays with identifiable Windows color paths.")
        target = next(display for display in connected if screen_key(display) == screen_key(target))
        self.before = {screen_key(display): self.backend.read(display) for display in connected}
        self.after = self.before.copy()
        wanted = transform(self.before[screen_key(target)], settings)
        if wanted == self.before[screen_key(target)]:
            self.before.clear()
            self.after.clear()
            return False
        # Record our intended target before writing so a failed read can still be recovered.
        self.after[screen_key(target)] = wanted
        try:
            self.backend.write(target, wanted)
            actual = {screen_key(display): self.backend.read(display) for display in connected}
            self.after = actual
            if not equivalent(actual[screen_key(target)], wanted):
                raise DisplayError(f"{target.label} did not retain the requested color adjustment.")
            if any(actual[key] != self.before[key] for key in actual if key != screen_key(target)):
                raise DisplayError("The driver changed another screen too. Individual adjustment is unavailable.")
        except DisplayError as error:
            try:
                self.restore(recover=True)
            except DisplayError as recovery:
                raise DisplayError(f"{error} {recovery}") from recovery
            raise
        return True

    def restore(self, recover=False):
        if not self.before:
            return
        connected = {screen_key(display): display for display in self.backend.displays()}
        failures = []
        for key, original in tuple(self.before.items()):
            if not recover and self.after[key] == original:
                self._forget(key)
                continue
            display = connected.get(key)
            if display is None or display.advanced is not False or display.shared:
                failures.append("a display disconnected or changed color mode")
                continue
            try:
                current = self.backend.read(display)
                if not equivalent(current, original):
                    if recover or equivalent(current, self.after[key]):
                        self.after[key] = current
                        self.backend.write(display, original)
                        if not equivalent(self.backend.read(display), original):
                            raise DisplayError("the original settings did not read back")
                    else:
                        failures.append(f"{display.label} now has different settings")
                self._forget(key)
            except DisplayError as error:
                failures.append(str(error))
        if failures:
            prefix = "Restore could not be verified for "
            suffix = ". Retry Restore after reconnecting or returning to the original display mode." if self.before else "."
            raise DisplayError(prefix + "; ".join(failures) + suffix)

    def _forget(self, key):
        del self.before[key]
        del self.after[key]


class Presets:
    def __init__(self, path=None):
        home = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        self.path = path or home / "Display Match" / "presets.json"

    @staticmethod
    def _key(reference, target, slot):
        if not reference.identity or not target.identity or reference.identity == target.identity:
            raise ValueError("Preset saving needs two displays with distinct Windows identities.")
        return json.dumps([reference.identity, target.identity, slot])

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError("The preset file is invalid.")
        return data

    def get(self, reference, target, slot):
        raw = self._read().get(self._key(reference, target, slot))
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ValueError("The saved preset is invalid.")
        try:
            return Settings(**raw)
        except TypeError as error:
            raise ValueError("The saved preset is invalid.") from error

    def put(self, reference, target, slot, settings):
        data = self._read()
        data[self._key(reference, target, slot)] = asdict(settings)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)


class BacklightAdjustment:
    def __init__(self, backend, panel):
        self.backend = backend
        self.panel = panel
        self.key = None
        self.original = None
        self.requested = None

    def _connected(self, key):
        matches = [screen for screen in self.backend.displays()
                   if screen_key(screen) == key and not screen.shared]
        if len(matches) != 1 or not key[0]:
            raise DisplayError("The selected display disconnected or changed identity.")
        return matches[0]

    def apply(self, target, percent):
        self.restore()
        if type(percent) is not int or not 25 <= percent <= 100:
            raise ValueError("Hardware brightness preview needs a value from 25% to 100%.")
        key = screen_key(target)
        screen = self._connected(key)
        original = self.panel.read(screen)
        requested = original.at(percent)
        if requested == original.value:
            return False
        self.key, self.original, self.requested = key, original, requested
        try:
            self.panel.write(screen, requested)
            if self.panel.read(screen).value != requested:
                raise DisplayError(f"{screen.label} did not retain the requested brightness.")
        except DisplayError as error:
            try:
                self.restore(recover=True)
            except DisplayError as recovery:
                raise DisplayError(f"{error} {recovery}") from recovery
            raise
        return True

    def restore(self, recover=False):
        if self.key is None:
            return
        screen = self._connected(self.key)
        current = self.panel.read(screen)
        if (current.minimum, current.maximum) != (self.original.minimum, self.original.maximum):
            raise DisplayError("The display brightness range changed. Restore its original mode and try again.")
        if current.value != self.original.value:
            if not recover and current.value != self.requested:
                self._forget()
                raise DisplayError("Brightness changed outside Display Match. The current value was preserved.")
            self.requested = current.value
            self.panel.write(screen, self.original.value)
            if self.panel.read(screen).value != self.original.value:
                raise DisplayError("The previous brightness could not be verified. Try Restore again.")
        self._forget()

    def _forget(self):
        self.key = self.original = self.requested = None


class MonitorColorAdjustment:
    """Reversible channel gains on an external display with DDC/CI RGB controls."""

    def __init__(self, backend, panel):
        self.backend = backend
        self.panel = panel
        self.key = None
        self.original = {}
        self.applied = {}

    def _connected(self, key):
        for display in self.backend.displays():
            if (screen_key(display) == key and display.identity and
                    display.advanced is False and not display.shared):
                return display
        raise DisplayError("The monitor disconnected or changed identity.")

    def apply(self, target, settings):
        self.restore()
        display = self._connected(screen_key(target))
        channels = self.panel.read_color(display)
        original, applied = {}, {}
        for index, (channel, gain) in enumerate(zip(channels, channel_gains(settings))):
            value = channel.minimum + round((channel.value - channel.minimum) * gain)
            if value != channel.value:
                original[index] = channel.value
                applied[index] = value
        if not applied:
            return False
        self.key, self.original, self.applied = screen_key(target), original, applied
        try:
            self.panel.write_color(display, applied)
            actual = self.panel.read_color(display)
            if any(actual[index].value != value for index, value in applied.items()):
                raise DisplayError(f"{display.label} did not retain the requested RGB gains.")
        except DisplayError as error:
            try:
                self.restore()
            except DisplayError as recovery:
                raise DisplayError(f"{error} {recovery}") from recovery
            raise
        return True

    def restore(self):
        if self.key is None:
            return
        display = self._connected(self.key)
        current = self.panel.read_color(display)
        changes = {}
        external = False
        for index, original in tuple(self.original.items()):
            if current[index].value == original:
                self._forget(index)
            elif current[index].value == self.applied[index]:
                changes[index] = original
            else:
                self._forget(index)
                external = True
        if changes:
            self.panel.write_color(display, changes)
            actual = self.panel.read_color(display)
            for index, value in changes.items():
                if actual[index].value == value:
                    self._forget(index)
            if self.original:
                raise DisplayError("Some RGB gains could not be restored. Try Restore again.")
        if external:
            raise DisplayError("Some RGB gains changed outside Display Match. Those values were preserved.")

    def _forget(self, index):
        del self.original[index]
        del self.applied[index]
        if not self.original:
            self.key = None
