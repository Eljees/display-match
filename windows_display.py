"""Win32 display discovery and verified SDR lookup-table access."""

import ctypes as c
import sys
from contextlib import contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass


class DisplayError(RuntimeError):
    pass


@dataclass(frozen=True)
class Display:
    identity: str
    source: str
    name: str
    area: tuple[int, int, int, int]
    primary: bool
    advanced: bool | None
    shared: bool = False
    handle: int = 0
    internal: bool = False

    @property
    def label(self):
        slot = self.source.rsplit("DISPLAY", 1)[-1]
        return f"{slot}  {self.name}" + (" (primary)" if self.primary else "")


class Luid(c.Structure):
    _fields_ = [("low", w.DWORD), ("high", w.LONG)]


class PathSource(c.Structure):
    _fields_ = [("adapter", Luid), ("id", c.c_uint32),
                ("mode", c.c_uint32), ("flags", c.c_uint32)]


class PathTarget(c.Structure):
    _fields_ = [("adapter", Luid), ("id", c.c_uint32), ("mode", c.c_uint32),
                ("technology", c.c_uint32), ("rotation", c.c_uint32),
                ("scaling", c.c_uint32), ("refresh_num", c.c_uint32),
                ("refresh_den", c.c_uint32), ("scanline", c.c_uint32),
                ("available", w.BOOL), ("flags", c.c_uint32)]


class Path(c.Structure):
    _fields_ = [("source", PathSource), ("target", PathTarget),
                ("flags", c.c_uint32)]


class ModeInfo(c.Structure):
    # DISPLAYCONFIG_MODE_INFO has a 48-byte union aligned to UINT64.
    _fields_ = [("type", c.c_uint32), ("id", c.c_uint32), ("adapter", Luid),
                ("mode", c.c_uint64 * 6)]


class InfoHeader(c.Structure):
    _fields_ = [("type", c.c_uint32), ("size", c.c_uint32),
                ("adapter", Luid), ("id", c.c_uint32)]


class SourceName(c.Structure):
    _fields_ = [("header", InfoHeader), ("name", w.WCHAR * 32)]


class TargetName(c.Structure):
    _fields_ = [("header", InfoHeader), ("flags", c.c_uint32),
                ("technology", c.c_uint32), ("manufacturer", c.c_uint16),
                ("product", c.c_uint16), ("connector", c.c_uint32),
                ("label", w.WCHAR * 64), ("device_path", w.WCHAR * 128)]


class AdvancedColor(c.Structure):
    _fields_ = [("header", InfoHeader), ("flags", c.c_uint32),
                ("encoding", c.c_uint32), ("bits_per_channel", c.c_uint32)]


class MonitorInfo(c.Structure):
    _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT),
                ("flags", w.DWORD), ("device", w.WCHAR * 32)]


