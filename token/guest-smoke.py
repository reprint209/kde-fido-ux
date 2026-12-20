#!/usr/bin/env python3
"""Exercise a disposable CanoKey and pam_u2f inside the QEMU guest."""

import argparse
import contextlib
import ctypes as c
import multiprocessing
import os
import pwd
import re
import resource
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOST = "127.0.0.1"
BUSID = "1-1"
PORT = 3240
TIMEOUT = 15
VHCI_TIMEOUT = 3
ORIGIN = "pam://kde-fido-lab"
SERVICE = "kde-fido-token-smoke"
PAM_MODULE = Path("/usr/lib/security/pam_u2f.so")
POLKIT_STATE = Path("/run/polkit-lab/token")

PAM_SUCCESS = 0
PAM_BUF_ERR = 5
PAM_CONV_ERR = 19
PAM_PROMPT_ECHO_OFF = 1
PAM_TEXT_INFO = 4


class PamMessage(c.Structure):
    _fields_ = [("style", c.c_int), ("text", c.c_char_p)]


class PamResponse(c.Structure):
    _fields_ = [("text", c.c_void_p), ("retcode", c.c_int)]


PamConversation = c.CFUNCTYPE(
    c.c_int, c.c_int, c.POINTER(c.POINTER(PamMessage)),
    c.POINTER(c.POINTER(PamResponse)), c.c_void_p,
)


class PamConv(c.Structure):
    _fields_ = [("conversation", PamConversation), ("userdata", c.c_void_p)]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(*args, check=True, timeout=5, stderr=subprocess.DEVNULL):
    return subprocess.run(
        args, check=check, timeout=timeout, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=stderr, text=True,
    )


def wait_for(probe, message, is_alive):
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        require(is_alive(), message + " (process exited)")
        result = probe()
        if result:
            return result
        time.sleep(0.1)
    raise RuntimeError(message + " (timed out)")


def stop(process):
    if process.poll() is None:
        process.kill()
    process.wait()


def imported_port():
    remaining = VHCI_TIMEOUT
    deadline = time.monotonic() + remaining
    waiting = False
    while True:
        status = command("usbip", "port", check=False, timeout=remaining, stderr=subprocess.PIPE)
        if status.returncode == 0:
            break
        errors = status.stderr.splitlines()
        detail = "; ".join(errors) or "no error output"
        message = f"usbip port exited {status.returncode}: {detail}"
        # vhci_hcd can be temporarily unavailable while USB/IP state settles.
        if status.returncode != 1 or errors != [
            "usbip: error: open vhci_driver (is vhci_hcd loaded?)",
            "usbip: error: list imported devices",
        ]:
            raise RuntimeError(message)
        if not waiting:
            print("USB/IP: vhci_hcd not ready; retrying usbip port", flush=True)
            waiting = True
        time.sleep(0.1)
        remaining = deadline - time.monotonic()
        require(remaining > 0, f"vhci_hcd not ready after {VHCI_TIMEOUT} seconds: {message}")

    port = None
    for line in status.stdout.splitlines():
        match = re.match(r"^Port (\d+):", line)
        if match:
            port = match[1]
        if f"usbip://{HOST}:{PORT}/{BUSID}" in line:
            return port
    return None


def discover_key():
    devices = command("fido2-token", "-L").stdout.splitlines()
    if not devices:
        return None
    require(len(devices) == 1, "expected exactly one guest FIDO authenticator")
    match = re.match(
        r"^(/dev/hidraw\d+): vendor=0x20a0, product=0x42d4\b", devices[0], re.IGNORECASE,
    )
    require(match, "the only FIDO authenticator must be the virtual CanoKey")
    return match[1]


