#!/usr/bin/env python3
"""Build and control an offline Plasma Wayland guest using rootless Podman."""

import argparse
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time


SOURCE = Path(__file__).resolve().parent
CACHE_ROOT = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "kde-fido-ux"
CACHE = (Path(os.environ.get("KDE_FIDO_LAB_CACHE") or CACHE_ROOT) / "guest").resolve()
STORAGE = CACHE / "podman"
PODMAN = ["podman", "--root", str(STORAGE / "graph"), "--runroot", str(STORAGE / "run")]
QEMU = "localhost/kde-fido-lab-qemu"
GUEST = "localhost/kde-fido-lab-guest"


def podman(*args, **kwargs):
    return subprocess.run([*PODMAN, *args], check=True, **kwargs)


def name(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", value):
        raise argparse.ArgumentTypeError("Use 1–32 ASCII letters, digits, underscores, or hyphens.")
    return value


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def build(image):
    if image.exists():
        raise RuntimeError(f"{image} already exists. Choose a new --base name to rebuild.")
    private_directory(image.parent)
    private_directory(STORAGE)
    # Inherited host ACL groups may have no mapping inside the build user namespace.
    subprocess.run(["setfacl", "-b", "-k", STORAGE], check=True)
    podman("build", "--target", "qemu", "--tag", QEMU, SOURCE)
    guest_image = f"{GUEST}:{image.name}"
    podman("build", "--target", "guest", "--tag", guest_image, SOURCE)
    # Mount and read inside the same user namespace so ext4 receives guest IDs.
    with tempfile.TemporaryDirectory(dir=image.parent) as scratch:
        podman(
            "unshare", "bash", "-euc", """
            image=$1
            output=$2
            shift 2
            root=$("$@" image mount "$image")
            trap '"$@" image unmount "$image" >&2' EXIT
            install -m 0644 "$root"/boot/{vmlinuz-linux,initramfs-linux.img} "$output"
            install -m 0644 "$root/opt/polkit-lab/packages" "$output"
            mke2fs -q -t ext4 -L POLKITLAB -d "$root" "$output/root.ext4" 12G
            """, "export-guest", guest_image, scratch, *PODMAN,
        )
        image.mkdir(mode=0o700)
        for artifact in Path(scratch).iterdir():
            artifact.rename(image / artifact.name)
    print(image)


def input_disk(run, candidate, payload):
    with tempfile.TemporaryDirectory(dir=run) as scratch:
        staging = Path(scratch)
        if candidate:
            shutil.copyfile(candidate, staging / "candidate")
        if payload:
            shutil.copytree(payload, staging / "payload", symlinks=True)
        size = sum(path.lstat().st_size for path in staging.rglob("*"))
        mebibytes = 32 + 2 * (size // (1024 * 1024))
        subprocess.run(
            ["mke2fs", "-q", "-t", "ext4", "-d", staging, run / "input.ext4", f"{mebibytes}M"],
            check=True,
        )


def start(run, image, candidate, payload):
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise RuntimeError("The user needs read/write access to /dev/kvm.")
    if not (image / "root.ext4").is_file():
        raise RuntimeError(f"No base image at {image}. Run build first.")
    candidate_hash = None
    if candidate is not None:
        with candidate.open("rb") as binary:
            candidate_hash = hashlib.file_digest(binary, "sha256").hexdigest()
    private_directory(run.parent)
    run.mkdir(mode=0o700)
    extra_drives = []
    if candidate or payload:
        input_disk(run, candidate, payload)
        extra_drives = [
            "-drive", "file=/run-lab/input.ext4,format=raw,if=virtio,readonly=on",
        ]
    container = f"kde-fido-lab-{run.name}"
    podman(
        "run", "--detach", "--rm", "--name", container,
        "--network=none", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--read-only",
        "--device", "/dev/kvm", "--volume", f"{image}:/image:ro",
        "--volume", f"{run}:/run-lab:rw", "--entrypoint", "/bin/bash", QEMU,
        "-euc", """
        umask 077
        exec > /run-lab/qemu.log 2>&1
        qemu-img create -q -f qcow2 -F raw -b /image/root.ext4 /run-lab/root.qcow2
        exec qemu-system-x86_64 "$@"
        """, "polkit-lab",
        "-name", "kde-fido-lab", "-machine", "q35,accel=kvm",
        "-cpu", "host", "-smp", "4", "-m", "4096",
        "-display", "none", "-vga", "none", "-device", "virtio-vga",
        "-nic", "none", "-monitor", "none", "-no-reboot",
        "-kernel", "/image/vmlinuz-linux", "-initrd", "/image/initramfs-linux.img",
        "-append", "root=LABEL=POLKITLAB rw systemd.mask=systemd-firstboot.service console=tty0 console=ttyS0,115200",
        "-drive", "file=/run-lab/root.qcow2,format=qcow2,if=virtio",
        "-serial", "file:/run-lab/serial.log",
        "-qmp", "unix:/run-lab/qmp,server=on,wait=off",
        "-chardev", "socket,path=/run-lab/qga,id=ga,server=on,wait=off",
        "-device", "virtio-serial-pci",
        "-device", "virtserialport,chardev=ga,name=org.qemu.guest_agent.0",
        *extra_drives,
    )
    print(f"Booting {run}; serial log: {run / 'serial.log'}", flush=True)
    try:
        wait_until_ready(run, container, image.name)
        if candidate_hash is not None:
            verify_candidate(run, candidate_hash)
    except (Exception, KeyboardInterrupt):
        try:
            podman("stop", "--ignore", "--time", "3", container)
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"Could not stop {container}: {error}", file=sys.stderr)
        raise
    print("The Plasma Wayland desktop and the KDE polkit agent are ready.")


def wait_until_ready(run, container, base):
    until = time.monotonic() + 150
    while time.monotonic() < until:
        try:
            qga(run, "guest-ping")
            result = guest_exec(run, ["/opt/polkit-lab/ready"], timeout=5)
            if result.get("exitcode") == 0:
                if base64.b64decode(result.get("out-data", "")).strip() != b"desktop-ready":
                    raise RuntimeError(
                        f"Base {base} predates the desktop readiness check. "
                        "Build a fresh image with a new --base name."
                    )
                return
        except (OSError, EOFError):
            if subprocess.run([*PODMAN, "container", "exists", container]).returncode:
                raise RuntimeError(f"QEMU exited during boot. See {run / 'qemu.log'}.")
        time.sleep(1)
    raise RuntimeError(f"Plasma did not become ready. See {run / 'serial.log'}.")


def verify_candidate(run, expected_hash):
    # Query the owner of the ready check's bus name, not just the installed file.
    result = guest_exec(run, ["/bin/bash", "-euc", r"""
        mountpoint -q /mnt/lab-input
        owner=$(runuser -u lab -- env XDG_RUNTIME_DIR="/run/user/$(id -u lab)" \
            busctl --user call org.freedesktop.DBus /org/freedesktop/DBus \
            org.freedesktop.DBus GetConnectionUnixProcessID s \
            org.kde.polkit-kde-authentication-agent-1)
        [[ $owner =~ ^u\ ([1-9][0-9]*)$ ]]
        sha256sum /mnt/lab-input/candidate "/proc/${BASH_REMATCH[1]}/exe"
    """], timeout=5)
    if result.get("exitcode") != 0:
        raise RuntimeError(f"Could not verify the staged and running candidate in {run}.")
    output = base64.b64decode(result.get("out-data", "")).decode()
    hashes = [line.partition(" ")[0] for line in output.splitlines()]
    if hashes != [expected_hash, expected_hash]:
        raise RuntimeError(
            f"Candidate hash mismatch in {run}: expected {expected_hash}, "
            f"staged and running hashes: {', '.join(hashes)}."
        )
    print(f"Verified running candidate SHA-256: {expected_hash}")


@contextmanager
def connection(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(str(path))
        with sock.makefile("rwb") as stream:
            yield stream


def receive(stream):
    line = stream.readline()
    if not line:
        raise EOFError("Guest socket closed")
    return json.loads(line.lstrip(b"\xff"))


def request(stream, command, **arguments):
    stream.write(json.dumps({"execute": command, "arguments": arguments}).encode() + b"\n")
    stream.flush()
    while True:
        reply = receive(stream)
        if "error" in reply:
            raise RuntimeError(f"{command}: {reply['error']['desc']}")
        if "return" in reply:
            return reply["return"]


@contextmanager
def qmp(run):
    with connection(run / "qmp") as stream:
        receive(stream)
        request(stream, "qmp_capabilities")
        yield stream


def qga(run, command, **arguments):
    # Keep wire requests serialized, but let separate guest commands run concurrently.
    with (run / "qga.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with connection(run / "qga") as stream:
            return request(stream, command, **arguments)


def guest_exec(run, argv, timeout=180):
    pid = qga(run, "guest-exec", path=argv[0], arg=argv[1:], **{"capture-output": True})["pid"]
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        reply = qga(run, "guest-exec-status", pid=pid)
        if reply["exited"]:
            return reply
        time.sleep(0.2)
    raise RuntimeError(f"The guest command exceeded {timeout} seconds.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=name, default="base", help="base image name")
    parser.add_argument("--run", type=name, default="stock", help="unique guest run name")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("build", help="build the Arch guest and QEMU images")
    boot = commands.add_parser("start", help="start a fresh guest overlay")
    boot.add_argument("--candidate", type=Path, help="copy this agent binary into the guest")
    boot.add_argument("--payload", type=Path, help="copy this directory to /mnt/lab-input/payload")
    execute = commands.add_parser("exec", help="run a command as root inside the guest")
    execute.add_argument("argv", nargs=argparse.REMAINDER)
    commands.add_parser("check", help="ask polkit for fresh authorization as the Plasma user")
    screen = commands.add_parser("screen", help="capture a QMP screenshot")
    screen.add_argument("name", type=name)
    keyboard = commands.add_parser("key", help="send consecutive QMP keycodes")
    keyboard.add_argument("keys", nargs="*", help="qcodes; reads whitespace-separated qcodes from stdin if omitted")
    commands.add_parser("stop", help="stop this guest and retain its evidence")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Run this lab as an unprivileged user with rootless Podman.")

    image = CACHE / "images" / args.base
    run = CACHE / "runs" / args.run
    if args.action == "build":
        build(image)
    elif args.action == "start":
        start(run, image, args.candidate, args.payload)
    elif args.action == "screen":
        with qmp(run) as stream:
            request(stream, "screendump", filename=f"/run-lab/{args.name}.png", format="png")
        print(run / f"{args.name}.png")
    elif args.action == "key":
        keys = args.keys or sys.stdin.read().split()
        with qmp(run) as stream:
            for key in keys:
                request(stream, "send-key", keys=[{"type": "qcode", "data": key}], **{"hold-time": 80})
                time.sleep(0.12)
    elif args.action == "stop":
        podman("stop", "--time", "3", f"kde-fido-lab-{run.name}")
    elif args.action in {"exec", "check"}:
        if args.action == "check":
            # The Plasma user's systemd scope lets polkit resolve the active seat.
            argv = [
                "systemd-run", "--user", "--machine=lab@.host", "--pipe", "--wait",
                "--collect", "--quiet", "/opt/polkit-lab/check",
            ]
        elif not args.argv:
            execute.error("a guest command is required")
        else:
            argv = args.argv
        result = guest_exec(run, argv)
        for key, output in [("out-data", sys.stdout), ("err-data", sys.stderr)]:
            if key in result:
                output.buffer.write(base64.b64decode(result[key]))
        if result.get("out-truncated") or result.get("err-truncated"):
            print("QEMU guest-agent output was truncated.", file=sys.stderr)
        return result.get("exitcode", 128 + result.get("signal", 0))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, EOFError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
