"""Agrupa un trabajador y sus descendientes con un Job Object de Windows."""

import ctypes
from contextlib import contextmanager
from ctypes import wintypes
from time import sleep


class _Accounting(ctypes.Structure):
    _fields_ = [(name, ctypes.c_longlong) for name in (
        "user_time", "kernel_time", "period_user_time", "period_kernel_time")]
    _fields_ += [(name, wintypes.DWORD) for name in (
        "page_faults", "total_processes", "active_processes", "terminated_processes")]


@contextmanager
def windows_job():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreateJobObjectW": (wintypes.HANDLE, (wintypes.LPVOID, wintypes.LPCWSTR)),
        "AssignProcessToJobObject": (wintypes.BOOL, (wintypes.HANDLE, wintypes.HANDLE)),
        "TerminateJobObject": (wintypes.BOOL, (wintypes.HANDLE, wintypes.UINT)),
        "QueryInformationJobObject": (wintypes.BOOL, (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                      wintypes.DWORD, wintypes.LPDWORD)),
        "CloseHandle": (wintypes.BOOL, (wintypes.HANDLE,)),
    }
    for name, (result, args) in signatures.items():
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, args
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    attached = False

    def attach(process):
        nonlocal attached
        if not kernel.AssignProcessToJobObject(job, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        attached = True

    try:
        yield attach
    finally:
        try:
            if attached:
                if not kernel.TerminateJobObject(job, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
                accounting = _Accounting()
                while True:
                    if not kernel.QueryInformationJobObject(job, 1, ctypes.byref(accounting),
                                                            ctypes.sizeof(accounting), None):
                        raise ctypes.WinError(ctypes.get_last_error())
                    if not accounting.active_processes:
                        break
                    sleep(0.02)
        finally:
            kernel.CloseHandle(job)
