"""Bounded asynchronous subprocess execution with process-tree cleanup."""
import asyncio
import ctypes
import os
import signal
import sys
from ctypes import wintypes

_LIMIT = 1024 * 1024


class _Job:
    def __init__(self):
        self.handle = None
        if os.name != "nt":
            return
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]
        class Io(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]
        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Io), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        self.kernel = kernel
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # Kill children when the job handle closes.
        if not kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())

    def assign(self, pid):
        if self.handle:
            process = self.kernel.OpenProcess(0x0100 | 0x0001, False, pid)
            if not process:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not self.kernel.AssignProcessToJobObject(self.handle, process):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                self.kernel.CloseHandle(process)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


async def run_process(argv, cwd, env, stdin, timeout, cancelled, progress):
    job = _Job()
    proc = None
    try:
        # The Windows bootstrap cannot launch the provider until it is inside the job.
        command = argv
        if os.name == "nt":
            bootstrap = "import os,subprocess,sys; gate=os.read(0,1); sys.exit(125) if gate != b'\\x01' else None; p=subprocess.Popen(sys.argv[1:], stdin=0); sys.exit(p.wait())"
            # A Windows venv executable is a launcher and may spawn its interpreter
            # before assignment. Gate the native interpreter itself.
            command = [sys._base_executable, "-I", "-S", "-c", bootstrap, *argv]
        proc = await asyncio.create_subprocess_exec(*command, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE if stdin is not None or os.name == "nt" else asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=os.name != "nt")
        try:
            job.assign(proc.pid)
        except BaseException:
            proc.kill()
            await proc.wait()
            raise
        async def read(stream):
            data = bytearray()
            head = _LIMIT // 32
            while True:
                chunk = await stream.read(8192)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > _LIMIT:
                    # Keep initial session metadata and terminal events on long runs.
                    del data[head:head + len(data) - _LIMIT]
                    data[head - 1] = 10
                progress(chunk.decode("utf-8", errors="replace"))
            return data.decode("utf-8", errors="replace")
        readers = [asyncio.create_task(read(proc.stdout)), asyncio.create_task(read(proc.stderr))]
        async def write():
            if stdin is not None or os.name == "nt":
                try:
                    proc.stdin.write((b"\x01" if os.name == "nt" else b"") + (stdin or b""))
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    proc.stdin.close()
        writer = asyncio.create_task(write())
        deadline = asyncio.get_running_loop().time() + timeout
        state = "completed"
        while proc.returncode is None:
            if await cancelled():
                state = "cancelled"
                break
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                state = "timed_out"
                break
            try:
                await asyncio.wait_for(proc.wait(), min(0.1, remaining))
            except asyncio.TimeoutError:
                pass
        if state != "completed":
            if os.name == "nt":
                job.close()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            await proc.wait()
        # Descendants can retain pipes after their parent exits.
        if os.name == "nt":
            job.close()
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await writer
        stdout, stderr = await asyncio.gather(*readers)
        return stdout, stderr, proc.returncode, state
    finally:
        if proc and proc.returncode is None:
            if os.name == "nt":
                job.close()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            await proc.wait()
        job.close()
