# BB Explorer

BB Explorer is a local web interface for browsing bare-board Ada runtime
sources and drafting a target definition for a new board.

## Running BB Explorer

Use Python 3.12 or later and a `bb-runtimes` checkout. Set `BB_RUNTIMES` to
your checkout path if it differs from `~/work/toolchain/bb-smp`. To build
Libadalang, the setup script requires Linux, Alire (`alr`), and GMP development
files (`libgmp-dev` on Debian and Ubuntu).

From the BB Explorer checkout, run these commands. Include the runtime
checkout's `src/` directory so you can browse its source files.

```sh
export BB_RUNTIMES="${BB_RUNTIMES:-$HOME/work/toolchain/bb-smp}"
python3 -m venv .venv
. .venv/bin/activate
./install-prerquisites.sh
make run EXPLORER_ARGS="--source-search-path \"$BB_RUNTIMES/src\""
```

Open the URL printed by the server. The default is `http://127.0.0.1:8765/`.
You can also use the installed `bb-explorer` command in the virtual environment.

```sh
bb-explorer --source-search-path "$BB_RUNTIMES/src"
```

## Browsing runtimes and drafting targets

- **Targets** shows the components, switches, and source files for a target
  and profile. Search for a source by file name or Ada unit name.
- **Components** shows what a component provides and which targets use it.
- **Build a target** generates a target definition from your selections.
  Use **Inherit in new target** on an existing target to use it as a base.

## Adding sources from an installed toolchain

Repeat `--source-search-path` for the installed runtime's source directories.
For example, set `TOOLCHAIN` to your Arm toolchain installation path. Select
the runtime that matches your target and profile.

```sh
TOOLCHAIN=/path/to/arm-elf
RUNTIME="$TOOLCHAIN/arm-eabi/lib/gnat/embedded-rpi-pico-smp"
bb-explorer --source-search-path "$BB_RUNTIMES/src" \
    --source-search-path "$RUNTIME/gnat" \
    --source-search-path "$RUNTIME/gnarl"
```

Run `bb-explorer --help` for all options.

## Note for AdaCore developers

Use `--gnat-dir` and `--gcc-dir` to add GNAT and GCC source checkouts.
Each option is optional.

```sh
bb-explorer --source-search-path "$BB_RUNTIMES/src" \
    --gnat-dir /path/to/gnat --gcc-dir /path/to/gcc
```
