#!/bin/sh
# Build the writing-adrs tool's Python environment with uv, and print its python's path.
#
#   sh sync.sh [--if-needed | --data-dir | --implied-data-dir]
#
# Works out the data directory and the venv from where the plugin sits and what runs it
# (ADR 039), so no caller names either:
#
#   - under Claude Code's plugin cache, the venv is DATA/venvs/<plugin version>;
#   - with OPENCODE or PI_SESSION_ID set, it is DATA/venvs/<plugin version>-<uv.lock
#     checksum>, DATA being a per-user directory both harnesses share;
#   - otherwise it is the checkout's own workspace venv,
#     ${UV_PROJECT_ENVIRONMENT:-.venv} resolved against the plugin root.
#
# DATA is CLAUDE_PLUGIN_DATA where the environment carries it, as a Claude Code hook's and
# a harness shim's do; hooks.json sets PHX_SYNC_FROM_HOOK, under which the plugin cache's
# DATA is never derived. Stdout carries only the python path, so a caller can capture it;
# uv's output and every error go to stderr. With --if-needed, a venv already marked
# complete is reused without calling uv. --data-dir prints DATA, or nothing where there is
# none, and builds nothing. --implied-data-dir prints the directory the plugin cache's path
# implies, whatever the environment says, for the session-start check that the two agree.
set -u

usage="usage: sh sync.sh [--if-needed | --data-dir | --implied-data-dir]"
if [ "$#" -gt 1 ]; then
    printf '%s\n' "$usage" >&2
    exit 2
fi
mode="${1:-}"
case "$mode" in
    "" | --if-needed | --data-dir | --implied-data-dir) ;;
    *)
        printf '%s\n' "$usage" >&2
        exit 2
        ;;
esac
data="${CLAUDE_PLUGIN_DATA:-}"

# The plugin root is this script's grandparent, taken from the path it was run by and a
# logical pwd: never CLAUDE_PLUGIN_ROOT, and never resolved physically, which would carry a
# symlinked version directory out of the plugin cache.
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd) || exit 1
root="${here%/*}"
root="${root%/*}"

# The data directory Claude Code keeps for a plugin cached at
# <plugins>/cache/<marketplace>/<plugin>/<version> is <plugins>/data/<plugin>-<marketplace>,
# every character but a letter, a digit, `_` or `-` replaced by `-`. Empty for any other
# layout. It is derived because Claude Code never exports CLAUDE_PLUGIN_DATA to the
# commands an agent runs, and no skill command names it.
implied=""
case "$root" in
    */plugins/cache/*/*/*)
        plugin_dir="${root%/*}"
        marketplace_dir="${plugin_dir%/*}"
        cache_dir="${marketplace_dir%/*}"
        case "$cache_dir" in
            */plugins/cache)
                id="${plugin_dir##*/}-${marketplace_dir##*/}"
                case "$id" in
                    *[!A-Za-z0-9_-]*) id=$(printf '%s' "$id" | tr -c 'A-Za-z0-9_-' '-') ;;
                esac
                implied="${cache_dir%/cache}/data/$id"
                ;;
        esac
        ;;
esac
if [ "$mode" = "--implied-data-dir" ]; then
    [ -z "$implied" ] || printf '%s\n' "$implied"
    exit 0
fi

