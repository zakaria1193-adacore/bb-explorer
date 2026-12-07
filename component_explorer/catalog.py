#
# Copyright (C) 2026, AdaCore
#

"""Index of what every component contributes, built by running the real model.

The explorer answers two questions, and both need the same sweep: which
components provide a given runtime file (so a new target can pick one), and what
an existing target ends up with. The index records each node's *own*
contribution for every profile of each selected target.

A slot is the installed file name (``SourceFile.dest_path``), which already has
the ``__variant`` marker stripped. That is what makes the view possible without
parsing Ada: ``s-bbbosu__armv7m.adb`` and ``s-bbbosu__leon3.adb`` are two
variants of the one slot ``gnarl/s-bbbosu.adb``.
"""

from __future__ import annotations

import inspect
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from random import Random
from typing import Any, cast

from bb_runtimes_targets_gen.concrete_infrastructure.engine_interface import (
    engine_interface,
)
from bb_runtimes_targets_gen.targets import TARGETS
from rts_prebuilder.abstract_infrastructure import (
    AbstractTarget,
    AbstractTargetGenerator,
    GprSwitches,
    Loader,
    Profile,
    SourceFile,
    SourcesAndFlagsComponent,
    dest_name,
)
from rts_prebuilder.base_types import UnresolvedPath
from rts_prebuilder.engine.infrastructure_interface import get_resolver
from rts_prebuilder.engine.profile_specializer import libs_tuple
from rts_prebuilder.engine.profile_specializer import runtime_loaders
from rts_prebuilder.engine.profile_specializer import target_data_sources

from component_explorer.units import UnitNamer

# Target properties worth showing next to a target, and worth offering when
# defining a new one: the ones a component's contribute() actually branches on.
TARGET_PROPERTIES = (
    "is_64bit",
    "is_os_target",
    "has_fpu",
    "has_single_precision_fpu",
    "has_double_precision_fpu",
    "has_timer_64",
    "has_small_memory",
    "has_huge_memory",
    "has_compare_and_swap",
    "has_cplusplus_support",
    "use_semihosting_io",
    "has_command_line_arguments",
    "supports_gc_sections",
    "uses_eh_frame_unwinding",
)


