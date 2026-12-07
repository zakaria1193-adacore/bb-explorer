#
# Copyright (C) 2026, AdaCore
#

"""Entry point of the component explorer."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def env_search_paths() -> list[Path]:
    """The GCC and GNAT checkouts ``BB_RUNTIMES_SOURCE_PATH`` points at, when
    they exist. Most runtime units come from there, and without them the file
    contents and the Ada unit names are missing from the page."""
    raw = os.environ.get("BB_RUNTIMES_SOURCE_PATH", "")
    return [path for path in (Path(p) for p in raw.split(":") if p) if path.is_dir()]


def show_indexing_progress(completed: int, total: int) -> None:
    width = 24
    filled = width * completed // total if total else width
    bar = "#" * filled + "-" * (width - filled)
    print(
        f"\rIndexing targets [{bar}] {completed:>{len(str(total))}}/{total}",
        end="\n" if completed == total else "",
        file=sys.stderr,
        flush=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bb-explorer",
        description="Browse what every component provides, and build a target "
        "definition by picking implementations.",
    )
    parser.add_argument(
        "--gnat-dir",
        type=Path,
        help="Path to a GNAT checkout. Search it before the source search paths.",
    )
    parser.add_argument(
        "--gcc-dir",
        type=Path,
        help="Path to a GCC checkout. Search it after the source search paths.",
    )
    parser.add_argument(
        "--source-search-path",
        action="append",
        default=[],
        type=Path,
        help="Additional source directory (repeatable). The explorer "
        "automatically searches src/ when the target package comes from a checkout.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port to listen on. When busy, the next free one is used; 0 lets "
        "the OS pick.",
    )
    parser.add_argument(
        "--strict-port",
        action="store_true",
        help="Fail instead of moving to the next free port.",
    )
    variant_options = parser.add_mutually_exclusive_group()
    variant_options.add_argument(
        "--sample-variants",
        type=int,
        default=20,
        metavar="COUNT",
        help="Index at most COUNT variants per generator using a repeatable "
        "sample (default: %(default)s). The catalog can miss contributions "
        "from omitted variants.",
    )
    variant_options.add_argument(
        "--all-variants",
        dest="sample_variants",
        action="store_const",
        const=None,
        help="Index every variant from every generator.",
    )
    parser.add_argument(
        "--allow-write",
        action="store_true",
        help="Let the page write a generated target module to disk. Off by "
        "default: the page otherwise only shows the code for you to copy.",
    )
    args = parser.parse_args(argv)
    if args.sample_variants is not None and args.sample_variants < 1:
        parser.error("--sample-variants requires a positive count")

    import bb_runtimes_targets_gen
    from rts_prebuilder.end_user_data.gnat_gcc_dir_selector import (
        set_gccdir,
        set_gnatdir,
    )

    read_roots = []
    for option, path, configure in (
        ("--gnat-dir", args.gnat_dir, set_gnatdir),
        ("--gcc-dir", args.gcc_dir, set_gccdir),
    ):
        if path is not None:
            path = path.expanduser().resolve()
            if not path.is_dir():
                parser.error(f"{option} requires an existing directory: {path}")
            configure(path)
            read_roots.append(path)

    from component_explorer.catalog import Catalog
    from component_explorer.server import bind, serve

    roots = [
        *env_search_paths(),
        *(path.expanduser() for path in args.source_search_path),
    ]
    checkout_roots = []
    package_dir = Path(bb_runtimes_targets_gen.__file__).resolve().parent
    if package_dir.parts[-3:-1] == ("support", "bb_runtimes_targets_gen"):
        checkout = package_dir.parents[2]
        if (checkout / "src").is_dir():
            roots.insert(0, checkout / "src")
            checkout_roots.append(checkout)

    # Bind first: indexing takes about half a minute, and a busy port must not
    # cost that before it is reported.
    server = bind(
        [*checkout_roots, *roots],
        args.port,
        args.allow_write,
        tries=1 if args.strict_port else 10,
        read_roots=read_roots,
    )
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"component explorer on {url} (indexing)", flush=True)
    if args.sample_variants is not None:
        print(f"Sampling up to {args.sample_variants} variants per generator", flush=True)
    catalog = Catalog(
        roots,
        sample_variants=args.sample_variants,
        on_progress=show_indexing_progress if sys.stderr.isatty() else None,
    )
    summary = catalog.summary()
    variants = [v for slot in summary["slots"] for v in slot["variants"]]
    found = sum(1 for v in variants if v["resolved"])
    named = sum(1 for v in variants if v["unit"])
    print(
        f"{len(summary['targets'])} targets, {len(summary['components'])} "
        f"components, {len(summary['slots'])} runtime files, "
        f"{len(summary['errors'])} errors",
        flush=True,
    )
    print(
        f"{found} of {len(variants)} files found, {named} Ada units named",
        flush=True,
    )
    if found < len(variants):
        print(
            "For GNAT and GCC checkouts, use --gnat-dir and --gcc-dir. "
            "For extra source directories, use BB_RUNTIMES_SOURCE_PATH "
            "or --source-search-path.",
            flush=True,
        )

    serve(server, catalog)
    return 0


if __name__ == "__main__":
    sys.exit(main())
