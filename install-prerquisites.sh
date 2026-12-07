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

if can_import libadalang; then
    install_explorer
    exit 0
fi

[[ $(uname -s) == Linux ]] || fail 'The Alire build in this script requires Linux.'
command -v alr >/dev/null || fail 'Put Alire (alr) on PATH to install Libadalang.'

build_dir=$(mktemp -d)
trap 'rm -rf -- "$build_dir"' EXIT
cd "$build_dir"
run alr --non-interactive get libadalang=26.0.0
cd libadalang_26.0.0_*/
run alr --non-interactive build --release -- -XLIBRARY_TYPE=relocatable
library=lib/relocatable/prod/libadalang.so
library_paths=$(ldd "$library" | sed -n 's|.*=> \(/.*\)/[^/]* (0x.*|\1|p' | sort -u | paste -sd:)
run cp "$library" python/libadalang/

# The repaired wheel carries the shared libraries from the temporary build.
run "$python" -m venv "$build_dir/tools"
tools_python="$build_dir/tools/bin/python"
run "$tools_python" -m pip install --index-url https://pypi.org/simple auditwheel patchelf
run "$tools_python" -m pip wheel --wheel-dir "$build_dir/wheels" ./python
run env "PATH=$build_dir/tools/bin:$PATH" \
    "LD_LIBRARY_PATH=$library_paths${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
    "$build_dir/tools/bin/auditwheel" repair --wheel-dir "$build_dir/repaired" \
    "$build_dir"/wheels/*.whl
ensure_pip
run "$python" -m pip install --force-reinstall "$build_dir"/repaired/*.whl
run "$python" -I -c 'import libadalang; libadalang.AnalysisContext()'
install_explorer
