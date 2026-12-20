# Isolated desktop dialog test

From the repository root, run `make fetch-upstream` (or set
`KDE_POLKIT_SOURCE` as described in the [quick check](../README.md)).
Then run `ui/build-and-test.sh compare`. The script
builds the full stock and candidate agents and runs both builds' real
`QuickAuthDialog` with their embedded QML. The test executable scripts the
dialog's public conversation methods, uses keyboard and mouse events on
the window, checks the Qt accessibility tree, and counts response and
cancellation signals. It does not start the agent service or call PAM.

The tested environment is Arch Linux x86-64 with Qt 6.12.1 and KDE
Frameworks 6.33.0 (upstream requires Qt 6.11 and KF6 6.30 or later).
Use `base-devel`,
`cmake`, `ninja`, `git`, `curl`, `libarchive`, `gnupg`, a populated pacman
keyring, `qt6-base`, `qt6-declarative`, `ki18n`, `kwindowsystem`,
`knotifications`, `kdbusaddons`, `kcoreaddons`, `kcrash`, `kirigami`,
`breeze-icons`, `polkit`, `dbus`, `xorg-server-xvfb`, and `xorg-xauth`.
The script downloads pinned ECM and PolkitQt6 packages from an Arch mirror
or the Arch Linux Archive, verifies their SHA-256 and signatures and
extracts them under the lab directory. It does not install packages.
Both builds use the pinned KDE commit.

`compare` first verifies the known stock defect, then runs the candidate
checks. To see the regression test fail on stock, run:

```sh
ui/build-and-test.sh stock showsActivePin
```

For the shared bridge's asynchronous legacy Mobile request and failure handlers:

```sh
KDE_POLKIT_FORM_FACTOR=phone ui/build-and-test.sh candidate legacyMobileAcceptsRequests
```

By default the binaries are at
`${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux/ui/{stock,candidate}/polkit-kde-authentication-agent-1`,
with PNGs in each variant's `screenshots/` directory. Set
`KDE_FIDO_LAB_CACHE` to move the lab cache, or `KDE_POLKIT_LAB_DIR` to
override just the UI build directory. The full agent is
for an ABI-compatible guest with native KDE and PolkitQt6 libraries; it
has no lab library search path. The test process uses its own Xvfb display,
private HOME and session bus, and a nonexistent system bus socket. Screenshots
and response checks use only fabricated input.

On desktop, the first request can retain a notice that arrived before it.
A later request in the same attempt clears the previous notice so that a
touch instruction or error does not carry into a different prompt. On
authentication failure, a visible PAM error can carry into the first retry
request; otherwise the dialog shows a generic failure. Submitting, switching
identity, or closing clears the banner.

PAM distinguishes information from errors but does not identify a touch
instruction or associate notices with a particular prompt. The banner holds
the latest notice. A notice sent between prompts can be cleared even if its
module intended it for the next prompt.

The fixture does not establish authorization, key presence, or PAM
behavior. Inspect guest integration results separately.
