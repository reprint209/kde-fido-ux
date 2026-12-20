# Guest-local virtual FIDO2 key

The smoke test checks discovery through Linux USB/IP and libfido2, registration
with `pamu2fcfg`, and authentication through Linux-PAM and `pam_u2f`. It
requires a masked PIN request, an actual token touch wait, two seconds with no
PAM result, and `PAM_SUCCESS` after a separate control-socket touch.

## Build without installing

From the repository root, run `token/build.sh` as an ordinary user. It needs
Git, GNU coreutils, CMake, Ninja, GCC, pkg-config, Python 3, Rust and Cargo.
The tested toolchain
is GCC 16.2.1, CMake 4.5.1 and Rust/Cargo 1.100.1 on x86-64 Arch. A local
Rust toolchain can be supplied on `PATH`.

The script fetches `canokey-virtual` from its public repository, checks out
`a14a59379576e76a5d531ef4d2c00eed7b80d5aa` in scratch, and fetches core
`4fbd29d61fa0194f307d2a54a9456eb617e40c1f` and its pinned recursive
submodules. This core is from before the simulator release; core `e8a919b`
does not link with that shim. Both debug output and user-presence bypass
are disabled. Cargo uses the lockfile offline. Set `CANOKEY_VIRTUAL_REF` or
`CANOKEY_CORE_REF` to a local clone or mirror for either source. Git still
needs access to core's pinned submodules or mirrors of those repositories.

The script prints the binary path under
`${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux/token/`, or under
`$KDE_FIDO_LAB_CACHE/token/` when set.
The original virtual and core source checkouts contain their license and notice
files. Copy the executable and `guest-smoke.py` into the guest using the lab
transport. Build on a compatible Linux system if the guest architecture or
glibc ABI differs.

## Run in the disposable Arch QEMU guest

The booted guest kernel must have working `vhci_hcd` and `hidraw`. Install
`usbip`, `libfido2`, `pam-u2f` and `python` **in the guest**. From the guest
root shell in the directory containing both files:

```sh
python3 guest-smoke.py --disposable-guest ./canokey-virtual
```

The runner refuses non-QEMU/KVM systems, other FIDO authenticators, and an
occupied guest loopback USB/IP port 3240. It uses `nobody` as the test identity
by default; `--user` selects another disposable guest account. It generates
the PIN locally and passes it over pipes. A private `pam_start_confdir` stack
requires `pam_u2f` with both PIN and presence. Test state lives under guest
`/run`, and the runner detaches its key and removes the private files on exit.
The stock `pam_u2f` credential matching probe remains enabled.

## Use the token with the guest polkit agent

Put `canokey-virtual` in a staging directory and boot a fresh guest with that
directory as `--payload`. Run the test from the host:

```sh
python3 guest/lab.py --run token-kde start --payload /path/to/staged-token
python3 token/polkit-smoke.py token-kde
python3 guest/lab.py --run token-kde stop
```

Pass `--candidate /path/to/agent` to `start` to test a supplied KDE agent.
Use `polkit-smoke.py --lab /path/to/guest/lab.py RUN` if the lab is in a
separate worktree.

The test temporarily replaces the guest's polkit PAM fixture with a stack
requiring the virtual PIN and touch. It generates and enrolls a fresh PIN,
types it through QMP, checks that the real `pkcheck` stays pending for two
seconds while the device waits for touch, then signals touch separately and
requires exit status 0. Review `token-*.png` in the run directory to check the
PIN label, masking, touch cue and dialog closure. The masking screenshot uses
dummy input. The test restores the guest PAM fixture, removes its state and
detaches the device. Discard the guest overlay when done.