@dataclass
class ComponentInfo:
    """What one component class is, and what it was seen contributing."""

    name: str
    module: str
    doc: str
    is_target: bool
    file: str = ""
    line: int | None = None
    deps: list[str] = field(default_factory=list)
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Every file this component registers, keyed by source path, each with the
    slot it fills and the unit it declares."""

    slots: set[str] = field(default_factory=set)
    targets: set[str] = field(default_factory=set)
    switches: set[str] = field(default_factory=set)
    """Every switch this component was seen registering, as
    ``<channel>.<group>: <switch>``, so the same -mcpu in two groups stays two
    entries."""

    runs: int = 0
    """Runtimes this component was resolved for, the denominator every entry
    below is counted against."""

    entry_runs: dict[str, int] = field(default_factory=dict)
    """How many of those runtimes registered a given entry, keyed by file
    variant or by switch."""

    varies: dict[str, set[str]] = field(default_factory=dict)
    """What an entry's presence depends on: ``target``, ``profile``, or both.
    An entry absent from this mapping was registered by every run, so
    ``contribute`` added it unconditionally."""

    cur_target: str = ""
    """Target being indexed, so a tally can be closed when the next one starts."""

    cur_runs: int = 0
    """Runtimes of ``cur_target`` this component was resolved for."""

    cur_hits: dict[str, int] = field(default_factory=dict)
    """Entry tallies within ``cur_target``, reset with it."""


@dataclass
class VariantInfo:
    """One implementation of a slot, and who offers it."""

    variant: str
    providers: set[str] = field(default_factory=set)
    targets: set[str] = field(default_factory=set)
    resolved: str | None = None
    unit: str | None = None
    """Ada unit the file declares, when it is Ada and was found on disk."""


def all_targets(sample_variants: int | None = None) -> list[AbstractTarget]:
    """Return all direct targets and up to sample_variants variants per generator."""
    out: list[AbstractTarget] = []
    for item in TARGETS:
        if isinstance(item, AbstractTarget):
            out.append(item)
        elif isinstance(item, AbstractTargetGenerator):
            variants = list(item.generate_variants())
            if sample_variants is not None and len(variants) > sample_variants:
                indices = Random(0).sample(range(len(variants)), sample_variants)
                variants = [variants[index] for index in sorted(indices)]
            out.extend(item.instantiate(variant) for variant in variants)
    return out


def _walk(root: SourcesAndFlagsComponent) -> list[SourcesAndFlagsComponent]:
    """``root`` and every dependency below it, each node once."""
    seen: set[int] = set()
    out: list[SourcesAndFlagsComponent] = []

    def visit(node: SourcesAndFlagsComponent) -> None:
        if id(node) in seen:
            return
        seen.add(id(node))
        out.append(node)
        for dep in node.get_dependencies():
            visit(dep)

    visit(root)
    return out


def _own_contribution(
    node: SourcesAndFlagsComponent, target: AbstractTarget, profile: Profile
) -> dict[str, Any]:
    """Every channel as this node alone fills it, dependencies excluded.

    ``_run_contribute`` is private because entries are meant to be read through
    the aggregating ``get_*``. The explorer is the one caller that needs the
    per-node split. Saying which component a file or a switch came from is its
    whole point.
    """
    return dict(node._run_contribute(target, profile))


def _fields_of(switches: GprSwitches) -> dict[str, list[str]]:
    """One switch set as a name-to-switches mapping, empty fields dropped."""
    return {
        f.name: list(getattr(switches, f.name))
        for f in fields(switches)
        if getattr(switches, f.name)
    }


def _flags_of(buffers: dict[str, Any]) -> dict[str, Any]:
    """The switch channels of one contribution, empty fields dropped.

    A loader's ``link_switches`` are switches like any other. They just depend
    on the ``-XLOADER`` the end user picks. So they are read here too, not in
    the loader panel alone.
    """
    build = _fields_of(buffers["runtime_build_switches"])
    build |= {
        name: list(buffers[channel])
        for name, channel in (
            ("gnarl", "runtime_gnarl_switches"),
            ("debug", "runtime_debug_switches"),
        )
        if buffers[channel]
    }
    return {
        "runtime_build_switches": build,
        "app_switches": _fields_of(buffers["app_switches"]),
        "gpr_externals": [str(e) for e in buffers["gpr_externals"]],
        "loader_link_switches": {
            loader.name: list(loader.link_switches)
            for loader in buffers["loaders"]
            if loader.link_switches
        },
    }


def _script_loaders(loaders: Sequence[Loader]) -> dict[str, list[str]]:
    """Script path to the loaders naming it, so a file under ``ld`` says which
    ``-XLOADER`` values pull it in."""
    out: dict[str, list[str]] = {}
    for loader in loaders:
        for script in (*loader.linker_scripts, *loader.included_scripts):
            out.setdefault(str(script), []).append(loader.name)
    return out


def _loader_script_sources(loaders: Sequence[Loader]) -> list[SourceFile]:
    """The ``ld`` files the given loaders name, as the engine installs them.

    ``target_data_sources`` builds the same list for the whole runtime, which
    would credit every script to the target. Going loader by loader keeps each
    script with the component that declared it.
    """
    scripts = dict.fromkeys(
        script
        for loader in loaders
        for script in (*loader.linker_scripts, *loader.included_scripts)
    )
    return [
        SourceFile(unresolved_src_path=UnresolvedPath(script), dest_subdir=Path("ld"))
        for script in scripts
    ]


def _flags_empty(flags: dict[str, Any]) -> bool:
    """Whether a component contributed no switch at all."""
    return not any(flags.values())


def _tree_of(
    node: SourcesAndFlagsComponent, counts: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """One node of the composition tree, with what it alone contributes.

    The graph is walked as written rather than flattened, so a reader sees which
    component pulled in which: ``ArmV7MTarget`` composing ``ArmV7MArch``
    composing ``CortexMArch`` is the answer to where a file came from.
    """
    name = type(node).__name__
    own = counts.get(name, {"units": [], "others": {}, "switches": []})
    return {
        "name": name,
        "kind": "target" if isinstance(node, AbstractTarget) else "component",
        "units": sorted(set(own["units"])),
        "others": {ext: sorted(set(n)) for ext, n in own["others"].items()},
        "switches": list(dict.fromkeys(own["switches"])),
        "children": [_tree_of(dep, counts) for dep in node.get_dependencies()],
    }


def _system_ads_source(system_ads: Path) -> str:
    """Where a profile's system.ads is looked up: bare names live under
    ``system/``, a path carrying a directory is used as it stands. Same rule as
    the specializer's, so the file shown is the file installed."""
    if system_ads.parent != Path("."):
        return str(system_ads)
    return str(Path("system") / system_ads)


