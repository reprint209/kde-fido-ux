#!/usr/bin/env bash
set -euo pipefail

virtual_commit=a14a59379576e76a5d531ef4d2c00eed7b80d5aa
core_commit=4fbd29d61fa0194f307d2a54a9456eb617e40c1f
reference=${CANOKEY_VIRTUAL_REF:-https://github.com/L-Trump/canokey-virtual.git}
core_reference=${CANOKEY_CORE_REF:-https://github.com/canokeys/canokey-core.git}
lab_cache=${KDE_FIDO_LAB_CACHE:-"${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux"}
scratch="$lab_cache/token"

for tool in git cmake ninja gcc pkg-config python3 cargo rustc; do
    command -v "$tool" >/dev/null || { printf 'Missing build tool: %s\n' "$tool" >&2; exit 1; }
done

mkdir -p "$scratch"
build=$(mktemp -d "$(realpath "$scratch")/build.XXXXXX")
virtual="$build/canokey-virtual"
core="$build/canokey-core"

git clone --quiet --no-checkout --no-hardlinks "$reference" "$virtual"
git -C "$virtual" checkout --detach "$virtual_commit"
git init --quiet "$core"
git -C "$core" fetch --depth 1 -- "$core_reference" "$core_commit"
git -C "$core" checkout --detach "$core_commit"
git -C "$core" submodule update --init --recursive --depth 1

cmake -S "$core" -B "$core/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DVIRTCARD=ON \
    -DENABLE_DEBUG_OUTPUT=OFF -DENABLE_BYPASS_USER_PRESENCE=OFF \
    '-DCMAKE_C_FLAGS=-DLFS_NO_DEBUG -DLFS_NO_WARN -DLFS_NO_ERROR -DLFS_NO_ASSERT'
cmake --build "$core/build" --target canokey-core --parallel 4
CANOKEY_CORE_PATH="$core" CARGO_HOME="$build/cargo-home" \
    cargo build --manifest-path "$virtual/Cargo.toml" --release --locked --offline

artifact="$virtual/target/release/canokey-virtual"
"$artifact" --help >/dev/null
printf 'Guest artifact: %s\n' "$artifact"
