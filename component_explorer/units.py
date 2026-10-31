#
# Copyright (C) 2026, AdaCore
#

"""Ada unit name of a source file, so a slot can be found by either name.

The runtime installs krunched file names: nothing in ``s-bbbosu.adb`` says
``System.BB.Board_Support``, and that is the name an engineer remembers. So each
Ada source is read once and its unit name recorded.

libadalang does the reading. It is required, not optional, because the name
has to be right for every unit. A regexp scan gives up on generics and
separates without saying so.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:  # libadalang ships with a GNAT install, not with this repo.
    import libadalang as lal
except ImportError as exc:  # pragma: no cover - depends on the environment
    raise ImportError(
        "the component explorer needs libadalang, which comes with a GNAT "
        "install: put its site-packages on PYTHONPATH, or run under the "
        "Python that ships with GNAT"
    ) from exc


class UnitNamer:
    """Reads unit names through libadalang, caching one answer per file."""

    def __init__(self) -> None:
        self.context: Any = lal.AnalysisContext()
        self._cache: dict[str, str | None] = {}

    def of(self, path: str | None) -> str | None:
        """Unit name of an Ada source, or None for a non-Ada or unreadable file."""
        if not path or Path(path).suffix not in (".ads", ".adb"):
            return None
        if path not in self._cache:
            self._cache[path] = self._read(path)
        return self._cache[path]

    def _read(self, path: str) -> str | None:
        """Name of the first compilation unit, or None when the file has none.

        A source holding only pragmas parses to a ``PragmaNodeList`` root, so
        the root is not always a compilation unit.
        """
        root = self.context.get_from_file(path).root
        if isinstance(root, lal.CompilationUnitList):
            compilation_units = list(root)
        elif isinstance(root, lal.CompilationUnit):
            compilation_units = [root]
        else:
            return None
        names = [self._name_of(cu) for cu in compilation_units]
        return next((name for name in names if name), None)

    @staticmethod
    def _name_of(cu: Any) -> str | None:
        """Unit name spelled as the source spells it.

        ``p_syntactic_fully_qualified_name`` goes through symbols, and Ada being
        case-insensitive those are canonicalized to lower case. The defining
        name keeps the source text, which is what a reader searches for.
        """
        decl = cu.p_decl
        defining_name = decl.p_defining_name if decl is not None else None
        if defining_name is None:
            return None
        name: str = defining_name.text
        body = cu.f_body
        if isinstance(body, lal.Subunit):
            name = f"{body.f_name.text}.{name}"
        return name
