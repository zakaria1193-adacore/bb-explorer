# BB Explorer

BB Explorer is a local web interface for browsing bare-board Ada runtime
sources and drafting a target definition for a new board.

## Running BB Explorer

Use Python 3.12 or later and a `bb-runtimes` checkout. If the checkout is
outside `~/work/toolchain/bb-smp`, export `BB_RUNTIMES` with its path. To build
Libadalang, the setup script requires Linux, Alire (`alr`), and GMP development
files (`libgmp-dev` on Debian and Ubuntu).

From the BB Explorer checkout, run these commands:

```sh
python3 -m venv .venv
. .venv/bin/activate
./install-prerquisites.sh
make run
```

Open the URL printed by the server. The default is `http://127.0.0.1:8765/`.
With the virtual environment active, you can also start the server with
`bb-explorer`.

## Browsing runtimes and drafting targets

- **Targets** shows the components, switches, and source files for a target
  and profile. Search for a source by file name or Ada unit name.
- **Components** shows what a component provides and which targets use it.
- **Build a target** generates a target definition from your selections.
  Use **Inherit in new target** on an existing target to use it as a base.

## Adding source directories

The explorer searches the runtime checkout's `src/` directory automatically.
Use `--source-search-path` to add another source directory:

```sh
bb-explorer --source-search-path /path/to/extra/sources
```

AdaCore developers can also supply GNAT and GCC checkouts. Each option is
optional:

```sh
make run EXPLORER_ARGS="--gnat-dir /path/to/gnat --gcc-dir /path/to/gcc"
```

Run `bb-explorer --help` for all options.
