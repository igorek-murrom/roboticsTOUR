"""Supervise interactive app and diagnostic camera processes over SSH."""

import fcntl
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import sys
import time


LEASE_TIMEOUT = 8.0
STOP_TIMEOUT = 3.0


def signal_group(process, signum):
    try:
        os.killpg(process.pid, signum)
    except ProcessLookupError:
        return False
    return True


def stop_group(process):
    if not signal_group(process, signal.SIGTERM):
        process.wait()
        return
    deadline = time.monotonic() + STOP_TIMEOUT
    while time.monotonic() < deadline:
        process.poll()
        if not signal_group(process, 0):
            return
        time.sleep(0.05)
    signal_group(process, signal.SIGKILL)
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        print("Process is still unresponsive after SIGKILL.", file=sys.stderr, flush=True)


def read_heartbeat(fd):
    # A final newline and EOF can arrive together on a dropped link.
    received = False
    for _ in range(8):
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            break
        if not chunk:
            return received, True
        received |= b"\n" in chunk
    return received, False


def supervise(runner, arguments, control):
    reason = None
    process = None

    def request_stop(signum, _frame):
        nonlocal reason
        reason = "SSH session ended" if signum == signal.SIGHUP else "Stop requested"

    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, request_stop)

    heartbeat_fd = sys.stdin.fileno()
    os.set_blocking(heartbeat_fd, False)
    with selectors.DefaultSelector() as events:
        events.register(heartbeat_fd, selectors.EVENT_READ, "heartbeat")
        events.register(control, selectors.EVENT_READ, "control")
        deadline = time.monotonic() + LEASE_TIMEOUT
        try:
            while reason is None:
                if process is not None and (result := process.poll()) is not None:
                    return result if result >= 0 else 128 - result

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    reason = "Heartbeat timed out"
                    break

                heartbeat = False
                for event, _ in events.select(timeout=min(remaining, 0.2)):
                    if event.data == "control":
                        if control.recv(32) == b"stop":
                            reason = "Stop requested"
                    else:
                        heartbeat, closed = read_heartbeat(heartbeat_fd)
                        if closed:
                            reason = "SSH input closed"

                if heartbeat and reason is None:
                    deadline = time.monotonic() + LEASE_TIMEOUT
                    if process is None:
                        if arguments[0] == "app":
                            # The lease already holds .debug.lock. The service will wait for it on restart.
                            service = ["systemctl", "--user"]
                            if subprocess.run([*service, "is-active", "--quiet", "robot.service"]).returncode == 0:
                                subprocess.run([*service, "kill", "--signal=SIGTERM", "robot.service"])
                            arguments = ["debug-app", *arguments[1:]]
                        # The program does not share the control channel on stdin.
                        process = subprocess.Popen(
                            [runner, *arguments],
                            stdin=subprocess.DEVNULL,
                            start_new_session=True,
                        )
        finally:
            if process is not None:
                stop_group(process)

    print(f"{reason}.", file=sys.stderr, flush=True)
    return 0 if reason == "Stop requested" else 1


def lease_paths(mode):
    name = ".debug" if mode == "app" else ".camera-debug"
    return Path(f"{name}.lock"), Path(f"{name}.sock")


def start(runner, arguments):
    mode = arguments[0]
    lock_path, socket_path = lease_paths(mode)
    with lock_path.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"The {mode} debug lease is already in use.", file=sys.stderr)
            return 1

        socket_path.unlink(missing_ok=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as control:
            control.bind(str(socket_path))
            try:
                return supervise(runner, arguments, control)
            finally:
                socket_path.unlink(missing_ok=True)


def stop(mode="app"):
    lock_path, socket_path = lease_paths(mode)
    with lock_path.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return 0
        except BlockingIOError:
            pass

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as control:
        control.settimeout(1)
        # A concurrent start can acquire the lock just before binding the socket.
        for _ in range(10):
            try:
                control.sendto(b"stop", str(socket_path))
                return 0
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(0.05)
    print(f"The {mode} debug control socket is unavailable.", file=sys.stderr)
    return 1


def main():
    runner = Path(__file__).resolve().with_name("run")
    os.umask(0o077)
    os.chdir(Path.home() / "robot")
    if sys.argv[1:] in (["stop"], ["stop", "app"], ["stop", "camera"]):
        return stop(sys.argv[2] if len(sys.argv) > 2 else "app")
    if len(sys.argv) > 2 and sys.argv[1] == "start" and sys.argv[2] in {"app", "camera"}:
        return start(runner, sys.argv[2:])
    print("Usage: lease.py start app|camera [ARGS...] | stop [app|camera]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
