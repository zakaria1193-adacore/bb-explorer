# BB explorer

A local web UI over the component model. It answers the question a new board
port starts with: this runtime file has several implementations, which component
carries the one I want.

Use Python 3.12 or later. Run the setup script in an active virtual environment.
The script installs BB Explorer in editable mode. It asks before replacing an
existing non-editable installation. For missing dependencies, it uses
`BB_RUNTIMES` for the two runtime packages and the
[Libadalang Alire crate](https://alire.ada.dev/crates/libadalang) for the Python
bindings.
The Alire build requires Linux, `alr` on `PATH`, and GMP development files
(`libgmp-dev` on Ubuntu and Debian).

Run the explorer from this checkout with `make`:

```sh
cd ~/my_repos/bb-explorer
python3 -m venv .venv
. .venv/bin/activate
./install-prerquisites.sh
make
make run EXPLORER_ARGS="--port 9000"
make run BB_RUNTIMES=~/work/toolchain/bb-smp EXPLORER_ARGS="--allow-write"
```

`BB_RUNTIMES` defaults to `~/work/toolchain/bb-smp`.
`PYTHON` selects the Python interpreter and defaults to `python3`.
The Makefile uses the support packages directly from the selected checkout and preserves your existing `PYTHONPATH`.

Run the installed command in the same virtual environment.

```sh
bb-explorer
```

The server listens at `http://127.0.0.1:8765/` by default.
You can also launch it with `python3 -m component_explorer` and the same arguments.

```sh
bb-explorer --port 9000
bb-explorer --source-search-path ~/work/toolchain/bb-smp/src
```

The port is taken before anything else, and the URL is printed straight away so
it can be clicked while the index builds. A busy port moves the server to the
next free one, unless `--strict-port` is given.

Startup instantiates every target, walks every profile it offers, and runs each
component's `contribute` to record what that component alone registers. The
files a target only names, which the engine installs (its build scripts, its
readme, its linker spec, the scripts its loaders name), are recorded against the
target. That
sweep takes about half a minute; the page is served from the result.

## The three views

`Targets` lists every target the repo defines. Pick one and you get its
composition in the two groups the model has: the target's own tree, resolved for
every profile, and the components carried by the profile, picked on that second
group. Then the switches each component registers, and the full source list: one
row per file, with the slot it fills, the variant that fills it, and the
component that put it there. Clicking a row shows the file. Clicking a
component shows its switches, everything else it provides, and where its class
lives.

Switches are split the way the model splits them: the runtime's own build, the
application build, the application link, and the project externals, each by
switch group.

A runtime's source table filters on the file name or on the Ada unit, so
`bbbosu` and `board_support` find the same rows.

`Components` is the same data read the other way. Pick a component and you get
what it depends on, what it is a dependency of, the switches it registers, the
files it carries with the slot each one fills, and the targets that use it. A
component does not register the same set every time, since `contribute` sees the
(target, profile): each switch and each file says whether it is always
registered or only for some targets or some profiles, and hovering gives the
count of runtimes behind that. A component chip anywhere in the page opens it
here.

A slot is an installed file name with the `__variant` marker stripped, so
`gnarl/s-bbbosu.adb` collects `s-bbbosu__armv7m.adb`, `s-bbbosu__leon3.adb` and
the rest. Clicking the library chip on a file opens its slot in the inspector:
every implementation of it, the components providing each, and the targets
using them. From there, Add to new target takes the component, or Add file only
takes the file as a direct `add_gnat_sources` / `add_gnarl_sources`.

`Build a target` turns the picks into a target module: class, properties,
profiles, loaders, `add_dependency` calls, and the leftover sources. The result
is a starting point to edit, not a finished port. Copy it, or pass
`--allow-write` to save it under the repo from the page.

A port that starts from an existing board derives from it: open that target and
press Inherit in new target. The generated class names it as its base and
imports it, so everything it declares comes along and only the differences are
written.

## Notes

Slots come from `SourceFile.dest_path`, which the model already strips the
variant marker from, so grouping the variants needs no Ada parsing.

Libadalang reads Ada unit names from the source files.

When the target package comes from a checkout, the explorer automatically
searches that checkout's `src/` directory. Use `--source-search-path` or
`BB_RUNTIMES_SOURCE_PATH` to add source directories.

The GNAT and GCC checkout options are for AdaCore developers only.

Use `--gnat-dir` to search the GNAT manifest and runtime libraries. Use
`--gcc-dir` to search paths relative to the GCC checkout. Both options are
optional.
