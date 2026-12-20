# Plasma Wayland guest lab

On x86-64 Linux, use rootless Podman with subordinate UID/GID mappings, Python
3.11 or later (`python3`), and read/write access to `/dev/kvm`. Building needs Bash, coreutils
(`install`), `mke2fs` (e2fsprogs), `setfacl` (acl), and network access to Docker
Hub and the Arch Linux Archive. Staging a candidate or payload also needs
`mke2fs`. The running guest has no NIC, shared host directories, host USB devices
or host authorization access.

From the repository root:

```sh
python3 guest/lab.py build
python3 guest/lab.py --run stock start
python3 guest/smoke.py stock
python3 guest/lab.py --run stock stop
```

`build` uses the pinned official Arch container and signed packages from the
December 19, 2026 Arch Linux Archive, including Plasma and the KDE agent
6.8.4. `start` boots SDDM's disposable `lab` account into an active Plasma
Wayland session. It waits for the desktop to initialize, the startup splash
to exit, and the KDE polkit agent to be available. Each run uses a writable
overlay over the read-only base. Choose a new `--run` name for a new overlay.
If you already have an older base, build with `--base NAME` to keep it
alongside the new one, and pass the new name to `start`.

The smoke test checks the result of a real `pkcheck` for
`org.kde.fido-lab.challenge`. This action uses `auth_self`, so successful
authorization does not carry into the next check. The guest-only PAM fixture
issues a PIN, a touch cue, and then a password request after a simulated touch.
The host sends keys over QMP and saves PNGs for visual inspection. Check the
initial PIN label, masking, touch cue, and replacement password field in the
screenshots. The script checks the authorization result and never logs replies.
The fixture does not test a USB authenticator.

To repeat with a supplied agent, put that binary in a **fresh** run. The same
Plasma service starts it in place of the packaged binary in that guest only:

```sh
python3 guest/lab.py --run candidate start --candidate /path/to/polkit-kde-authentication-agent-1
python3 guest/smoke.py candidate
python3 guest/lab.py --run candidate stop
```

`start --candidate` verifies that the staged file and the running agent both
match the supplied binary's SHA-256. If verification fails, it stops that run
and retains its logs.

## Guest commands and virtual token

`exec COMMAND ARG...` runs inside the guest as root over QEMU's guest agent.
Quote an entire shell program when passing it to `bash -c`. Use `screen NAME`
for a PNG and `key QCODE...` for consecutive keys (e.g. `esc` or `ret`).
`check` starts an interactive `pkcheck` in the Plasma user's systemd scope.
Leave it running while driving the dialog from another terminal. Select a
scripted conversation first with `exec /opt/polkit-lab/scenario fallback`,
`pin-touch`, or `password`. `exec /opt/polkit-lab/events` returns request kinds
only. In the first two modes, `exec touch /run/polkit-lab/advance` advances
the fixture after it asks for touch.

`start --payload DIRECTORY` copies a staged directory onto a read-only input
disk mounted at `/mnt/lab-input/payload`. For example, stage
`token/guest-smoke.py` and its built `canokey-virtual` together, then:

```sh
python3 guest/lab.py --run token start --payload /path/to/staged-token
python3 guest/lab.py --run token exec python /mnt/lab-input/payload/guest-smoke.py \
    --disposable-guest --user lab /mnt/lab-input/payload/canokey-virtual
python3 guest/lab.py --run token stop
```

The guest includes the Arch kernel with `vhci_hcd`, `usbip`, `libfido2` and
`pam-u2f`. This entry point allows the token script to attach USB/IP over the
guest's own loopback. Keep PAM overrides, key material, and mappings inside
the guest.

Images, package manifests, run logs, and PNGs stay under
`${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux/guest/`. Set `KDE_FIDO_LAB_CACHE`
to select a different lab cache root. Use a short path: Unix-domain sockets
in the run directory have a system path-length limit. Run evidence is in `runs/NAME/`; `serial.log`
captures guest boot and `qemu.log` captures emulator errors. `stop` ends QEMU
and leaves the run files available for inspection.

## Candidate cancellation, retry, and duplicate Enter

With the base already built, choose an unused run name and start the candidate:

```sh
run=candidate-negative
cache=${KDE_FIDO_LAB_CACHE:-"${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux"}
python3 guest/lab.py --run "$run" start \
    --candidate "${KDE_POLKIT_LAB_DIR:-$cache/ui}/candidate/polkit-kde-authentication-agent-1"
python3 guest/negative.py "$run"
python3 guest/lab.py --run "$run" stop
```

The runner uses the Wayland dialog and real `pkcheck` with the scripted PAM
fixture. It checks three sequences:

1. Select password-only mode for the next PAM session while a PIN request is
   open (simulated removal). The current check remains pending without a new
   request. Escape abandons the partial input and denies the original check;
   a separately launched password-only check succeeds with fresh input.
2. A wrong fixture password produces a second password request in the same
   check. Fresh input then succeeds.
3. Two extra Enter presses while touch is pending produce no extra requests.
   Releasing the fixture gate yields exactly one password request, and only
   fresh input completes authorization.

Inspect the `negative-*.png` files in `runs/NAME/` to confirm that the PIN label
persists after simulated removal, the dialog closes on Escape, and the fresh and
retried password fields are empty. The retry should show an error; the password
after touch should show no touch cue. This uses synthetic replies and does not
exercise USB removal or a held key across the transition.