def authenticate(state, user, pin, events):
    pam = c.CDLL("libpam.so.0")
    pam.pam_start_confdir.argtypes = [
        c.c_char_p, c.c_char_p, c.POINTER(PamConv), c.c_char_p, c.POINTER(c.c_void_p),
    ]
    pam.pam_authenticate.argtypes = [c.c_void_p, c.c_int]
    pam.pam_end.argtypes = [c.c_void_p, c.c_int]
    libc = c.CDLL("libc.so.6")
    libc.calloc.argtypes = [c.c_size_t, c.c_size_t]
    libc.calloc.restype = c.c_void_p
    libc.strdup.argtypes = [c.c_char_p]
    libc.strdup.restype = c.c_void_p
    libc.free.argtypes = [c.c_void_p]

    @PamConversation
    def converse(count, messages, reply, _userdata):
        if count != 1:
            return PAM_CONV_ERR
        message = messages[0].contents
        kind = (message.style, message.text)
        if kind == (PAM_PROMPT_ECHO_OFF, b"Please enter the PIN: "):
            event = "pin"
        elif kind == (PAM_TEXT_INFO, b"Touch the virtual CanoKey"):
            event = "cue"
        else:
            return PAM_CONV_ERR

        # Linux-PAM frees the response array; pam_u2f owns the PIN reply.
        storage = libc.calloc(1, c.sizeof(PamResponse))
        if not storage:
            return PAM_BUF_ERR
        response = c.cast(storage, c.POINTER(PamResponse))
        if event == "pin":
            response[0].text = libc.strdup(pin)
            if not response[0].text:
                libc.free(storage)
                return PAM_BUF_ERR
        reply[0] = response
        events.send(event)
        return PAM_SUCCESS

    handle = c.c_void_p()
    conversation = PamConv(converse, None)
    status = pam.pam_start_confdir(
        SERVICE.encode(), user.encode(), c.byref(conversation), os.fsencode(state), c.byref(handle),
    )
    if status == PAM_SUCCESS:
        status = pam.pam_authenticate(handle, 0)
        pam.pam_end(handle, status)
    events.send(status)


