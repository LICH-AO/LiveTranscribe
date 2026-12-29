"""Small, reliable Windows process helpers based on Toolhelp32.

psutil silently fails for some browser root processes on this machine, so the
process tree used for audio capture is built from the Win32 snapshot API.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional


TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD


@dataclass
class ProcInfo:
    pid: int
    ppid: int
    name: str
    exe: str = ""
    title: str = ""


def _image_path(pid: int) -> str:
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(32768)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        _kernel32.CloseHandle(handle)
    return ""


def _visible_window_titles() -> dict[int, str]:
    titles: dict[int, str] = {}
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            length = _user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            _user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value and pid.value not in titles:
                titles[pid.value] = title
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(callback_type(callback), 0)
    except Exception:
        pass
    return titles


def snapshot_processes() -> dict[int, ProcInfo]:
    """Return pid -> ProcInfo, supplementing Toolhelp with window owners.

    On some desktops Toolhelp32/psutil omit long-lived parent processes (for
    example a browser's root process) while their children and windows remain
    visible.  Window owners and any missing parent PIDs are added back so the
    process tree used for per-app audio capture stays connected.
    """
    titles = _visible_window_titles()
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    result: dict[int, ProcInfo] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            ppid = int(entry.th32ParentProcessID)
            name = entry.szExeFile
            result[pid] = ProcInfo(
                pid=pid,
                ppid=ppid,
                name=name,
                exe=_image_path(pid) if pid > 4 else "",
                title=titles.get(pid, ""),
            )
            ok = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)

    def add_missing(pid: int) -> None:
        if pid <= 4 or pid in result:
            return
        exe = _image_path(pid)
        name = os.path.basename(exe)
        if name:
            result[pid] = ProcInfo(
                pid=pid,
                ppid=0,
                name=name,
                exe=exe,
                title=titles.get(pid, ""),
            )

    for pid in titles:
        add_missing(pid)
    for parent_pid in {info.ppid for info in result.values()}:
        add_missing(parent_pid)
    return result


def ensure_process(
    procs: dict[int, ProcInfo], pid: int, title: str = ""
) -> Optional[ProcInfo]:
    """Add a process by PID when enumeration omitted it but it owns audio."""
    if pid in procs:
        return procs[pid]
    exe = _image_path(pid)
    name = os.path.basename(exe)
    if not name:
        return None
    info = ProcInfo(pid=pid, ppid=0, name=name, exe=exe, title=title)
    procs[pid] = info
    return info


def ancestry(pid: int, procs: dict[int, ProcInfo]) -> list[ProcInfo]:
    """Return the process and its parents (nearest first)."""
    chain: list[ProcInfo] = []
    seen: set[int] = set()
    cur = pid
    while cur in procs and cur not in seen:
        seen.add(cur)
        info = procs[cur]
        chain.append(info)
        if info.ppid in seen or info.ppid == cur:
            break
        cur = info.ppid
    return chain


def is_descendant(pid: int, ancestor: int, procs: dict[int, ProcInfo]) -> bool:
    return any(item.pid == ancestor for item in ancestry(pid, procs))


def climb_same_name(pid: int, procs: dict[int, ProcInfo]) -> int:
    info = procs.get(pid)
    if not info:
        return pid
    wanted = info.name.casefold()
    cur = pid
    seen: set[int] = set()
    while cur in procs and cur not in seen:
        seen.add(cur)
        parent = procs[cur].ppid
        parent_info = procs.get(parent)
        if parent_info and parent_info.name.casefold() == wanted:
            cur = parent
        else:
            break
    return cur


def exe_stem(info: ProcInfo) -> str:
    name = os.path.basename(info.exe) if info.exe else info.name
    stem, _ext = os.path.splitext(name)
    return stem or info.name or f"PID {info.pid}"
