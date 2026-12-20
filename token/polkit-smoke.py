#!/usr/bin/env python3
"""Verify that the KDE polkit challenge needs both a virtual PIN and touch."""

import argparse
import base64
from pathlib import Path
import re
import subprocess
import sys
import time


STATE = "/run/polkit-lab/token"
BINARY = "/mnt/lab-input/payload/canokey-virtual"


def smoke(lab, run):
    lab = [sys.executable, str(lab), "--run", run]

    def command(*args, check=True, **kwargs):
        return subprocess.run(
            [*lab, *args], check=check, capture_output=True, timeout=10, **kwargs,
        )

    # Send the current guest runner as code. The PIN is generated in the guest.
    source = base64.b64encode(Path(__file__).with_name("guest-smoke.py").read_bytes()).decode()
    guest = [
        "exec", "python3", "-c",
        "import base64, sys; source = sys.argv.pop(1); "
        "exec(compile(base64.b64decode(source), 'guest-smoke.py', 'exec'))",
        source, "--disposable-guest", "--user", "lab", "--polkit", BINARY,
    ]
    with subprocess.Popen([*lab, *guest], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as runner:
        def pending():
            if runner.poll() is not None:
                # The guest runner reports only verdicts and fixed error messages.
                output, error = runner.communicate()
                raise RuntimeError((output + error).decode().strip() or
                                   "guest runner exited before simulated touch")

        def wait_for(probe, message):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                pending()
                if probe():
                    return
                time.sleep(0.1)
            raise RuntimeError(message)

        def blinking():
            status = command("exec", BINARY, "status", "--socket", f"{STATE}/control", check=False)
            return status.stdout.startswith(b"blinking=1 ")

        def screen(name):
            print(command("screen", f"token-{name}").stdout.decode().strip())

        try:
            wait_for(lambda: command("exec", "test", "-f", f"{STATE}/pending",
                                     check=False).returncode == 0,
                     "pkcheck did not reach PAM authentication")
            pin = command("exec", "cat", f"{STATE}/pin").stdout
            if re.fullmatch(rb"[0-9]{8}", pin) is None:
                raise RuntimeError("guest did not provide an eight-digit test PIN")
            time.sleep(0.5)
            screen("pin")
            # Capture masking with dummy input so a display regression cannot record the PIN.
            command("key", "1", "2", "3", "4")
            time.sleep(0.3)
            screen("pin-masked")
            command("key", *["backspace"] * 4)
            # Do not place the PIN in process arguments or output.
            command("key", input=b" ".join(bytes([digit]) for digit in pin))
            command("key", "ret")

            wait_for(blinking, "virtual token did not wait for touch after PIN submission")
            time.sleep(2)
            pending()
            if not blinking():
                raise RuntimeError("virtual token stopped waiting before simulated touch")
            screen("touch")
            print("PASS: real pkcheck and token stayed pending for two seconds after PIN")
            touched = command("exec", BINARY, "touch", "--socket", f"{STATE}/control")
            if touched.stdout.strip() != b"touched":
                raise RuntimeError("virtual CanoKey rejected simulated touch")
            output, error = runner.communicate(timeout=20)
            sys.stdout.write(output.decode())
            if runner.returncode:
                raise RuntimeError(error.decode().strip() or "guest polkit test failed")
            screen("authorized")
        finally:
            if runner.poll() is None:
                # Cancel the guest-side conversation before ending the host waiter.
                try:
                    command("key", "esc", check=False)
                    runner.wait(timeout=50)
                except subprocess.SubprocessError:
                    runner.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="name of an already booted lab guest")
    parser.add_argument("--lab", type=Path,
                        default=Path(__file__).resolve().parents[1] / "guest/lab.py")
    args = parser.parse_args()
    try:
        smoke(args.lab, args.run)
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    except subprocess.SubprocessError:
        parser.exit(1, "FAIL: a lab command failed or timed out\n")


if __name__ == "__main__":
    main()
