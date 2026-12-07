#!/usr/bin/env bash
set -euo pipefail

run() {
    printf '\033[1m' >&2
    printf '%q ' "$@" >&2
    printf '\033[0m\n' >&2
    "$@"
}

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

[[ -n ${VIRTUAL_ENV:-} && -x $VIRTUAL_ENV/bin/python ]] ||
    fail 'Activate a Python 3.12 or later virtual environment first.'
python="$VIRTUAL_ENV/bin/python"
bb_runtimes=${BB_RUNTIMES:-"$HOME/work/toolchain/bb-smp"}
explorer_project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

can_import() {
    "$python" -I -c 'import importlib, sys; importlib.import_module(sys.argv[1])' "$1" \
        >/dev/null 2>&1
}

ensure_pip() {
    if ! "$python" -m pip --version >/dev/null 2>&1; then
        run "$python" -m ensurepip
    fi
}

install_explorer() {
    local installed answer
    installed=$("$python" -I - <<'PYTHON'
import json
from importlib.metadata import PackageNotFoundError, distribution

try:
    explorer = distribution("bb-explorer")
except PackageNotFoundError:
    pass
else:
    origin = json.loads(explorer.read_text("direct_url.json") or "{}")
    if not origin.get("dir_info", {}).get("editable", False):
        print(explorer.version)
PYTHON
    )
    if [[ -n $installed ]]; then
        printf 'Warning: BB Explorer %s has a non-editable installation.\n' "$installed" >&2
        printf 'Replace it with an editable installation from %s? [y/N] ' "$explorer_project" >&2
        if ! IFS= read -r answer || [[ ! $answer =~ ^([yY]|[yY][eE][sS])$ ]]; then
            return 0
        fi
    fi
    ensure_pip
    run "$python" -m pip install --no-deps --editable "$explorer_project"
}

for package in rts_prebuilder bb_runtimes_targets_gen; do
    if can_import "$package"; then
        continue
    fi
    project="$bb_runtimes/support/$package"
    if [[ $package == rts_prebuilder ]]; then
        project+=_project
    fi
    [[ -f $project/pyproject.toml ]] || fail "Set BB_RUNTIMES to a checkout with $package."
    ensure_pip
    run "$python" -m pip install --editable "$project"
done

if ! can_import libadalang; then
    ensure_pip
    run "$python" -m pip install --index-url https://pypi.org/simple \
        --only-binary=:all: --force-reinstall \
        --requirement "$explorer_project/requirements.txt"
    run "$python" -I -c 'import libadalang; libadalang.AnalysisContext()'
fi
install_explorer
