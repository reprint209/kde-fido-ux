#!/usr/bin/env bash
set -euo pipefail

commit=8a20c9c3150800da49339f845f5755c7ef968bc9
tag=v6.8.4
cache=${KDE_FIDO_LAB_CACHE:-"${XDG_CACHE_HOME:-$HOME/.cache}/kde-fido-ux"}
source_dir=${KDE_POLKIT_SOURCE:-"$cache/polkit-kde-agent-1"}

check_source() {
    local directory=$1 head prefix status
    prefix=$(git -C "$directory" rev-parse --show-prefix) || return 1
    if [[ -n "$prefix" ]]; then
        printf 'Use the root of the KDE source checkout: %s\n' "$directory" >&2
        return 1
    fi
    head=$(git -C "$directory" rev-parse --verify HEAD) || return 1
    if [[ "$head" != "$commit" ]]; then
        printf 'KDE source HEAD is %s; expected %s (%s).\n' "$head" "$commit" "$tag" >&2
        return 1
    fi
    status=$(git --no-optional-locks -C "$directory" status --porcelain=v1 \
        --untracked-files=all --ignored=matching --ignore-submodules=none) || return 1
    if [[ -n "$status" ]]; then
        printf 'KDE source checkout must be clean: %s\n%s\n' "$directory" "$status" >&2
        return 1
    fi
}

case "${1:-}" in
    fetch)
        if [[ ! -e "$source_dir" && ! -L "$source_dir" && -z "${KDE_POLKIT_SOURCE:-}" ]]; then
            mkdir -p -- "$cache"
            stage=$(mktemp -d "$cache/kde-source.XXXXXX")
            trap 'rm -rf -- "$stage"' EXIT
            url=${KDE_POLKIT_UPSTREAM_URL:-https://invent.kde.org/plasma/polkit-kde-agent-1.git}
            git init --quiet "$stage"
            git -C "$stage" fetch --no-tags --depth=1 -- "$url" "refs/tags/$tag"
            git -C "$stage" checkout --quiet --detach FETCH_HEAD
            check_source "$stage"
            mv -T -- "$stage" "$source_dir"
        fi
        ;;
    path) ;;
    *) printf 'Usage: %s {fetch|path}\n' "$0" >&2; exit 2 ;;
esac

if [[ ! -d "$source_dir" ]]; then
    printf 'Missing KDE source: %s. Run make fetch-upstream or set KDE_POLKIT_SOURCE to a pinned checkout.\n' \
        "$source_dir" >&2
    exit 1
fi
check_source "$source_dir"
cd -- "$source_dir"
pwd -P