# The plugin cache wins over a harness's marker, so a cached Claude Code session started
# from another harness's shell, whose marker it inherits, still uses Claude Code's
# directory.
case "$root" in
    */plugins/cache/*)
        layout=cache
        # A hook is handed the directory and never derives it: the per-event commands in
        # hooks.json read CLAUDE_PLUGIN_DATA themselves, so a session start that built in a
        # derived directory would leave every later hook silently looking elsewhere.
        [ -n "$data" ] || [ -n "${PHX_SYNC_FROM_HOOK:-}" ] || data="$implied"
        ;;
    *)
        if [ -n "${OPENCODE:-}" ] || [ -n "${PI_SESSION_ID:-}" ]; then
            layout=harness
            if [ -z "$data" ]; then
                # A relative XDG_DATA_HOME is invalid by its specification, and ignored.
                case "${XDG_DATA_HOME:-}" in
                    /*) data="$XDG_DATA_HOME/phx" ;;
                    *) [ -z "${HOME:-}" ] || data="$HOME/.local/share/phx" ;;
                esac
            fi
        else
            layout=checkout
        fi
        ;;
esac
if [ "$mode" = "--data-dir" ]; then
    [ -z "$data" ] || printf '%s\n' "$data"
    exit 0
fi
if_needed="$mode"

case "$layout" in
    cache | harness)
        if [ -z "$data" ]; then
            printf '%s\n' "sync.sh: no plugin data directory (CLAUDE_PLUGIN_DATA is empty, and none follows from $root); nowhere to build the venv" >&2
            exit 1
        fi
        # uv resolves a relative venv path against the project, which here is the plugin's
        # installed copy, and nothing may be built inside one.
        case "$data" in
            /*) ;;
            *)
                printf '%s\n' "sync.sh: the plugin data directory '$data' is not an absolute path" >&2
                exit 1
                ;;
        esac
        ;;
esac

case "$layout" in
    cache)
        version="${root##*/}"
        venv="$data/venvs/$version"
        ;;
    harness)
        # An installed copy and a working tree are keyed alike: the version says which
        # release, and the lock's checksum tells two states of one working tree apart.
        version=$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$root/.claude-plugin/plugin.json" 2>/dev/null | head -n 1)
        sum=$(cksum <"$root/uv.lock" 2>/dev/null) || sum=""
        sum="${sum%% *}"
        if [ -z "$version" ] || [ -z "$sum" ]; then
            printf '%s\n' "sync.sh: cannot key the venv: no version in $root/.claude-plugin/plugin.json, or no $root/uv.lock" >&2
            exit 1
        fi
        venv="$data/venvs/$version-$sum"
        ;;
    checkout)
        venv="${UV_PROJECT_ENVIRONMENT:-.venv}"
        case "$venv" in
            /*) ;;
            *) venv="$root/$venv" ;;
        esac
        # `.` components name nothing, so drop them: `./.venv` is the checkout's `.venv`, and
        # uv, the marker and the printed path all get the one spelling.
        while :; do
            case "$venv" in
                */./*) venv="${venv%%/./*}/${venv#*/./}" ;;
                */.) venv="${venv%/.}" ;;
                *) break ;;
            esac
        done
        # uv deletes and rebuilds a venv whose interpreter misses requires-python, even with
        # --inexact, so a venv elsewhere — another project's — is never handed to it, nor is
        # the checkout itself. A `..` component is refused outright, since it can resolve
        # outside the checkout while still matching the prefix. An in-checkout symlink
        # pointing out of it is still accepted: only the path's text is judged.
        case "/$venv/" in
            */../*) venv_ok=0 ;;
            *)
                case "$venv" in
                    "$root" | "$root"/) venv_ok=0 ;;
                    "$root"/*) venv_ok=1 ;;
                    *) venv_ok=0 ;;
                esac
                ;;
        esac
        case "$venv_ok" in
            1) ;;
            *)
                printf '%s\n' "sync.sh: UV_PROJECT_ENVIRONMENT names '$venv', which is not a path inside this checkout ($root); unset UV_PROJECT_ENVIRONMENT for this checkout, or point it inside it" >&2
                exit 1
                ;;
        esac
        ;;
esac
# Absolute in every layout, so uv and the hooks agree on one path.
UV_PROJECT_ENVIRONMENT="$venv"
export UV_PROJECT_ENVIRONMENT
marker="$venv/.phx-synced"
python="$venv/bin/python"

if [ -n "$if_needed" ] && [ -f "$marker" ] && [ -x "$python" ]; then
    # A per-user venv is pruned by how long it has gone unused, which is its marker's age.
    [ "$layout" != harness ] || : >"$marker"
    printf '%s\n' "$python"
    exit 0
fi

if ! command -v uv >/dev/null 2>&1; then
    printf '%s\n' "sync.sh: uv is not on PATH; install it to build the writing-adrs environment" >&2
    exit 1
fi

case "$layout" in
    cache)
        # A cached version's lock never changes, so re-syncing a complete venv changes
        # nothing and it stays marked: unmarking it here would silence every other session
        # on this version until the sync finished. A failed sync still unmarks it, below.
        uv sync --project "$root" --frozen --package writing-adrs --no-dev --no-install-project --quiet >&2
        ;;
    harness)
        # Unmarked for the whole sync, so an interrupted one never leaves a shim running a
        # half-built venv. Nothing else lives in this venv, so it is synced exactly.
        rm -f "$marker"
        uv sync --project "$root" --frozen --package writing-adrs --no-dev --no-install-project --quiet >&2
        ;;
    checkout)
        # A checkout's lock can change, so its venv is unmarked for the whole sync and an
        # interrupted one never leaves the hooks running a half-updated venv. The
        # developer's workspace venv: add the skill's dependencies, remove nothing.
        rm -f "$marker"
        uv sync --project "$root" --frozen --package writing-adrs --no-dev --no-install-project --quiet --inexact >&2
        ;;
esac
status=$?
if [ "$status" -ne 0 ]; then
    rm -f "$marker"
    printf '%s\n' "sync.sh: uv sync failed (exit $status) building $venv" >&2
    exit 1
fi
: >"$marker" || exit 1

case "$layout" in
    cache)
        # Drop the venv of each version whose directory has left the plugin cache, so no
        # session still running one loses it. The version just synced is always kept, even
        # if its own directory was removed during the sync, so the python path printed
        # below still exists. The parent is the root's string trimmed, never `..`, which
        # the kernel resolves physically through a symlinked version directory.
        for old in "$data/venvs"/*; do
            [ -d "$old" ] || continue
            [ "${old##*/}" = "$version" ] && continue
            [ -d "${root%/*}/${old##*/}" ] && continue
            rm -rf -- "$old"
        done
        ;;
    harness)
        # OpenCode and Pi share the per-user directory, and either may hold several
        # versions, so a venv is never removed for having another key: only for going 30
        # days unused. One with no marker is left alone, since another session may be
        # building it: `find` prints nothing for a file that is not there.
        for old in "$data/venvs"/*; do
            [ "$old" != "$venv" ] || continue
            [ -n "$(find "$old/.phx-synced" -mtime +30 2>/dev/null)" ] || continue
            rm -rf -- "$old"
        done
        ;;
esac

printf '%s\n' "$python"
