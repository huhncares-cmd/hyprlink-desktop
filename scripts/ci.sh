#!/usr/bin/env bash
# Runs the checks of .github/workflows/ci.yml the way GitHub does: Python 3.12, only the pinned
# packages, an empty HOME and none of the desktop tools or services of this machine. A test that
# passes only because Quickshell, Hyprland or a session bus is around fails here, not on GitHub.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REQ="$ROOT/.github/requirements-ci.txt"
VENV="${XDG_CACHE_HOME:-$HOME/.cache}/hyprlink-ci/py312-$(sha256sum "$REQ" | cut -c1-12)"

if [[ ! -x "$VENV/bin/ruff" ]]; then
    echo "==> Preparing Python 3.12 with the pinned packages (first run only)"
    if command -v uv >/dev/null; then
        uv venv -q --seed --python 3.12 "$VENV"
    else
        PY="$(command -v python3.12 || ls -d "$HOME"/.local/share/uv/python/cpython-3.12*/bin/python3.12 2>/dev/null | head -n 1 || true)"
        [[ -n "$PY" ]] || { echo "Python 3.12 is missing (the version used on GitHub)." >&2; exit 1; }
        "$PY" -m venv "$VENV"
    fi
    "$VENV/bin/python" -m pip install -q --disable-pip-version-check -r "$REQ"
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/log"
# What an Ubuntu runner has as well; nothing of the desktop.
for tool in sh bash env git grep sed awk cat ls cp mv rm mkdir chmod touch ln head tail cut tr sort wc \
            date sleep true false id uname dirname basename readlink mktemp cmp timeout setsid ps kill \
            pgrep pkill tty stty openssl python3; do
    path="$(command -v "$tool" || true)"
    [[ "$path" == /* ]] && ln -s "$path" "$WORK/bin/$tool"
done

cd "$ROOT"
echo "==> ruff"
"$VENV/bin/ruff" check hyprlink_desktop tests

echo "==> pip-audit and tests"
"$VENV/bin/pip-audit" --progress-spinner off -r "$REQ" >"$WORK/audit" 2>&1 &
audit=$!
run_module() {
    local name="$1" home="$WORK/home-$1"
    mkdir -p "$home"
    if ! env -i HOME="$home" PATH="$VENV/bin:$WORK/bin" LANG=C.UTF-8 CI=true PYTHONDONTWRITEBYTECODE=1 \
        "$VENV/bin/python" -m unittest discover -s tests -p "$name.py" >"$WORK/log/$name" 2>&1; then
        touch "$WORK/failed"
        echo "--- $name failed"
        cat "$WORK/log/$name"
    fi
}
export -f run_module
export WORK VENV
find tests -maxdepth 1 -name 'test_*.py' -printf '%f\n' | sed 's/\.py$//' | sort \
    | xargs -P "$(( $(nproc) > 4 ? 4 : $(nproc) ))" -I{} bash -c 'run_module "$1"' _ {}
wait "$audit" || touch "$WORK/failed"
cat "$WORK/audit"
[[ ! -e "$WORK/failed" ]] || exit 1
awk '/^Ran [0-9]+ test/ { n += $2 } END { print n " tests passed" }' "$WORK"/log/*
