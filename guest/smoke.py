#!/usr/bin/env python3
"""Verify a fresh stock or candidate challenge from the host."""

import argparse
from pathlib import Path
import subprocess
import sys
import time


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("run", help="name of an already booted lab guest")
args = parser.parse_args()
lab = [sys.executable, str(Path(__file__).with_name("lab.py")), "--run", args.run]


def command(*args, **kwargs):
    return subprocess.run([*lab, *args], check=True, text=True, **kwargs)


def require_pending(check, event):
    if check.poll() is not None:
        stdout, stderr = check.communicate()
        raise RuntimeError(f"pkcheck exited {check.returncode} before {event}: {stdout}{stderr}")


def wait_for(check, event):
    until = time.monotonic() + 30
    while time.monotonic() < until:
        require_pending(check, event)
        seen = command(
            "exec", "/opt/polkit-lab/events", capture_output=True
        ).stdout.splitlines()
        if event in seen:
            return
        time.sleep(0.25)
    raise RuntimeError(f"Guest did not reach {event}")


command("exec", "/opt/polkit-lab/scenario", "fallback")
with subprocess.Popen(
    [*lab, "check"],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
) as check:
    try:
        wait_for(check, "pin")
        time.sleep(1)
        command("screen", "01-pin")
        # A masking regression must not expose the fixture PIN in the screenshot.
        command("key", "1", "2", "3", "4")
        command("screen", "02-pin-masked")
        command("key", *["backspace"] * 4)
        command("key", input="2 4 6 8")
        command("key", "ret")

        wait_for(check, "touch")
        time.sleep(0.5)
        command("screen", "03-touch")
        require_pending(check, "simulated touch")
        command("exec", "touch", "/run/polkit-lab/advance")

        wait_for(check, "password")
        time.sleep(0.5)
        command("screen", "04-password")
        require_pending(check, "fresh password")
        command("key", input="l a b p a s s ret")

        stdout, stderr = check.communicate(timeout=15)
        if check.returncode:
            raise RuntimeError(f"pkcheck exited {check.returncode}: {stdout}{stderr}")
        command("screen", "05-authorized")
        print("PASS: real pkcheck authorized the fresh test action after PIN → touch cue → password.")
    finally:
        if check.poll() is None:
            check.terminate()
