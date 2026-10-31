#
# Copyright (C) 2026, AdaCore
#

"""Render a target definition module from the picks made in the explorer.

The output is meant to be dropped in ``targets/<arch>/`` and edited. It carries
what the picks decided: the class, its properties, its profiles, the components
it depends on, and the sources it registers itself. It carries nothing the tool
cannot know.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

PROFILE_FACTORIES = {
    "light": "light_profile",
    "light-tasking": "light_tasking_profile",
    "embedded": "embedded_profile",
    "cert": "cert_profile",
    "none": "none_profile",
}

HEADER = """#
# Copyright (C) 2026, AdaCore
#
"""


def _component_import(module: str) -> str:
    """Where a component is imported from: the ``components`` package re-exports
    its own, anything else is imported from the module that defines it."""
    if module.startswith("bb_runtimes_targets_gen.components."):
        return "bb_runtimes_targets_gen.components"
    return module


def _quote(value: Any) -> str:
    if isinstance(value, str):
        return f'"{value}"'
    return repr(value)


def _imports(spec: dict[str, Any], component_modules: dict[str, str]) -> str:
    """The import block: infrastructure first, then components grouped by module."""
    factories = sorted(
        {
            PROFILE_FACTORIES[p["base_profile"]]
            for p in spec.get("profiles", [])
            if p["base_profile"] in PROFILE_FACTORIES
        }
    )
    base = spec.get("base_class") or "Target"
    base_module = spec.get("base_module") or ""
    # A target inherited from another one brings its own import. Only the
    # plain Target base comes from the infrastructure package.
    infra = ([base] if base == "Target" else []) + list(factories)

    # Only what the emitted body actually names: a saved module has to pass the
    # repo's own lint.
    sources = spec.get("sources", {})
    abstract = []
    if sources.get("gnat") or sources.get("gnarl"):
        abstract += ["AbstractTarget", "Profile"]
    elif spec.get("profiles"):
        abstract.append("Profile")
    if spec.get("loaders"):
        abstract.append("Loader")

    needs_path = spec.get("loaders") or spec.get("profiles")
    stdlib = ["from pathlib import Path"] if needs_path else []
    lines = [*stdlib, "from typing import override", ""]
    if abstract:
        lines.append(
            "from rts_prebuilder.abstract_infrastructure import (\n"
            + "".join(f"    {n},\n" for n in sorted(set(abstract)))
            + ")"
        )
    lines.append("from rts_prebuilder.base_types import PlatformIdType")
    if infra:
        lines.append(
            "from bb_runtimes_targets_gen.concrete_infrastructure import (\n"
            + "".join(f"    {n},\n" for n in infra)
            + ")"
        )
    if base != "Target" and base_module:
        lines.append(f"from {base_module} import {base}")

    by_module: dict[str, list[str]] = {}
    for name in spec.get("components", []):
        module = _component_import(component_modules.get(name, ""))
        if module:
            by_module.setdefault(module, []).append(name)
    for module, names in sorted(by_module.items()):
        lines.append(
            f"from {module} import (\n"
            + "".join(f"    {n},\n" for n in sorted(names))
            + ")"
        )
    return "\n".join(lines)


def _properties(spec: dict[str, Any]) -> str:
    body = []
    for prop, value in sorted(spec.get("properties", {}).items()):
        body.append(
            f"    @property\n"
            f"    @override\n"
            f"    def {prop}(self) -> bool:\n"
            f"        return {value!r}\n"
        )
    return "\n".join(body)


def _profiles(spec: dict[str, Any]) -> str:
    profiles = spec.get("profiles", [])
    if not profiles:
        return ""
    entries = []
    for profile in profiles:
        factory = PROFILE_FACTORIES.get(profile["base_profile"])
        if factory is None:
            continue
        args = [f'self, Path("{profile["system_ads"]}")']
        if profile.get("name") and profile["name"] != profile["base_profile"]:
            args.append(f'name="{profile["name"]}"')
        entries.append(f"            {factory}({', '.join(args)}),")
    return (
        "    @property\n"
        "    @override\n"
        "    def profiles(self) -> list[Profile]:\n"
        "        return [\n" + "\n".join(entries) + "\n        ]\n"
    )


def _loaders(spec: dict[str, Any]) -> str:
    loaders = spec.get("loaders", [])
    if not loaders:
        return ""
    entries = []
    for loader in loaders:
        scripts = ", ".join(f"Path({_quote(s)})" for s in loader.get("scripts", []))
        trailing = "," if len(loader.get("scripts", [])) == 1 else ""
        entries.append(
            f'            Loader("{loader["name"]}", '
            f"linker_scripts=({scripts}{trailing})),"
        )
    return "        self.add_loaders(\n" + "\n".join(entries) + "\n        )"


def _init(spec: dict[str, Any]) -> str:
    components = spec.get("components", [])
    if not components:
        return ""
    adds = "\n".join(f"        self.add_dependency({c}())" for c in sorted(components))
    return (
        "    def __init__(self) -> None:\n        super().__init__()\n\n" + adds + "\n"
    )


def _contribute(spec: dict[str, Any]) -> str:
    sources = spec.get("sources", {})
    calls = []
    for lib, adder in (("gnat", "add_gnat_sources"), ("gnarl", "add_gnarl_sources")):
        paths = sources.get(lib, [])
        if not paths:
            continue
        args = "".join(f'            "{p}",\n' for p in paths)
        calls.append(f"        self.{adder}(\n{args}        )")
    loaders = _loaders(spec)
    if loaders:
        calls.append(loaders)
    if not calls:
        return ""
    return (
        "    @override\n"
        "    def contribute(self, target: AbstractTarget, profile: Profile) -> None:\n"
        + "\n".join(calls)
        + "\n"
    )


def render(spec: dict[str, Any], component_modules: dict[str, str]) -> str:
    """The target module text for one set of picks.

    :param spec: the picks, as the UI posts them.
    :param component_modules: component class name to defining module, from the
        catalog, used to write the imports.
    """
    class_name = spec.get("class_name") or "NewTarget"
    base = spec.get("base_class") or "Target"

    blocks = [
        f"    @property\n"
        f"    @override\n"
        f"    def name(self) -> str:\n"
        f'        return "{spec.get("name", "newtarget")}"\n',
        f"    @property\n"
        f"    @override\n"
        f"    def target(self) -> str:\n"
        f'        return "{spec.get("triple", "arm-eabi")}"\n',
        f"    @property\n"
        f"    @override\n"
        f"    def platform(self) -> PlatformIdType:\n"
        f'        return "{spec.get("platform", "bb")}"\n',
        _properties(spec),
        _profiles(spec),
        _init(spec),
        _contribute(spec),
    ]
    body = "\n".join(b for b in blocks if b.strip())

    return (
        HEADER
        + "\n"
        + _imports(spec, component_modules)
        + "\n\n\n"
        + f"class {class_name}({base}):\n"
        + body
        + "\n\nTARGETS = [\n"
        + f"    {class_name}(),\n"
        + "]\n"
    )


NAME_PROPERTY = """    @property
    @override
    def name(self) -> str:
        return "{name}"

