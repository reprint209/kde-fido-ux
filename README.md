# KDE polkit security-key prompts

This project contains a [patch](patches/0001-polkit-prompts.patch) for the
Plasma 6.8.4 polkit agent and an isolated lab to compare it with stock.
The desktop dialog shows the active PAM prompt instead of a fixed
“Password…” placeholder and clears the old touch cue on a new request.
The patch does not change PAM policy.

## Quick check

On Linux, use Git, GNU Make, Bash, GNU coreutils and Python 3.11 or later.

```sh
make fetch-upstream
make check
```

`fetch-upstream` downloads the KDE `v6.8.4` tag and checks it against the
commit pinned in [`scripts/kde-source.sh`](scripts/kde-source.sh).
Set `KDE_POLKIT_SOURCE` to reuse a clean checkout at that exact commit,
or `KDE_POLKIT_UPSTREAM_URL` to fetch from a mirror with the same tag.
`make check` works offline after acquisition; it checks patch applicability,
script syntax and mocked USB/IP readiness. `make review` also prints the
patch summary. `make apply` is disabled.

Builds and lab state default to `${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux`;
set `KDE_FIDO_LAB_CACHE` to choose another location.

## Reproduce the lab results

1. [Dialog comparison](ui/README.md): `ui/build-and-test.sh compare` reproduces the
   stock PIN mislabel and checks the candidate's prompts, masking and accessibility.
2. [Plasma guest](guest/README.md): run the stock and candidate agents in fresh
   Wayland guests; check the real `pkcheck` result and the scripted password fallback.
3. [Virtual FIDO2 key](token/README.md): build the guest-local simulator and check
   that PAM and KDE polkit wait after the PIN and succeed only after simulated touch.

The lab reproduced the stock PIN mislabel and verified the patched prompt,
masking and accessibility. In disposable Wayland guests, the patched agent
passed scripted fallback, cancellation and retry checks. The virtual-key
test required separate touch before authorization. Physical keys, laptop
resume, KeePassXC Quick Unlock and the Plasma lock screen are outside these
recorded results.

## License

The KDE modifications in the patch and this project's original testing
infrastructure are licensed under the [GNU General Public License](LICENSE),
version 2 or (at your option) any later version (`GPL-2.0-or-later`).
See [Attribution](ATTRIBUTION.md) for upstream notices and dependency licenses.
