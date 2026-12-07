#
# Copyright (C) 2026, AdaCore
#

"""Local HTTP server behind the explorer page.

Python owns the data and the code generation. The page is a thin client over
this JSON API. Only the stdlib is used, so the tool runs wherever the
prebuilder does.
"""

from __future__ import annotations

import errno
import inspect
import json
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast, override
from urllib.parse import parse_qs, urlparse

from component_explorer.catalog import Catalog
from component_explorer.codegen import copy_module, render

UI_PATH = Path(__file__).parent / "ui.html"


def _constructor_args(target: Any) -> str:
    """How to instantiate a copy of ``target``.

    A generator-backed target takes its variant as arguments. The values are
    read back off the instance, where the constructor stored them under the
    parameter's own name. A parameter that left no such attribute is written
    out as ``None``, for the reader to fill.
    """
    parameters = list(inspect.signature(type(target).__init__).parameters.values())[1:]
    args = []
    for parameter in parameters:
        if parameter.default is not inspect.Parameter.empty:
            continue
        value = getattr(target, parameter.name, None)
        args.append(f"{parameter.name}={value!r}")
    return ", ".join(args)


class ExplorerServer(ThreadingHTTPServer):
    """Holds the catalog so the handler can reach it without a global.

    The port is taken before the catalog exists: indexing costs half a minute,
    and finding out then that the port is busy wastes all of it. ``catalog``
    stays unset until ``bind`` hands it over, and no request can arrive before
    ``serve_forever``.
    """

    catalog: Catalog

    def __init__(
        self,
        address: tuple[str, int],
        roots: list[Path],
        allow_write: bool,
        *,
        read_roots: Sequence[Path] = (),
    ) -> None:
        super().__init__(address, Handler)
        self.write_roots = [r.resolve() for r in roots]
        self.read_roots = [*self.write_roots, *(r.resolve() for r in read_roots)]
        self.allow_write = allow_write


class Handler(BaseHTTPRequestHandler):
    @property
    def explorer(self) -> ExplorerServer:
        """The server that owns this handler, typed."""
        return cast(ExplorerServer, self.server)

    @override
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """Quiet by default: the per-request log buries the startup banner."""

    # --- plumbing ------------------------------------------------------------

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: Any, code: int = 200) -> None:
        self._send(code, json.dumps(payload).encode(), "application/json")

    def _error(self, message: str, code: int = 400) -> None:
        self._json({"error": message}, code)

    @staticmethod
    def _under_roots(path: Path, roots: list[Path]) -> bool:
        resolved = path.resolve()
        return any(resolved.is_relative_to(root) for root in roots)

    # --- routes --------------------------------------------------------------

    def do_GET(self) -> None:
        url = urlparse(self.path)
        query = parse_qs(url.query)
        catalog = self.explorer.catalog

        if url.path in ("/", "/index.html"):
            self._send(200, UI_PATH.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/summary":
            self._json(catalog.summary())
        elif url.path == "/api/runtime":
            try:
                self._json(catalog.runtime(query["target"][0], query["profile"][0]))
            except KeyError as exc:
                self._error(str(exc), 404)
        elif url.path == "/api/slot":
            try:
                self._json(catalog.slot_detail(query["slot"][0]))
            except KeyError as exc:
                self._error(str(exc), 404)
        elif url.path == "/api/component":
            try:
                self._json(catalog.component_detail(query["name"][0]))
            except KeyError as exc:
                self._error(str(exc), 404)
        elif url.path == "/api/source":
            self._source(query)
        else:
            self._error("no such route", 404)

    def _source(self, query: dict[str, list[str]]) -> None:
        raw = query.get("path", [""])[0]
        if not raw:
            self._error("missing path")
            return
        path = Path(raw)
        if not self._under_roots(path, self.explorer.read_roots):
            self._error("path outside the tool's source roots", 403)
            return
        if not path.is_file():
            self._error("not found", 404)
            return
        self._json(
            {
                "path": str(path),
                "text": path.read_text(errors="replace"),
                "metadata": self.explorer.catalog.resolution(str(path)),
            }
        )

    def do_POST(self) -> None:
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            self._error(f"bad JSON: {exc}")
            return

        if url.path == "/api/generate":
            modules = {
                c.name: c.module for c in self.explorer.catalog.components.values()
            }
            self._json({"code": render(payload, modules)})
        elif url.path == "/api/copy":
            self._copy(payload)
        elif url.path == "/api/write":
            self._write(payload)
        else:
            self._error("no such route", 404)

    def _copy(self, payload: dict[str, Any]) -> None:
        """A standalone module carrying a target, its ancestors and what they
        use."""
        catalog = self.explorer.catalog
        try:
            chain = catalog.class_chain(payload.get("target", ""))
        except KeyError as exc:
            self._error(f"no such target: {exc}", 404)
            return
        entries = [
            {
                "name": klass.__name__,
                "module": klass.__module__,
                "file": inspect.getsourcefile(klass) or "",
                "source": inspect.getsource(klass),
            }
            for klass in chain
        ]
        self._json(
            {
                "code": copy_module(
                    entries,
                    payload.get("class_name", "MyBoard"),
                    payload.get("name", "myboard"),
                    _constructor_args(catalog.instances[payload["target"]]),
                ),
                "chain": [entry["name"] for entry in entries],
            }
        )

    def _write(self, payload: dict[str, Any]) -> None:
        if not self.explorer.allow_write:
            self._error("server started without --allow-write", 403)
            return
        path = Path(payload.get("path", ""))
        if not path.name or not self._under_roots(path, self.explorer.write_roots):
            self._error("path outside the tool's source roots", 403)
            return
        if path.exists():
            self._error(f"{path} exists; pick another name", 409)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload.get("code", ""))
        self._json({"written": str(path)})


def bind(
    roots: list[Path],
    port: int,
    allow_write: bool,
    tries: int = 10,
    *,
    read_roots: Sequence[Path] = (),
) -> ExplorerServer:
    """Take a port, moving up to the next free one when it is busy.

    An explorer left running in another terminal is the common case, and it is
    not worth failing over: the banner says which port was taken. Pass
    ``--port 0`` to let the OS pick, or a single port with ``--strict-port``.

    :param tries: how many consecutive ports to try, starting at ``port``.
    :raises OSError: when none of them is free.
    """
    last: OSError | None = None
    for candidate in range(port, port + max(tries, 1)):
        try:
            return ExplorerServer(
                ("127.0.0.1", candidate), roots, allow_write, read_roots=read_roots
            )
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or port == 0:
                raise
            last = exc
    assert last is not None
    raise last


def serve(server: ExplorerServer, catalog: Catalog) -> None:
    """Run the explorer until interrupted."""
    server.catalog = catalog
    print(f"ready: http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