def _slot_of(source: SourceFile) -> str:
    """``<lib>/<installed name>`` for a source, ``<root>`` for a runtime-root file."""
    lib = str(source.dest_subdir) if source.dest_subdir is not None else "<root>"
    return f"{lib}/{source.dest_path}"


def _source_of_class(klass: type) -> tuple[str, int | None]:
    """Module file and first line of a class, for the "open the code" links."""
    try:
        path = inspect.getsourcefile(klass)
        _, line = inspect.getsourcelines(klass)
        return (path or "", line)
    except (OSError, TypeError):
        return ("", None)


class Catalog:
    """The whole index, built once and served read-only."""

    def __init__(
        self,
        search_paths: list[Path],
        *,
        sample_variants: int | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        engine_interface.self_register()
        self.resolver = get_resolver()
        if search_paths:
            self.resolver.add_search_paths(*search_paths)

        self.units = UnitNamer()
        self.classes: dict[str, type] = {}
        """Target name to its class, for the copy view."""

        self.instances: dict[str, AbstractTarget] = {}
        """Target name to the instance itself: a generator-backed target is
        built with arguments, and the copy has to reproduce that call."""

        self.target_classes: dict[str, str] = {}
        """Every class a new target could derive from, to its module: the target
        classes and the intermediate ones they share, which is what a port
        starts from."""
        self.components: dict[str, ComponentInfo] = {}
        self.slots: dict[str, dict[str, VariantInfo]] = {}
        self.targets: dict[str, dict[str, Any]] = {}
        self.errors: list[str] = []

        self.resolutions: dict[str, dict[str, Any]] = {}
        """On-disk path to the resolution metadata a prebuild run would write to
        ``prebuild_resolution_record.csv``."""

        self._git: dict[Path, dict[str, Any]] = {}
        """Repository root to its revision and dirty flag."""

        self._build(sample_variants, on_progress)

    def _resolve(self, unresolved: str) -> str | None:
        """On-disk path of a source, or None when it is not under the search paths."""
        try:
            resolved = self.resolver.resolve(UnresolvedPath(Path(unresolved)))
        except Exception:
            return None
        self._record_resolution(unresolved, resolved)
        return str(resolved)

    def _record_resolution(self, unresolved: str, resolved: Path) -> None:
        """Keep the metadata of the resolution that just happened.

        The explorer never installs a runtime, so the record the prebuilder
        writes on install is never produced here. The resolver keeps the same
        record in memory for every resolve, and the last one is this call's.
        Reading it costs nothing and needs no second resolution pass.
        """
        record = self.resolver._resolution_records[-1]  # noqa: SLF001
        self.resolutions[str(record.resolved_path)] = {
            "unresolved_src_path": unresolved,
            "outcome": str(record.outcome),
        } | self._git_of(record.resolved_path)

    def _git_of(self, path: Path) -> dict[str, Any]:
        """Revision and dirty flag of the checkout holding ``path``.

        The prebuilder asks git per file, which it can afford because it runs
        once per install. The explorer resolves thousands of files at startup,
        so the answer is cached per repository. ``git status`` reports the whole
        worktree either way, so the cached answer is the same one.
        """
        try:
            top = Path(
                subprocess.check_output(
                    ["git", "rev-parse", "--show-toplevel"],
                    cwd=path.parent,
                    text=True,
                    stderr=subprocess.DEVNULL,
                ).strip()
            )
        except (subprocess.CalledProcessError, OSError):
            return {"git_revision": None, "git_dirty": None}

        info = self._git.get(top)
        if info is None:
            info = {"git_revision": None, "git_dirty": None}
            try:
                info["git_revision"] = subprocess.check_output(
                    ["git", "-C", str(top), "rev-parse", "HEAD"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                ).strip()
                info["git_dirty"] = bool(
                    subprocess.check_output(
                        ["git", "-C", str(top), "status", "--porcelain"],
                        text=True,
                        stderr=subprocess.DEVNULL,
                    ).strip()
                )
            except (subprocess.CalledProcessError, OSError):
                pass
            self._git[top] = info
        return info

    def resolution(self, path: str) -> dict[str, Any] | None:
        """Resolution metadata of an on-disk path, or None when the explorer
        never resolved it."""
        return self.resolutions.get(str(Path(path).resolve()))

    def _record_component(
        self, node: SourcesAndFlagsComponent, target_name: str
    ) -> ComponentInfo:
        klass = type(node)
        info = self.components.get(klass.__name__)
        if info is None:
            path, line = _source_of_class(klass)
            info = ComponentInfo(
                name=klass.__name__,
                module=klass.__module__,
                # __doc__, not getdoc: the latter inherits, so every component
                # without one would show the base class's essay.
                doc=inspect.cleandoc(klass.__doc__ or ""),
                is_target=isinstance(node, AbstractTarget),
                file=path,
                line=line,
                deps=[type(d).__name__ for d in node.get_dependencies()],
            )
            self.components[klass.__name__] = info
        info.targets.add(target_name)

        # Targets are indexed one after the other, so a tally per target needs
        # no per-entry target set: it is closed when the next target opens.
        if info.cur_target != target_name:
            _close_target(info)
            info.cur_target = target_name
            info.cur_runs = 0
            info.cur_hits = {}
        info.runs += 1
        info.cur_runs += 1
        return info

    def _record_entry(self, info: ComponentInfo, key: str) -> None:
        """Count one file or switch this component registered in the runtime
        being indexed."""
        if key not in info.entry_runs and info.runs > info.cur_runs:
            # First seen here, and the component already ran for earlier
            # targets: those did not register it.
            info.varies.setdefault(key, set()).add("target")
        info.entry_runs[key] = info.entry_runs.get(key, 0) + 1
        info.cur_hits[key] = info.cur_hits.get(key, 0) + 1

    def _build(
        self,
        sample_variants: int | None,
        on_progress: Callable[[int, int], None] | None,
    ) -> None:
        targets = all_targets(sample_variants)
        for completed, target in enumerate(targets):
            if on_progress is not None:
                on_progress(completed, len(targets))
            try:
                profiles = target.profiles
            except Exception as exc:
                self.errors.append(f"{type(target).__name__}.profiles: {exc}")
                continue

            entry = self._target_entry(target)
            self.targets[target.name] = entry
            self._record_target_classes(type(target))
            self.classes[target.name] = type(target)
            self.instances[target.name] = target

            for profile in profiles:
                entry["profiles"].append(self._index_runtime(target, profile))

        for info in self.components.values():
            _close_target(info)

        if on_progress is not None:
            on_progress(len(targets), len(targets))

    def _record_target_classes(self, klass: type) -> None:
        """The class and the ones it derives from, as far as they are defined
        here: an intermediate like ``Aarch64Target`` is a base worth offering
        even though no target goes by that name."""
        for ancestor in klass.__mro__:
            if ancestor.__module__.startswith("bb_runtimes_targets_gen"):
                self.target_classes[ancestor.__name__] = ancestor.__module__

    def _target_entry(self, target: AbstractTarget) -> dict[str, Any]:
        """What a target is, before any of its runtimes is indexed."""
        path, line = _source_of_class(type(target))
        # bb_runtimes_targets_gen.targets.<arch>[.<family>]: the tree the
        # sources are already organised in, which is how a reader looks for a
        # board.
        parts = type(target).__module__.split(".")
        return {
            "name": target.name,
            "cls": type(target).__name__,
            "module": type(target).__module__,
            "arch": parts[2] if len(parts) > 2 else "other",
            "family": parts[3] if len(parts) > 3 else "",
            "file": path,
            "line": line,
            "triple": _safe(lambda: target.target),
            "platform": _safe(lambda: target.platform),
            "properties": {
                prop: _safe(lambda p=prop: getattr(target, p))
                for prop in TARGET_PROPERTIES
            },
            "loaders": _safe(
                lambda: self._loaders_of(target, target.profiles[0]), default=[]
            ),
            "profiles": [],
        }

    def _loaders_of(
        self, target: AbstractTarget, profile: Profile
    ) -> list[dict[str, Any]]:
        """The link configurations a target offers, scripts resolved so the
        inspector can show them. Any profile of the target gives the same
        answer unless a component gates its loaders on one."""
        out: list[dict[str, Any]] = []
        loaders = runtime_loaders(target, profile)
        owners = self._loader_owners(target, profile)
        default = target.default_loader or (loaders[0].name if loaders else None)
        for loader in loaders:
            out.append(
                {
                    "name": loader.name,
                    "default": loader.name == default,
                    "owner": owners.get(loader.name),
                    "linker_scripts": [
                        self._script_entry(s) for s in loader.linker_scripts
                    ],
                    "included_scripts": [
                        self._script_entry(s) for s in loader.included_scripts
                    ],
                    "link_switches": list(loader.link_switches),
                }
            )
        return out

    def _loader_owners(
        self, target: AbstractTarget, profile: Profile
    ) -> dict[str, str]:
        """Loader name to the component that declares it. A loader never merges,
        so exactly one node in the tree owns each."""
        owners: dict[str, str] = {}
        for root in (target, *profile.components):
            for node in _walk(root):
                try:
                    declared = _own_contribution(node, target, profile)["loaders"]
                except Exception:
                    continue
                for loader in declared:
                    owners.setdefault(loader.name, type(node).__name__)
        return owners

    def _script_entry(self, script: Path) -> dict[str, Any]:
        """One linker script of a loader: what it is called, what it installs
        as, and where it is on disk."""
        variant = str(script)
        return {
            "variant": variant,
            "installed": str(dest_name(script)),
            "resolved": self._resolve(variant),
        }

    def _index_runtime(
        self, target: AbstractTarget, profile: Profile
    ) -> dict[str, Any]:
        """Index one (target, profile) and return its browse-view entry."""
        roots: list[SourcesAndFlagsComponent] = [target, *profile.components]

        # Components declare where their sources live. Without registering
        # those, the resolver cannot find board files outside src/.
        for root in roots:
            try:
                self.resolver.add_search_paths(
                    *root.get_sources_search_paths(target, profile)
                )
            except Exception:
                pass

        profile_sources = [
            s for c in profile.components for s in c.get_sources(target, profile)
        ]

        contributions: list[dict[str, Any]] = []
        runtime_flags: list[dict[str, Any]] = []
        counts: dict[str, dict[str, Any]] = {}
        for root in roots:
            # A node under a profile component is in the runtime only because
            # the profile picked that root. The browse view says so, instead of
            # showing it next to what the target itself carries.
            via = None if root is target else type(root).__name__
            for node in _walk(root):
                info = self._record_component(node, target.name)
                is_target = isinstance(node, AbstractTarget)
                try:
                    buffers = _own_contribution(node, target, profile)
                except Exception as exc:
                    self.errors.append(
                        f"{target.name}/{profile.name}/{type(node).__name__}: {exc}"
                    )
                    continue

                loaders = buffers["loaders"]
                script_loaders = _script_loaders(loaders)
                sources = [*buffers["sources"], *_loader_script_sources(loaders)]
                if node is target:
                    # The engine installs the files a target only names, so ask
                    # it instead of repeating the rule here. Its ``ld`` entries
                    # are the loader scripts, already taken above from whichever
                    # node declared the loader.
                    sources += [
                        s
                        for s in target_data_sources(target, profile)
                        if s.dest_subdir != Path("ld")
                    ]
                flags = _flags_of(buffers)
                # What this node registered here, deduplicated: a switch
                # registered twice in one runtime is still one entry present
                # once, and the tally is read against the runtime count.
                registered: set[str] = set()
                # Filled by the source loop below, which is where a file's
                # unit name is read.
                node_units: list[str] = []
                node_others: dict[str, list[str]] = {}
                counts[type(node).__name__] = {
                    "units": node_units,
                    "others": node_others,
                    "switches": [
                        switch
                        for channel in (
                            "runtime_build_switches",
                            "app_switches",
                            "loader_link_switches",
                        )
                        for v in flags[channel].values()
                        for switch in v
                    ],
                }
                if not _flags_empty(flags):
                    runtime_flags.append(
                        {"owner": type(node).__name__, "via": via} | flags
                    )
                    for channel in ("runtime_build_switches", "app_switches"):
                        for group, switches in flags[channel].items():
                            for switch in switches:
                                registered.add(f"{channel}.{group}: {switch}")
                    for name, switches in flags["loader_link_switches"].items():
                        for switch in switches:
                            registered.add(f"loader {name}: {switch}")
                    for external in flags["gpr_externals"]:
                        registered.add(f"gpr_externals: {external}")
                    info.switches |= registered

                for source in sources:
                    slot = _slot_of(source)
                    variant = str(source.unresolved_src_path)
                    info.slots.add(slot)

                    per_slot = self.slots.setdefault(slot, {})
                    vinfo = per_slot.get(variant)
                    if vinfo is None:
                        resolved = self._resolve(variant)
                        vinfo = VariantInfo(
                            variant=variant,
                            resolved=resolved,
                            unit=self.units.of(resolved),
                        )
                        per_slot[variant] = vinfo
                    vinfo.providers.add(type(node).__name__)
                    vinfo.targets.add(target.name)
                    if vinfo.unit:
                        node_units.append(vinfo.unit)
                    else:
                        suffix = Path(variant).suffix or "no suffix"
                        node_others.setdefault(suffix, []).append(slot.split("/")[-1])
                    info.files[variant] = {
                        "variant": variant,
                        "slot": slot,
                        "unit": vinfo.unit,
                        "resolved": vinfo.resolved,
                    }
                    registered.add(variant)

                    contributions.append(
                        {
                            "slot": slot,
                            "variant": variant,
                            "owner": type(node).__name__,
                            "via": via,
                            "kind": "target" if is_target else "component",
                            "resolved": vinfo.resolved,
                            "unit": vinfo.unit,
                            "loaders": script_loaders.get(variant, []),
                        }
                    )

                for key in registered:
                    self._record_entry(info, key)

        return {
            "name": profile.name,
            "base_profile": profile.base_profile,
            "system_ads": str(profile.system_ads),
            "system_ads_path": self._resolve(_system_ads_source(profile.system_ads)),
            "libs": list(libs_tuple(profile_sources)),
            "components": [type(c).__name__ for c in profile.components],
            "tree": [_tree_of(root, counts) for root in roots],
            "sources": sorted(contributions, key=lambda c: c["slot"]),
            "flags": sorted(runtime_flags, key=lambda f: str(f["owner"])),
        }

    # --- serialization -------------------------------------------------------

    def dependents(self) -> dict[str, list[str]]:
        """Which components each one is a dependency of, the dependency graph
        read upwards. A component is rarely picked alone: this says what already
        brings it in. Targets are left out: they are listed per component as
        the targets carrying it, and there are a thousand of them."""
        out: dict[str, list[str]] = {}
        for info in self.components.values():
            if info.is_target:
                continue
            for dep in info.deps:
                out.setdefault(dep, []).append(info.name)
        return {name: sorted(set(users)) for name, users in out.items()}

    def summary(self) -> dict[str, Any]:
        """Everything the page needs up front.

        Per-runtime source lists and the target lists behind a count are left
        out: with ~1100 targets they dwarf the rest, and the page only needs
        them for the one row the user opened (``runtime``, ``slot_detail`` and
        ``component_detail`` serve those).
        """
        dependents = self.dependents()
        return {
            "targets": [
                {k: v for k, v in entry.items() if k != "profiles"}
                | {
                    "profiles": [
                        {
                            "name": p["name"],
                            "base_profile": p["base_profile"],
                            "system_ads": p["system_ads"],
                            "system_ads_path": p["system_ads_path"],
                            "libs": p["libs"],
                            "source_count": len(p["sources"]),
                            "components": p["components"],
                        }
                        for p in entry["profiles"]
                    ]
                }
                for entry in self.targets.values()
            ],
            # Targets are not components a runtime can pick: they are the root
            # of their own tree, and the Targets view is where they are read.
            "components": [
                {
                    "name": c.name,
                    "module": c.module,
                    "doc": c.doc,
                    "is_target": c.is_target,
                    "deps": c.deps,
                    "file": c.file,
                    "line": c.line,
                    "slots": sorted(c.slots),
                    "file_count": len(c.files),
                    "dependents": sorted(dependents.get(c.name, ())),
                    "target_count": len(c.targets),
                }
                for c in sorted(self.components.values(), key=lambda c: c.name)
                if not c.is_target
            ],
            "slots": [
                {
                    "slot": slot,
                    "unit": _slot_unit(variants),
                    "variants": [
                        {
                            "variant": v.variant,
                            "providers": sorted(v.providers),
                            "target_count": len(v.targets),
                            "resolved": v.resolved,
                            "unit": v.unit,
                        }
                        for v in sorted(variants.values(), key=lambda v: v.variant)
                    ],
                }
                for slot, variants in sorted(self.slots.items())
            ],
            "errors": self.errors,
            "triples": sorted(
                {t["triple"] for t in self.targets.values() if t["triple"]}
            ),
            "platforms": sorted(
                {t["platform"] for t in self.targets.values() if t["platform"]}
            ),
            "base_classes": [
                {"cls": cls, "module": module}
                for cls, module in sorted(self.target_classes.items())
            ],
        }

    def slot_detail(self, slot: str) -> dict[str, Any]:
        """One slot with, per variant, the full list of targets using it."""
        return {
            "slot": slot,
            "unit": _slot_unit(self.slots[slot]),
            "variants": [
                {
                    "variant": v.variant,
                    "providers": sorted(v.providers),
                    "targets": sorted(v.targets),
                    "resolved": v.resolved,
                    "unit": v.unit,
                }
                for v in sorted(self.slots[slot].values(), key=lambda v: v.variant)
            ],
        }

    def component_detail(self, name: str) -> dict[str, Any]:
        """One component with the full list of targets that carry it."""
        info = self.components[name]
        return {
            "name": info.name,
            "module": info.module,
            "doc": info.doc,
            "is_target": info.is_target,
            "deps": info.deps,
            "file": info.file,
            "line": info.line,
            "slots": sorted(info.slots),
            "runs": info.runs,
            "files": sorted(
                (f | _presence(info, str(f["variant"])) for f in info.files.values()),
                key=lambda f: str(f["slot"]),
            ),
            "switches": [
                {"switch": switch} | _presence(info, switch)
                for switch in sorted(info.switches)
            ],
            "dependents": self.dependents().get(name, []),
            "targets": sorted(info.targets),
        }

    def class_chain(self, target_name: str) -> list[type]:
        """The target's class and the ones it derives from that are written
        here, base first.

        The infrastructure bases (``Target`` and friends) are left out: they are
        imported, not copied. What is returned is what a self-contained copy has
        to carry.

        :raises KeyError: when no target goes by that name.
        """
        klass = self.classes[target_name]
        return [
            ancestor
            for ancestor in reversed(klass.__mro__)
            if ancestor.__module__.startswith("bb_runtimes_targets_gen.targets")
        ]

    def runtime(self, target_name: str, profile_name: str) -> dict[str, Any]:
        """The browse view of one runtime."""
        entry = self.targets[target_name]
        for profile in entry["profiles"]:
            if profile["name"] == profile_name:
                return cast(dict[str, Any], profile)
        raise KeyError(f"{target_name} has no profile {profile_name}")


def _close_target(info: ComponentInfo) -> None:
    """Fold the tally of the target just indexed into ``varies``.

    Take a target this component was resolved for. An entry missing from every
    one of its runtimes depends on the target. An entry present in only some of
    them depends on the profile.
    """
    if not info.cur_target:
        return
    for key in info.entry_runs:
        hits = info.cur_hits.get(key, 0)
        if hits == 0:
            info.varies.setdefault(key, set()).add("target")
        elif hits < info.cur_runs:
            info.varies.setdefault(key, set()).add("profile")
    info.cur_target = ""


def _presence(info: ComponentInfo, key: str) -> dict[str, Any]:
    """How often an entry was registered, and what it turned on."""
    varies = info.varies.get(key)
    return {
        "runs": info.entry_runs.get(key, 0),
        "conditional": " and ".join(sorted(varies)) if varies else None,
    }


def _slot_unit(variants: dict[str, VariantInfo]) -> str | None:
    """The unit a slot declares: every variant of it declares the same one, so
    the first that was readable answers for the slot."""
    for variant in variants.values():
        if variant.unit:
            return variant.unit
    return None


def _safe(getter: Any, default: Any = None) -> Any:
    """Value of a target property, or ``default`` when it raises.

    Several properties are left unimplemented on the abstract target on
    purpose. They raise until a concrete target sets them, and a browse view has
    to survive that.
    """
    try:
        return getter()
    except Exception:
        return default
