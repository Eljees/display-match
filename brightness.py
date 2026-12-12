"""Panel brightness through Windows WMI or a monitor's DDC/CI interface."""
import ctypes as c
import os
import re
import subprocess
from contextlib import contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass

from windows_display import DisplayError


class PhysicalMonitor(c.Structure):
    _fields_ = [("handle", w.HANDLE), ("description", w.WCHAR * 128)]


@dataclass(frozen=True)
class Brightness:
    minimum: int
    value: int
    maximum: int

    @property
    def percent(self):
        return round(100 * (self.value - self.minimum) / (self.maximum - self.minimum))

    def at(self, percent):
        return self.minimum + round((self.maximum - self.minimum) * percent / 100)


class PanelBrightness:
    def __init__(self, backend):
        self.dll = c.WinDLL("dxva2", use_last_error=True)
        self.powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                       "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        dword = c.POINTER(w.DWORD)
        physical = c.POINTER(PhysicalMonitor)
        bind = backend._bind
        bind(self.dll.GetNumberOfPhysicalMonitorsFromHMONITOR, w.BOOL, w.HMONITOR, dword)
        bind(self.dll.GetPhysicalMonitorsFromHMONITOR, w.BOOL, w.HMONITOR, w.DWORD, physical)
        bind(self.dll.DestroyPhysicalMonitors, w.BOOL, w.DWORD, physical)
        bind(self.dll.GetMonitorBrightness, w.BOOL, w.HANDLE, dword, dword, dword)
        bind(self.dll.SetMonitorBrightness, w.BOOL, w.HANDLE, w.DWORD)
        bind(self.dll.GetMonitorRedGreenOrBlueGain, w.BOOL, w.HANDLE, w.DWORD, dword, dword, dword)
        bind(self.dll.SetMonitorRedGreenOrBlueGain, w.BOOL, w.HANDLE, w.DWORD, w.DWORD)

    @contextmanager
    def _physical(self, display):
        count = w.DWORD()
        if not self.dll.GetNumberOfPhysicalMonitorsFromHMONITOR(display.handle, c.byref(count)) or count.value != 1:
            raise DisplayError(f"{display.label} does not expose a unique DDC/CI monitor.")
        entries = (PhysicalMonitor * count.value)()
        if not self.dll.GetPhysicalMonitorsFromHMONITOR(display.handle, count, entries):
            raise DisplayError(f"Windows could not open the monitor controls for {display.label}.")
        try:
            yield entries[0].handle
        finally:
            self.dll.DestroyPhysicalMonitors(count, entries)

    def _wmi(self, display, value=None):
        # Match the CCD device interface path to exactly one active WMI instance.
        parts = display.identity.removeprefix("\\\\?\\").split("#")
        if len(parts) < 3:
            raise DisplayError("Windows did not return a laptop panel identity.")
        env = os.environ.copy()
        env["DISPLAY_MATCH_PANEL"] = "\\".join(parts[:3])
        env["DISPLAY_MATCH_OPERATION"] = "read" if value is None else "set"
        env["DISPLAY_MATCH_VALUE"] = str(value) if value is not None else ""
        script = """
$ErrorActionPreference = 'Stop'
$write = $env:DISPLAY_MATCH_OPERATION -eq 'set'
$class = if ($write) { 'WmiMonitorBrightnessMethods' } else { 'WmiMonitorBrightness' }
$pattern = '^' + [regex]::Escape($env:DISPLAY_MATCH_PANEL) + '(_[0-9]+)?$'
$panel = @(Get-CimInstance -Namespace root/wmi -ClassName $class |
            Where-Object { $_.Active -and $_.InstanceName -match $pattern })
if ($panel.Count -ne 1) { throw 'No unique brightness control for the selected panel.' }
if ($write) {
    $arguments = @{ Timeout = [uint32]0; Brightness = [byte]$env:DISPLAY_MATCH_VALUE }
    $result = Invoke-CimMethod -InputObject $panel[0] -MethodName WmiSetBrightness -Arguments $arguments
    if ($null -ne $result.ReturnValue -and $result.ReturnValue -ne 0) { throw 'Windows rejected the panel brightness.' }
} else {
    [int]$panel[0].CurrentBrightness
}
"""
        try:
            result = subprocess.run([self.powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                    env=env, capture_output=True, text=True, timeout=5,
                                    creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise DisplayError("The laptop brightness service did not respond.") from error
        if result.returncode != 0:
            raise DisplayError(f"{display.label} did not accept the laptop brightness operation.")
        output = result.stdout.strip()
        if value is None and re.fullmatch(r"\d{1,3}", output) and int(output) <= 100:
            return Brightness(0, int(output), 100)
        if value is None:
            raise DisplayError("Windows returned an invalid laptop brightness value.")
        return None

    def read(self, display):
        if display.internal:
            return self._wmi(display)
        low, current, high = w.DWORD(), w.DWORD(), w.DWORD()
        with self._physical(display) as handle:
            ok = self.dll.GetMonitorBrightness(handle, c.byref(low), c.byref(current), c.byref(high))
        if not ok or not low.value <= current.value <= high.value or low.value == high.value:
            raise DisplayError(f"{display.label} does not expose a valid DDC/CI brightness range.")
        return Brightness(low.value, current.value, high.value)

    def write(self, display, value):
        if display.internal:
            self._wmi(display, value)
            return
        with self._physical(display) as handle:
            if not self.dll.SetMonitorBrightness(handle, value):
                raise DisplayError(f"{display.label} rejected the brightness adjustment.")

    def read_color(self, display):
        if display.internal:
            raise DisplayError(f"{display.label} has no external monitor RGB controls.")
        channels = []
        with self._physical(display) as handle:
            for index in range(3):
                low, current, high = w.DWORD(), w.DWORD(), w.DWORD()
                ok = self.dll.GetMonitorRedGreenOrBlueGain(handle, index, c.byref(low), c.byref(current), c.byref(high))
                if not ok or not low.value <= current.value <= high.value or low.value == high.value:
                    raise DisplayError(f"{display.label} does not expose all three RGB gains.")
                channels.append(Brightness(low.value, current.value, high.value))
        return tuple(channels)

    def write_color(self, display, changes):
        with self._physical(display) as handle:
            for index, value in changes.items():
                if not self.dll.SetMonitorRedGreenOrBlueGain(handle, index, value):
                    raise DisplayError(f"{display.label} rejected an RGB gain adjustment.")