"""


def _method_span(lines: list[str], index: int) -> tuple[int, int]:
    """The whole method around the ``def`` on ``index``: its decorators above,
    its body below, up to the next thing at the same indent."""
    indent = len(lines[index]) - len(lines[index].lstrip())
    start = index
    while start and lines[start - 1].lstrip().startswith("@"):
        start -= 1
    end = index + 1
    for offset in range(index + 1, len(lines)):
        stripped = lines[offset].strip()
        if stripped and len(lines[offset]) - len(lines[offset].lstrip()) <= indent:
            break
        end = offset + 1
    return start, end


def _class_body_start(lines: list[str], header: int) -> int:
    """Index of the first statement of a class, docstring skipped."""
    body = header + 1
    if body >= len(lines):
        return body
    stripped = lines[body].lstrip()
    quote = stripped[:3]
    if quote not in ('"""', "'''"):
        return body
    if stripped.endswith(quote) and len(stripped) > 3:
        return body + 1
    for index in range(body + 1, len(lines)):
        if quote in lines[index]:
            return index + 1
    return body


def _rename_class(source: str, old_class: str, new_class: str, new_name: str) -> str:
    """The class renamed, answering ``new_name`` as its runtime name.

    A copy that kept the original's ``name`` would generate a second runtime
    called the same thing. The whole property is replaced rather than its return
    statement: some targets compute the name from a variant flag, and rewriting
    one branch of that would leave the other answering for the original.
    """
    lines = re.sub(
        rf"\bclass {re.escape(old_class)}\b", f"class {new_class}", source, count=1
    ).splitlines(keepends=True)

    for index, line in enumerate(lines):
        if re.match(r"\s*def name\(self\)", line):
            start, end = _method_span(lines, index)
            replacement = [NAME_PROPERTY.format(name=new_name)]
            return "".join(lines[:start] + replacement + lines[end:])

    header = next(
        i for i, line in enumerate(lines) if line.lstrip().startswith("class ")
    )
    lines.insert(_class_body_start(lines, header), NAME_PROPERTY.format(name=new_name))
    return "".join(lines)


