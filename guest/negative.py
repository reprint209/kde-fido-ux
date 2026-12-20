#!/usr/bin/env python3
"""Verify cancellation, retry and early Enter in a candidate guest."""

import argparse
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
import time


FIXTURE = "/opt/polkit-lab"
# These qcodes answer the scripted PAM fixture, never a real credential prompt.
PIN = "2 4 6 8 ret"
PASSWORD = "l a b p a s s ret"


def verify(run):
    lab = [sys.executable, str(Path(__file__).with_name("lab.py")), "--run", run]

    def command(*args, **kwargs):
        return subprocess.run([*lab, *args], check=True, text=True, timeout=10, **kwargs)

    def select(mode):
        command("exec", f"{FIXTURE}/scenario", mode)

    def events():
        return tuple(command("exec", f"{FIXTURE}/events", capture_output=True).stdout.splitlines())

    def expect_events(*expected):
        seen = events()
        if seen != expected:
            raise RuntimeError(f"Expected PAM events {expected}, saw {seen}")

    def pending(check):
        if check.poll() is not None:
            raise RuntimeError(f"pkcheck exited {check.returncode} while awaiting input")

    def wait_for(check, *expected):
        until = time.monotonic() + 30
        while time.monotonic() < until:
            pending(check)
            seen = events()
            if seen == expected:
                # The fixture records a request before the dialog has painted it.
                time.sleep(1)
                pending(check)
                expect_events(*expected)
                return
            if seen != expected[:len(seen)]:
                raise RuntimeError(f"Expected PAM events {expected}, saw {seen}")
            time.sleep(0.1)
        raise RuntimeError(f"Timed out waiting for PAM events {expected}")

    def expect_result(check, *expected):
        _, error = check.communicate(timeout=15)
        status = check.returncode
        if status not in expected:
            raise RuntimeError(f"Expected pkcheck exit {expected}, got {status}")
        # A lab transport error can also exit 1. Check pkcheck's diagnostic in the C locale.
        if status == 1 and error.strip() != b"Not authorized.":
            raise RuntimeError("Exit 1 did not come with pkcheck's authorization denial")
        return status

    @contextmanager
    def challenge(mode):
        select(mode)
        with subprocess.Popen([*lab, "check"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as check:
            try:
                yield check
            finally:
                if check.poll() is None:
                    try:
                        command("key", "esc")
                        check.wait(timeout=5)
                    except (OSError, subprocess.SubprocessError):
                        check.terminate()

    print("Cancel at PIN after simulated removal, then explicitly restart.", flush=True)
    with challenge("pin-touch") as check:
        wait_for(check, "pin")
        # Switch the mode for the next PAM session without starting a new check.
        select("password")
        wait_for(check)
        command("screen", "negative-pin-after-removal")
        command("key", input="x esc")
        # pkcheck reports either unauthorized or dismissed; both deny the action.
        denied = expect_result(check, 1, 3)
        expect_events()
        command("screen", "negative-cancelled")
    with challenge("password") as check:
        wait_for(check, "password")
        command("screen", "negative-password-restart")
        command("key", input=PASSWORD)
        expect_result(check, 0)
        expect_events("password")
    print(f"PASS: cancelled pkcheck exited {denied}; fresh password-only pkcheck exited 0.")

    print("Reject a wrong password and retry within the same pkcheck.", flush=True)
    with challenge("password") as check:
        wait_for(check, "password")
        command("key", input="x ret")
        wait_for(check, "password", "password")
        command("screen", "negative-password-retry")
        command("key", input=PASSWORD)
        expect_result(check, 0)
        expect_events("password", "password")
    print("PASS: PAM requested a second password; fresh input authorized the same pkcheck.")

    print("Send duplicate Enter while the touch gate is closed.", flush=True)
    with challenge("fallback") as check:
        wait_for(check, "pin")
        command("key", input=PIN)
        wait_for(check, "pin", "touch")
        command("key", "ret", "ret")
        wait_for(check, "pin", "touch")
        command("exec", "touch", "/run/polkit-lab/advance")
        wait_for(check, "pin", "touch", "password")
        command("screen", "negative-password-after-touch")
        command("key", input=PASSWORD)
        expect_result(check, 0)
        expect_events("pin", "touch", "password")
    print("PASS: PAM recorded only PIN, touch, password; fresh input authorized pkcheck.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="name of a fresh lab guest booted with start --candidate")
    args = parser.parse_args()
    try:
        verify(args.run)
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    except subprocess.SubprocessError:
        parser.exit(1, "FAIL: a lab command failed or timed out\n")


if __name__ == "__main__":
    main()
