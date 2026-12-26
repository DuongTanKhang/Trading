"""Windows process identity and cross-process locks."""
import ctypes
import os
from pathlib import Path

class FileLock:
    """An OS lock released automatically on process death. The file is never removed."""
    def __init__(self, path):
        self.path, self.file = Path(path), None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = self.path.open("a+b")
        try:
            f.seek(0, 2)
            if not f.tell():
                f.write(b"0"); f.flush()
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self.file = f
        return True

    def release(self):
        if self.file:
            self.file.close()
            self.file = None


def process_identity(pid):
    """Return creation FILETIME and image, None for dead, or raise for unknown access."""
    if os.name != "nt":
        raise OSError("Windows process identity required")
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    h = k.OpenProcess(0x1000 | 0x100000, False, int(pid))
    if not h:
        if ctypes.get_last_error() == 87:
            return None
        raise OSError("Process identity unavailable")
    try:
        if k.WaitForSingleObject(h, 0) == 0:
            return None
        times = [w.FILETIME() for _ in range(4)]
        size = w.DWORD(32768); buf = ctypes.create_unicode_buffer(size.value)
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in times)) or not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            raise OSError("Process identity unavailable")
        return {"pid": int(pid), "created": (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime,
                "image": os.path.normcase(buf.value)}
    finally:
        k.CloseHandle(h)


def same_process(record, identify=process_identity):
    try:
        current = identify(record["pid"])
        return bool(current and current["created"] == record["created"] and current["image"] == record["image"])
    except (OSError, KeyError, TypeError, ValueError):
        return False


def identity_state(record, identify=process_identity):
    """Unknown access must never be treated as proof that a process is dead."""
    try:
        current = identify(record["pid"])
        if current is None:return "dead"
        if current["created"] != record["created"] or current["image"] != record["image"]:return "reused"
        return "alive"
    except (OSError, KeyError, TypeError, ValueError):
        return "unknown"

def terminal_process_running(executable):
    """Check only terminal64.exe images against the configured path. Return None if unknown."""
    if os.name != "nt":return None
    from ctypes import wintypes as w
    from pathlib import Path
    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD),
                    ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                    ("pcPriClassBase", w.LONG), ("dwFlags", w.DWORD), ("szExeFile", w.WCHAR * 260)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:return None
    expected = os.path.normcase(str(Path(executable).resolve()))
    unknown = False
    try:
        entry = Entry(); entry.dwSize = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(handle, ctypes.byref(entry))
        if not more:return None
        while more:
            if entry.szExeFile.casefold() == "terminal64.exe":
                try:
                    identity = process_identity(entry.th32ProcessID)
                    if identity and identity["image"] == expected:return True
                except OSError:unknown = True
            more = kernel.Process32NextW(handle, ctypes.byref(entry))
        return None if unknown else False
    finally:kernel.CloseHandle(handle)
