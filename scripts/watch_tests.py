"""Bound silent macOS pytest startup, collection and shutdown without retrying the suite."""

from __future__ import annotations

import faulthandler
import os
import runpy
import signal
import subprocess
import sys
import tempfile
import time


def _run_worker() -> None:
    # Register before importing pytest or any plugin. The observer's log
    # remains available during capture, collection and interpreter shutdown.
    fd = int(os.environ.pop("OPENSKYDIVE_CI_TRACE_FD"))
    os.set_inheritable(fd, False)
    faulthandler.register(signal.SIGUSR1, file=fd, all_threads=True)
    runpy.run_module("pytest", run_name="__main__", alter_sys=True)


def _stop_group(child, grace: float) -> None:
    """Signal only the test worker's group and stop as soon as it has exited."""
    if child.poll() is not None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(child.pid, sig)
        except (ProcessLookupError, PermissionError):
            # Exit can race a signal. Darwin can report EPERM for a group
            # whose only member has exited but is still waiting to be reaped.
            if child.poll() is None:
                raise
            return
        try:
            child.wait(timeout=grace if sig == signal.SIGTERM else None)
            return
        except subprocess.TimeoutExpired:
            continue


def watch(args: list[str], *, silence: float = 240, grace: float = 3, tick: float = .25,
          startup: float | None = None) -> int:
    if os.name != "posix" or args[:2] != ["-m", "pytest"]:
        raise ValueError("Expected a POSIX pytest invocation")
    command = [sys.executable, "-u", "-m", "scripts.watch_tests", "--worker", *args[2:]]
    # A pipe may never reach EOF if another process retains the descriptor.
    # pread drains the log without moving the writer's file position.
    with tempfile.TemporaryFile() as output:
        offset = 0
        progress = time.monotonic()

        def drain():
            nonlocal offset, progress
            while chunk := os.pread(output.fileno(), 65536, offset):
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                offset += len(chunk)
                progress = time.monotonic()

        fd = output.fileno()
        env = dict(os.environ, OPENSKYDIVE_CI_TRACE_FD=str(fd))
        with subprocess.Popen(command, start_new_session=True, stdout=output, stderr=subprocess.STDOUT,
                              pass_fds=(fd,), env=env) as child:
            try:
                while child.poll() is None:
                    drain()
                    limit = startup if startup is not None and not offset else silence
                    if time.monotonic() - progress >= limit:
                        print(f"\nNo pytest output for {limit:g}s. Requesting a traceback.", flush=True)
                        child.send_signal(signal.SIGUSR1)
                        time.sleep(grace)
                        drain()
                        return 124
                    time.sleep(tick)
                drain()
                return child.returncode
            finally:
                if child.returncode is None:
                    _stop_group(child, grace)
                    drain()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        del sys.argv[1]
        _run_worker()
    else:
        raise SystemExit(watch(sys.argv[1:]))