def _bound_names(node: ast.stmt) -> list[str]:
    """The names an import statement binds."""
    if isinstance(node, ast.Import):
        return [(a.asname or a.name.split(".")[0]) for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [(a.asname or a.name) for a in node.names]
    return []


def _top_level_name(node: ast.stmt) -> str | None:
    """The name a top-level definition binds, for the ones worth copying."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        return target.id if isinstance(target, ast.Name) else None
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    return None


def _uses(text: str, name: str) -> bool:
    return re.search(rf"\b{re.escape(name)}\b", text) is not None


def copy_module(
    chain: list[dict[str, Any]],
    new_class: str,
    new_name: str,
    constructor_args: str = "",
) -> str:
    """A standalone module holding a target and everything it is made of.

    ``chain`` is the target's class and its ancestors written in this repo, base
    first, each with the module source it comes from. Their classes are copied
    verbatim. Then anything else those modules define and the copies use is
    pulled in after them. That repeats until nothing new is named.

    What is left unresolved is imported. Only the import lines whose name still
    appears survive, so the module lints clean.

    :param chain: ``{"name", "module", "file", "source"}`` per class, base first.
    :param new_class: the name the leaf class takes.
    :param new_name: the runtime name the leaf answers.
    :param constructor_args: what to pass when instantiating it, for a target
        whose class takes arguments.
    :returns: the module text.
    """
    copied = {entry["name"] for entry in chain}
    classes = [
        (
            _rename_class(entry["source"], entry["name"], new_class, new_name)
            if index == len(chain) - 1
            else entry["source"]
        )
        for index, entry in enumerate(chain)
    ]

    files: list[str] = []
    for entry in chain:
        if entry["file"] not in files:
            files.append(entry["file"])

    imports: list[tuple[list[str], str]] = []
    helpers: list[tuple[str, str]] = []
    for path in files:
        text = Path(path).read_text()
        tree = ast.parse(text)
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                imports.append(
                    (_bound_names(node), ast.get_source_segment(text, node) or "")
                )
                continue
            name = _top_level_name(node)
            if name and name not in copied:
                helpers.append((name, ast.get_source_segment(text, node) or ""))

    # A helper the copies use may use another one, so keep pulling until the
    # text stops naming anything new.
    body = "\n".join(classes)
    taken: list[str] = []
    changed = True
    while changed:
        changed = False
        for name, source in helpers:
            if name in taken or not _uses(body, name):
                continue
            taken.append(name)
            body = source + "\n" + body
            changed = True

    kept: list[str] = []
    for names, source in imports:
        if source and source not in kept and any(_uses(body, n) for n in names):
            kept.append(source)

    return (
        HEADER
        + "\n"
        + "\n".join(kept)
        + "\n\n\n"
        + body.rstrip()
        + "\n\n\nTARGETS = [\n"
        + f"    {new_class}({constructor_args}),\n"
        + "]\n"
    )