class WindowsDisplays:
    def __init__(self):
        if sys.platform != "win32":
            raise DisplayError("Display Match requires Windows.")
        self.user = c.WinDLL("user32", use_last_error=True)
        self.gdi = c.WinDLL("gdi32", use_last_error=True)
        self.callback_type = c.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, c.POINTER(w.RECT), w.LPARAM)
        self._bind(self.user.EnumDisplayMonitors, w.BOOL, w.HDC, c.POINTER(w.RECT), self.callback_type, w.LPARAM)
        self._bind(self.user.GetMonitorInfoW, w.BOOL, w.HMONITOR, c.POINTER(MonitorInfo))
        self._bind(self.user.GetDisplayConfigBufferSizes, w.LONG, c.c_uint32,
                   c.POINTER(c.c_uint32), c.POINTER(c.c_uint32))
        self._bind(self.user.QueryDisplayConfig, w.LONG, c.c_uint32, c.POINTER(c.c_uint32),
                   c.POINTER(Path), c.POINTER(c.c_uint32), c.POINTER(ModeInfo), c.c_void_p)
        self._bind(self.user.DisplayConfigGetDeviceInfo, w.LONG, c.POINTER(InfoHeader))
        self._bind(self.user.SetProcessDpiAwarenessContext, w.BOOL, w.HANDLE)
        self._bind(self.user.GetAncestor, w.HWND, w.HWND, w.UINT)
        self._bind(self.user.SetWindowPos, w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int,
                   c.c_int, c.c_int, w.UINT)
        self._bind(self.gdi.CreateDCW, w.HDC, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, c.c_void_p)
        self._bind(self.gdi.DeleteDC, w.BOOL, w.HDC)
        self._bind(self.gdi.GetDeviceGammaRamp, w.BOOL, w.HDC, c.c_void_p)
        self._bind(self.gdi.SetDeviceGammaRamp, w.BOOL, w.HDC, c.c_void_p)

    @staticmethod
    def _bind(function, result, *arguments):
        function.restype = result
        function.argtypes = arguments

    def enable_dpi(self):
        self.user.SetProcessDpiAwarenessContext(w.HANDLE(-4))

    def _paths(self):
        only_active = 2
        for _ in range(3):
            path_count, mode_count = c.c_uint32(), c.c_uint32()
            if self.user.GetDisplayConfigBufferSizes(only_active, c.byref(path_count), c.byref(mode_count)):
                break
            paths = (Path * path_count.value)()
            modes = (ModeInfo * mode_count.value)()
            status = self.user.QueryDisplayConfig(only_active, c.byref(path_count), paths,
                                                   c.byref(mode_count), modes, None)
            if status == 0:
                return paths[:path_count.value]
            if status != 122:
                break
        return []

    def _info(self, structure, kind, node):
        item = structure()
        item.header = InfoHeader(kind, c.sizeof(item), node.adapter, node.id)
        return item if self.user.DisplayConfigGetDeviceInfo(c.byref(item.header)) == 0 else None

    def displays(self):
        paths = {}
        for link in self._paths():
            source = self._info(SourceName, 1, link.source)
            if source:
                target = self._info(TargetName, 2, link.target)
                color = self._info(AdvancedColor, 9, link.target)
                paths.setdefault(source.name, []).append((target, color))
        result = []

        @self.callback_type
        def collect(handle, _dc, _rect, _data):
            info = MonitorInfo()
            info.size = c.sizeof(info)
            if self.user.GetMonitorInfoW(handle, c.byref(info)):
                active = paths.get(info.device, [])
                target, color = active[0] if len(active) == 1 else (None, None)
                area = info.work
                identity = target.device_path.casefold() if target and target.device_path else ""
                internal = bool(target and target.technology in (6, 11, 13, 0x80000000))
                name = target.label if target and target.label else ("Laptop screen" if internal else "Display")
                result.append(Display(identity, info.device, name,
                                      (area.left, area.top, area.right, area.bottom),
                                      bool(info.flags & 1), bool(color.flags & 2) if color else None,
                                      len(active) > 1, handle, internal))
            return True

        if not self.user.EnumDisplayMonitors(None, None, collect, 0):
            raise DisplayError("Windows could not enumerate the active displays.")
        return sorted(result, key=lambda display: (not display.primary, display.source))

    @contextmanager
    def _context(self, display):
        dc = self.gdi.CreateDCW("DISPLAY", display.source, None, None)
        if not dc:
            raise DisplayError(f"Windows could not open {display.label}.")
        try:
            yield dc
        finally:
            self.gdi.DeleteDC(dc)

    def read(self, display):
        values = (c.c_ushort * 768)()
        with self._context(display) as dc:
            if not self.gdi.GetDeviceGammaRamp(dc, values):
                raise DisplayError(f"{display.label} does not expose an SDR color ramp.")
        return tuple(values)

    def write(self, display, ramp):
        values = (c.c_ushort * 768)(*ramp)
        with self._context(display) as dc:
            if not self.gdi.SetDeviceGammaRamp(dc, values):
                raise DisplayError(f"{display.label} rejected the color adjustment.")

    def place(self, window, area, width, height, margin=18):
        left, top, right, bottom = area
        width = min(width, max(1, right - left - margin * 2))
        height = min(height, max(1, bottom - top - margin * 2))
        x = max(left, left + (right - left - width) // 2)
        y = max(top, bottom - height - margin)
        window.update_idletasks()
        hwnd = self.user.GetAncestor(window.winfo_id(), 2) or window.winfo_id()
        self.user.SetWindowPos(hwnd, None, x, y, width, height, 0x0010 | 0x0004)
