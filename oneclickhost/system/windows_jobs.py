"""Ownership and cleanup for child processes using Windows Job Objects."""
import ctypes
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

class _WinBasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]

class _WinIoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]

class _WinExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _WinBasicLimitInformation), ("IoInfo", _WinIoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]

class _WinStartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32), ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p), ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_uint32), ("dwY", ctypes.c_uint32),
        ("dwXSize", ctypes.c_uint32), ("dwYSize", ctypes.c_uint32),
        ("dwXCountChars", ctypes.c_uint32), ("dwYCountChars", ctypes.c_uint32),
        ("dwFillAttribute", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
        ("wShowWindow", ctypes.c_uint16), ("cbReserved2", ctypes.c_uint16),
        ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
        ("hStdInput", ctypes.c_void_p), ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]

class _WinStartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", _WinStartupInfo), ("lpAttributeList", ctypes.c_void_p)]

class _WinProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", ctypes.c_void_p), ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_uint32), ("dwThreadId", ctypes.c_uint32),
    ]

class WindowsJobProcess:
    """A child process created directly inside a private kill-on-close Job Object."""

    JOB_LIST_ATTRIBUTE = 0x0002000D
    HANDLE_LIST_ATTRIBUTE = 0x00020002
    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    CREATE_NO_WINDOW = 0x08000000
    EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    CREATE_UNICODE_ENVIRONMENT = 0x00000400
    STARTF_USESTDHANDLES = 0x00000100
    HANDLE_FLAG_INHERIT = 0x00000001
    WAIT_OBJECT_0 = 0
    WAIT_TIMEOUT = 258
    WAIT_FAILED = 0xFFFFFFFF
    INFINITE = 0xFFFFFFFF

    def __init__(self, process_handle: int, job_handle: int, pid: int, stdout: Any, stdin: Any = None) -> None:
        self._process_handle = process_handle
        self._job_handle = job_handle
        self.pid = pid
        self.stdout = stdout
        self.stdin = stdin
        self.returncode: int | None = None
        self._lock = threading.RLock()
        self._closed = False
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        self._kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._kernel32.GetExitCodeProcess.restype = ctypes.c_int
        self._kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._kernel32.TerminateProcess.restype = ctypes.c_int
        self._kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._kernel32.TerminateJobObject.restype = ctypes.c_int
        self._kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        self._kernel32.CloseHandle.restype = ctypes.c_int

    @classmethod
    def start(
        cls, executable: Path, arguments: list[str], cwd: Path, env: dict[str, str],
        *, keep_stdin_open: bool = False,
    ) -> "WindowsJobProcess":
        if os.name != "nt":
            raise OSError("Windows Job Objects are available only on Windows.")
        import msvcrt
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        HANDLE = ctypes.c_void_p

        class SecurityAttributes(ctypes.Structure):
            _fields_ = [("nLength", ctypes.c_uint32), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", ctypes.c_int)]

        def fail(operation: str) -> OSError:
            code = ctypes.get_last_error()
            return OSError(code, f"{operation} failed (Windows error {code}).")

        def close(value: Any) -> None:
            if value:
                kernel32.CloseHandle(HANDLE(value))

        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.CreateJobObjectW.restype = HANDLE
        kernel32.SetInformationJobObject.argtypes = [HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetInformationJobObject.restype = ctypes.c_int
        kernel32.CreatePipe.argtypes = [ctypes.POINTER(HANDLE), ctypes.POINTER(HANDLE), ctypes.POINTER(SecurityAttributes), ctypes.c_uint32]
        kernel32.CreatePipe.restype = ctypes.c_int
        kernel32.SetHandleInformation.argtypes = [HANDLE, ctypes.c_uint32, ctypes.c_uint32]
        kernel32.SetHandleInformation.restype = ctypes.c_int
        kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(SecurityAttributes), ctypes.c_uint32, ctypes.c_uint32, HANDLE]
        kernel32.CreateFileW.restype = HANDLE
        kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_size_t)]
        kernel32.InitializeProcThreadAttributeList.restype = ctypes.c_int
        kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t)]
        kernel32.UpdateProcThreadAttribute.restype = ctypes.c_int
        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel32.DeleteProcThreadAttributeList.restype = None
        kernel32.CreateProcessW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(_WinProcessInformation)]
        kernel32.CreateProcessW.restype = ctypes.c_int

        job = 0
        read_pipe = HANDLE()
        write_pipe = HANDLE()
        stdin_handle = 0
        stdin_parent_handle = 0
        process_info = _WinProcessInformation()
        attributes_buffer: Any = None
        attribute_pointer = ctypes.c_void_p()
        attributes_initialized = False
        stdout = None
        stdin = None
        transferred = False
        try:
            job_value = kernel32.CreateJobObjectW(None, None)
            if not job_value:
                raise fail("CreateJobObjectW")
            job = int(job_value)
            limits = _WinExtendedLimitInformation()
            limits.BasicLimitInformation.LimitFlags = cls.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(
                HANDLE(job), cls.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(limits), ctypes.sizeof(limits),
            ):
                raise fail("SetInformationJobObject")

            security = SecurityAttributes(ctypes.sizeof(SecurityAttributes), None, 1)
            if not kernel32.CreatePipe(ctypes.byref(read_pipe), ctypes.byref(write_pipe), ctypes.byref(security), 0):
                raise fail("CreatePipe")
            if not kernel32.SetHandleInformation(read_pipe, cls.HANDLE_FLAG_INHERIT, 0):
                raise fail("SetHandleInformation")
            if keep_stdin_open:
                stdin_pipe_read = HANDLE()
                stdin_pipe_write = HANDLE()
                if not kernel32.CreatePipe(
                    ctypes.byref(stdin_pipe_read), ctypes.byref(stdin_pipe_write), ctypes.byref(security), 0,
                ):
                    raise fail("CreatePipe(stdin)")
                if not kernel32.SetHandleInformation(stdin_pipe_write, cls.HANDLE_FLAG_INHERIT, 0):
                    close(stdin_pipe_read.value)
                    close(stdin_pipe_write.value)
                    raise fail("SetHandleInformation(stdin)")
                stdin_handle = int(stdin_pipe_read.value)
                stdin_parent_handle = int(stdin_pipe_write.value)
            else:
                stdin_value = kernel32.CreateFileW("NUL", 0x80000000, 0x00000001 | 0x00000002, ctypes.byref(security), 3, 0x00000080, None)
                if not stdin_value or int(stdin_value) == ctypes.c_void_p(-1).value:
                    raise fail("CreateFileW(NUL)")
                stdin_handle = int(stdin_value)

            attribute_size = ctypes.c_size_t()
            kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(attribute_size))
            if not attribute_size.value:
                raise fail("InitializeProcThreadAttributeList(size)")
            attributes_buffer = ctypes.create_string_buffer(attribute_size.value)
            attribute_pointer = ctypes.cast(attributes_buffer, ctypes.c_void_p)
            if not kernel32.InitializeProcThreadAttributeList(attribute_pointer, 2, 0, ctypes.byref(attribute_size)):
                raise fail("InitializeProcThreadAttributeList")
            attributes_initialized = True

            job_list = (HANDLE * 1)(HANDLE(job))
            inherited_handles = (HANDLE * 2)(HANDLE(stdin_handle), write_pipe)
            if not kernel32.UpdateProcThreadAttribute(
                attribute_pointer, 0, cls.JOB_LIST_ATTRIBUTE,
                ctypes.cast(job_list, ctypes.c_void_p), ctypes.sizeof(job_list), None, None,
            ):
                raise fail("UpdateProcThreadAttribute(JOB_LIST)")
            if not kernel32.UpdateProcThreadAttribute(
                attribute_pointer, 0, cls.HANDLE_LIST_ATTRIBUTE,
                ctypes.cast(inherited_handles, ctypes.c_void_p), ctypes.sizeof(inherited_handles), None, None,
            ):
                raise fail("UpdateProcThreadAttribute(HANDLE_LIST)")

            startup = _WinStartupInfoEx()
            startup.StartupInfo.cb = ctypes.sizeof(_WinStartupInfoEx)
            startup.StartupInfo.dwFlags = cls.STARTF_USESTDHANDLES
            startup.StartupInfo.hStdInput = HANDLE(stdin_handle)
            startup.StartupInfo.hStdOutput = write_pipe
            startup.StartupInfo.hStdError = write_pipe
            startup.lpAttributeList = attribute_pointer
            command = subprocess.list2cmdline([str(executable), *arguments])
            command_buffer = ctypes.create_unicode_buffer(command)
            environment_text = "\0".join(f"{key}={value}" for key, value in sorted(env.items(), key=lambda item: item[0].casefold())) + "\0\0"
            environment_buffer = ctypes.create_unicode_buffer(environment_text)
            flags = cls.CREATE_NO_WINDOW | cls.EXTENDED_STARTUPINFO_PRESENT | cls.CREATE_UNICODE_ENVIRONMENT
            if not kernel32.CreateProcessW(
                str(executable), command_buffer, None, None, 1, flags,
                ctypes.cast(environment_buffer, ctypes.c_void_p), str(cwd),
                ctypes.byref(startup), ctypes.byref(process_info),
            ):
                raise fail("CreateProcessW in Job Object")

            close(write_pipe.value)
            write_pipe = HANDLE()
            close(stdin_handle)
            stdin_handle = 0
            kernel32.CloseHandle(process_info.hThread)
            process_info.hThread = None
            descriptor = msvcrt.open_osfhandle(int(read_pipe.value), os.O_RDONLY | os.O_BINARY)
            read_pipe = HANDLE()
            stdout = os.fdopen(descriptor, "r", encoding="utf-8", errors="replace", buffering=1)
            if stdin_parent_handle:
                stdin_descriptor = msvcrt.open_osfhandle(
                    stdin_parent_handle, os.O_WRONLY | os.O_BINARY,
                )
                stdin_parent_handle = 0
                stdin = os.fdopen(stdin_descriptor, "wb", buffering=0)
            instance = cls(int(process_info.hProcess), job, int(process_info.dwProcessId), stdout, stdin)
            process_info.hProcess = None
            job = 0
            transferred = True
            return instance
        except BaseException:
            if process_info.hProcess:
                kernel32.TerminateProcess(process_info.hProcess, 1)
                kernel32.WaitForSingleObject(process_info.hProcess, 3000)
                close(process_info.hProcess)
            if stdout is not None:
                stdout.close()
            if stdin is not None:
                stdin.close()
            raise
        finally:
            if attributes_initialized:
                kernel32.DeleteProcThreadAttributeList(attribute_pointer)
            close(read_pipe.value)
            close(write_pipe.value)
            close(stdin_handle)
            close(stdin_parent_handle)
            if job:
                close(job)
            if process_info.hThread:
                close(process_info.hThread)

    def poll(self) -> int | None:
        with self._lock:
            if self.returncode is not None:
                return self.returncode
            result = self._kernel32.WaitForSingleObject(ctypes.c_void_p(self._process_handle), 0)
            if result == self.WAIT_TIMEOUT:
                return None
            code = ctypes.c_uint32()
            if result == self.WAIT_FAILED or not self._kernel32.GetExitCodeProcess(ctypes.c_void_p(self._process_handle), ctypes.byref(code)):
                raise OSError(ctypes.get_last_error(), "Could not query Cloudflared process status.")
            self.returncode = int(code.value)
            return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        milliseconds = self.INFINITE if timeout is None else max(0, min(0xFFFFFFFE, int(timeout * 1000)))
        result = self._kernel32.WaitForSingleObject(ctypes.c_void_p(self._process_handle), milliseconds)
        if result == self.WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired("cloudflared", timeout)
        if result == self.WAIT_FAILED:
            raise OSError(ctypes.get_last_error(), "Could not wait for Cloudflared to stop.")
        value = self.poll()
        return int(value if value is not None else 1)

    def terminate(self) -> None:
        with self._lock:
            if self.poll() is None and not self._kernel32.TerminateProcess(ctypes.c_void_p(self._process_handle), 1):
                raise OSError(ctypes.get_last_error(), "Could not stop Cloudflared.")

    def kill_tree(self) -> None:
        with self._lock:
            if self._job_handle and not self._kernel32.TerminateJobObject(ctypes.c_void_p(self._job_handle), 1):
                raise OSError(ctypes.get_last_error(), "Could not stop the site process Job Object.")

    def close_job(self) -> None:
        with self._lock:
            if self._job_handle:
                self._kernel32.CloseHandle(ctypes.c_void_p(self._job_handle))
                self._job_handle = 0

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.close_job()
            if self._process_handle:
                self._kernel32.CloseHandle(ctypes.c_void_p(self._process_handle))
                self._process_handle = 0
            if self.stdout is not None:
                try:
                    self.stdout.close()
                except OSError:
                    pass
            if self.stdin is not None:
                try:
                    self.stdin.close()
                except OSError:
                    pass