def register(state, user, pin, hid, blinking, touch):
    setup = subprocess.run(
        ["fido2-token", "-S", hid], check=False, input=(pin + b"\n") * 2, timeout=TIMEOUT,
        start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    require(setup.returncode == 0, "could not set the disposable CTAP2 PIN")
    mapping = state / "u2f_keys"
    with mapping.open("wb") as file, contextlib.ExitStack() as cleanup:
        registration = subprocess.Popen(
            ["pamu2fcfg", "-N", "-u", user, "-o", ORIGIN],
            stdin=subprocess.PIPE, start_new_session=True, stdout=file, stderr=subprocess.DEVNULL,
        )
        cleanup.callback(stop, registration)
        registration.stdin.write(pin + b"\n")
        registration.stdin.close()
        wait_for(blinking, "registration did not reach user presence",
                 lambda: registration.poll() is None)
        touch()
        require(registration.wait(timeout=TIMEOUT) == 0, "pamu2fcfg registration failed")

    entry = mapping.read_text().strip()
    require(entry.startswith(user + ":") and entry.endswith(",+presence+pin"),
            "pamu2fcfg did not produce the expected guest PIN+touch mapping")
    print("PASS: disposable PIN+touch mapping registered", flush=True)
    return mapping


def pam_rule(mapping, pending=""):
    return (
        f"auth required {PAM_MODULE} authfile={mapping} origin={ORIGIN} appid={ORIGIN}"
        f" pinverification=1 userpresence=1 authpending_file={pending} cue"
        " [cue_prompt=Touch the virtual CanoKey]\n"
    )


def check_pam(state, user, pin, mapping, blinking, touch):
    (state / SERVICE).write_text(pam_rule(mapping))
    ctx = multiprocessing.get_context("fork")
    receive, send = ctx.Pipe(duplex=False)
    with receive, send, contextlib.ExitStack() as cleanup:
        worker = ctx.Process(target=authenticate, args=(state, user, pin, send))
        worker.start()
        send.close()
        cleanup.callback(worker.close)
        cleanup.callback(worker.join)
        cleanup.callback(worker.kill)

        require(receive.poll(TIMEOUT) and receive.recv() == "pin",
                "PAM did not request a masked security-key PIN")
        require(receive.poll(TIMEOUT) and receive.recv() == "cue",
                "PAM did not emit the touch cue after the PIN")
        wait_for(blinking, "the token did not wait for touch after PIN submission",
                 worker.is_alive)
        require(not receive.poll(2) and worker.is_alive() and blinking(),
                "the PAM transaction did not remain pending without touch")
        print("PASS: real PAM pending after PIN for two seconds without touch", flush=True)
        touch()
        require(receive.poll(TIMEOUT) and receive.recv() == PAM_SUCCESS,
                "PAM did not succeed after simulated touch")
        worker.join(timeout=TIMEOUT)
        require(worker.exitcode == 0, "PAM test client did not exit cleanly")
        print("PASS: real PAM succeeded after explicit simulated touch", flush=True)


def check_polkit(state, pin, mapping):
    stack = Path("/etc/pam.d/polkit-1")
    original = stack.read_bytes()
    require(original == Path("/opt/polkit-lab/polkit-1").read_bytes(),
            "expected the disposable guest polkit PAM stack")
    (state / "pin").write_bytes(pin)
    try:
        stack.write_text(pam_rule(mapping, state / "pending") + "account required pam_permit.so\n")
        result = subprocess.run(
            ["systemd-run", "--user", "--machine=lab@.host", "--pipe", "--wait",
             "--collect", "--quiet", "--property=RuntimeMaxSec=40s", "/opt/polkit-lab/check"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=45,
        )
        require(result.returncode == 0, "real pkcheck did not authorize the test action")
        print("PASS: real pkcheck authorized the test action after explicit simulated touch",
              flush=True)
    finally:
        stack.write_bytes(original)


def smoke(binary, user, polkit):
    require(not command("fido2-token", "-L").stdout.strip(),
            "disconnect all FIDO authenticators from the disposable guest first")
    command("modprobe", "vhci_hcd")
    require(imported_port() is None, "the virtual CanoKey is already attached")
    with contextlib.ExitStack() as state_cleanup:
        if polkit:
            state = POLKIT_STATE
            state.mkdir(mode=0o700)
            state_cleanup.callback(shutil.rmtree, state)
        else:
            state = Path(state_cleanup.enter_context(
                tempfile.TemporaryDirectory(prefix="kde-fido-", dir="/run"),
            ))
        control = state / "control"

        def blinking():
            return command(binary, "status", "--socket", control).stdout.startswith("blinking=1 ")

        def touch():
            result = command(binary, "touch", "--socket", control).stdout.strip()
            require(result == "touched", "the virtual CanoKey rejected simulated touch")

        with contextlib.ExitStack() as cleanup:
            simulator = subprocess.Popen(
                [binary, "run", "--data", state / "token.lfs",
                 "--socket", control, "--listen", f"{HOST}:{PORT}", "--busid", BUSID],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            cleanup.callback(stop, simulator)
            wait_for(
                lambda: control.is_socket() and "20a0:42d4" in
                command("usbip", "list", "-r", HOST, check=False).stdout.lower(),
                "virtual CanoKey USB/IP export unavailable", lambda: simulator.poll() is None,
            )
            port = None

            def detach(_type, original_error, _traceback):
                try:
                    active_port = port if port is not None else imported_port()
                    if active_port is not None:
                        command("usbip", "detach", "-p", active_port)
                except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                    message = f"could not clean up the virtual CanoKey USB/IP attachment: {error}"
                    if original_error is None:
                        raise RuntimeError(message) from error
                    print(f"FAIL: {message}", file=sys.stderr)

            cleanup.push(detach)
            command("usbip", "attach", "-r", HOST, "-b", BUSID)
            # usbip attach returns before the kernel enumerates the device.
            port = wait_for(imported_port, "could not identify the imported guest USB/IP port",
                            lambda: simulator.poll() is None)
            hid = wait_for(discover_key, "virtual CanoKey HID discovery failed",
                           lambda: simulator.poll() is None)
            info = command("fido2-token", "-I", hid).stdout
            require("clientPin" in info and "FIDO_2_" in info,
                    "the virtual CanoKey did not report CTAP2 PIN support")
            print("PASS: virtual CanoKey discovered with CTAP2 PIN support", flush=True)
            pin = f"{secrets.randbelow(100_000_000):08d}".encode()
            mapping = register(state, user, pin, hid, blinking, touch)
            if polkit:
                check_polkit(state, pin, mapping)
            else:
                check_pam(state, user, pin, mapping, blinking, touch)


def interrupt(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-guest", action="store_true", required=True)
    parser.add_argument("--user", default="nobody", help="guest account for this PAM fixture")
    parser.add_argument("--polkit", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    try:
        virt = command("systemd-detect-virt", "--vm", check=False)
        require(virt.returncode == 0 and virt.stdout.strip() in {"qemu", "kvm"},
                "run inside the disposable QEMU guest")
        require(
            "root=LABEL=POLKITLAB" in Path("/proc/cmdline").read_text().split()
            and Path("/opt/polkit-lab/packages").is_file(),
            "run inside the disposable polkit lab guest booted by guest/lab.py",
        )
        require(os.geteuid() == 0, "guest USB/IP attachment requires guest root")
        binary = args.binary.resolve(strict=True)
        require(os.access(binary, os.X_OK), "canokey-virtual binary is not executable")
        for tool in ("fido2-token", "modprobe", "pamu2fcfg", "usbip"):
            require(shutil.which(tool), f"missing guest command: {tool}")
        require(PAM_MODULE.is_file(), f"missing guest PAM module: {PAM_MODULE}")
        pwd.getpwnam(args.user)
        require(not args.polkit or args.user == "lab", "the polkit fixture requires the lab user")
        with socket.socket() as usbip_port:
            usbip_port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            usbip_port.bind((HOST, PORT))
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        signal.signal(signal.SIGTERM, interrupt)
        smoke(binary, args.user, args.polkit)
    except EOFError:
        parser.exit(1, "FAIL: the PAM client closed its result pipe prematurely\n")
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"FAIL: {error}\n")


if __name__ == "__main__":
    main()
