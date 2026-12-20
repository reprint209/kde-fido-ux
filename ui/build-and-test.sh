#!/usr/bin/env bash
set -euo pipefail

ui=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
lab_cache=${KDE_FIDO_LAB_CACHE:-"${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux"}
cache=${KDE_POLKIT_LAB_DIR:-"$lab_cache/ui"}
patch="$ui/../patches/0001-polkit-prompts.patch"
mirror=https://ftp.gwdg.de/pub/linux/archlinux/extra/os/x86_64

mode=${1:-compare}
case "$mode" in
    stock|candidate|compare) ;;
    *) printf 'Usage: %s [stock|candidate|compare] [QtTest cases...]\n' "$0" >&2; exit 2 ;;
esac
if (($#)); then
    shift
fi

upstream=$(bash "$ui/../scripts/kde-source.sh" path)
commit=$(git -C "$upstream" rev-parse HEAD)

export TMPDIR="$cache/tmp"
mkdir -p "$TMPDIR" "$cache/packages" "$cache/deps"
cache=$(realpath "$cache")
export TMPDIR="$cache/tmp"

extract_package() {
    local archive=$1 checksum=$2 package=$3
    local destination="$cache/packages/$archive"
    if [[ ! -s "$destination" || ! -s "$destination.sig" ]]; then
        local package_url
        for package_url in "$mirror/$archive" \
            "https://archive.archlinux.org/packages/${package:0:1}/$package/$archive"; do
            if curl --fail-early --fail --silent --show-error --location --max-time 60 \
                --remove-on-error --output "$destination" "$package_url" \
                --output "$destination.sig" "$package_url.sig"; then
                break
            fi
        done
    fi
    printf '%s  %s\n' "$checksum" "$destination" | sha256sum --check
    gpgv --homedir "$cache/packages" --keyring /etc/pacman.d/gnupg/pubring.gpg \
        "$destination.sig" "$destination"
    bsdtar -xf "$destination" -C "$cache/deps" usr
}

# SHA-256 values from the Arch package database; also verify the package signatures.
extract_package extra-cmake-modules-6.33.0-1-any.pkg.tar.zst \
    031bbba0b93cc07abd1ea5cb977df36fb10522f174b4274f15ea771e9868700b extra-cmake-modules
extract_package polkit-qt6-0.201.1-1-x86_64.pkg.tar.zst \
    b9944cfed4aa4d3103c942c0210c984766c2defb6c1033a5df4479a2a53ba029 polkit-qt6

run_variant() {
    local variant=$1 fixture=$2 key=$commit
    shift 2
    local output="$cache/$variant"
    if [[ "$variant" = candidate ]]; then
        key=$(sha256sum < "$patch")
        key="$commit-${key%% *}"
    fi
    local source="$output/source-$key"
    local build="$output/build-$key"
    mkdir -p "$output"
    if [[ ! -d "$source" ]]; then
        local stage
        stage=$(mktemp -d "$TMPDIR/source.XXXXXX")
        git -C "$upstream" archive "$commit" | bsdtar -xf - -C "$stage"
        if [[ "$variant" = candidate ]]; then
            GIT_CEILING_DIRECTORIES="$TMPDIR" git -C "$stage" apply "$patch"
        fi
        mv -T "$stage" "$source"
    fi

    cmake -S "$source" -B "$build" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=ON \
        -DCMAKE_PREFIX_PATH="$cache/deps/usr" \
        -DCMAKE_PROJECT_INCLUDE="$ui/CMakeLists.txt"
    cmake --build "$build" --parallel "${CMAKE_BUILD_PARALLEL_LEVEL:-2}" \
        --target polkit-kde-authentication-agent-1 dialog-test
    cp "$build/bin/polkit-kde-authentication-agent-1" "$output/polkit-kde-authentication-agent-1"

    local runtime
    runtime=$(mktemp -d "$TMPDIR/runtime.XXXXXX")
    mkdir -p "$output/screenshots" "$runtime/home"
    if (($# == 0)) && [[ -n "$fixture" ]]; then
        set -- "$fixture"
    fi
    env -i PATH=/usr/bin:/bin HOME="$runtime/home" LANG=C.UTF-8 \
        XDG_RUNTIME_DIR="$runtime" TMPDIR="$runtime" \
        DBUS_SYSTEM_BUS_ADDRESS="unix:path=$runtime/no-system-bus" \
        QT_QUICK_BACKEND=software QT_QUICK_CONTROLS_STYLE=Fusion \
        QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 PLASMA_PLATFORM="${KDE_POLKIT_FORM_FACTOR:-}" \
        LD_LIBRARY_PATH="$cache/deps/usr/lib" KDE_POLKIT_SCREENSHOTS="$output/screenshots" KDE_POLKIT_VARIANT="$variant" \
        dbus-run-session --config-file="$ui/session-bus.conf" -- \
        xvfb-run --auto-servernum --server-args='-screen 0 1280x900x24 -nolisten tcp' \
        "$build/bin/dialog-test" "$@"
}

if [[ "$mode" != candidate ]]; then
    run_variant stock observeStock "$@"
fi
if [[ "$mode" != stock ]]; then
    run_variant candidate '' "$@"
fi
