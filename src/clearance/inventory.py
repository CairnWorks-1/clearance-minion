"""Find what a Python project depends on, using only local files.

The inventory is deterministic: it reads ``pyproject.toml`` and
``requirements*.txt``, then walks installed distribution metadata in the
project's environment to find transitive dependencies. No model is involved.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "build",
    "dist",
    "__pycache__",
    ".tox",
    ".clearance",
    "site-packages",
}

RUNTIME = "runtime"
DEV = "dev"


@dataclass(frozen=True)
class Declared:
    name: str  # canonical name
    requirement: str  # as written
    scope: str  # "runtime", "dev" or "optional:<group>"
    source: str  # file it came from, relative to the project
    extras: tuple[str, ...] = ()


@dataclass
class Package:
    name: str  # canonical name
    display_name: str
    version: str | None
    scope: str
    direct: bool
    via: str | None  # parent package for transitive dependencies
    declared_in: str | None = None
    used_in: list[str] = field(default_factory=list)
    dist: metadata.Distribution | None = field(default=None, repr=False)

    @property
    def installed(self) -> bool:
        return self.dist is not None


def _parse_requirement(text: str) -> Requirement | None:
    text = text.split("#", 1)[0].strip()
    if not text or text.startswith(("-", "git+", "http://", "https://", ".")):
        return None
    try:
        return Requirement(text)
    except InvalidRequirement:
        return None


def _requirements_scope(path: Path) -> str:
    stem = path.stem.lower()
    return DEV if re.search(r"(dev|test|lint|doc)", stem) else RUNTIME


def load_declared(project: Path) -> list[Declared]:
    """Read declared dependencies from pyproject.toml and requirements files."""

    declared: list[Declared] = []
    pyproject = project / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        proj = data.get("project", {})
        for raw in proj.get("dependencies", []) or []:
            req = _parse_requirement(raw)
            if req:
                declared.append(
                    Declared(
                        canonicalize_name(req.name),
                        raw,
                        RUNTIME,
                        "pyproject.toml",
                        tuple(sorted(req.extras)),
                    )
                )
        for group, items in (proj.get("optional-dependencies", {}) or {}).items():
            scope = DEV if re.search(r"(dev|test|lint|doc)", group) else f"optional:{group}"
            for raw in items:
                req = _parse_requirement(raw)
                if req:
                    declared.append(
                        Declared(
                            canonicalize_name(req.name),
                            raw,
                            scope,
                            "pyproject.toml",
                            tuple(sorted(req.extras)),
                        )
                    )
        for group, items in (data.get("dependency-groups", {}) or {}).items():
            for raw in items:
                if not isinstance(raw, str):
                    continue  # {include-group = ...}
                req = _parse_requirement(raw)
                if req:
                    declared.append(
                        Declared(
                            canonicalize_name(req.name),
                            raw,
                            DEV,
                            "pyproject.toml",
                            tuple(sorted(req.extras)),
                        )
                    )
    for path in sorted(project.glob("requirements*.txt")):
        scope = _requirements_scope(path)
        for line in path.read_text(encoding="utf-8").splitlines():
            req = _parse_requirement(line)
            if req:
                declared.append(
                    Declared(
                        canonicalize_name(req.name),
                        line.strip(),
                        scope,
                        path.name,
                        tuple(sorted(req.extras)),
                    )
                )
    return declared


def find_site_packages(project: Path, env: Path | None = None) -> list[Path]:
    """Return site-packages directories for the project's environment.

    Order of preference: an explicit ``env`` (a venv directory), then
    ``<project>/.venv``, then the interpreter running Clearance.
    """

    candidates = [env] if env else [project / ".venv", project / "venv"]
    for venv in candidates:
        if venv and venv.is_dir():
            found = sorted(venv.glob("lib/python3*/site-packages")) or sorted(
                venv.glob("Lib/site-packages")
            )
            if found:
                return found
    return [Path(p) for p in sys.path if p.endswith("site-packages")]


def installed_distributions(site_packages: list[Path]) -> dict[str, metadata.Distribution]:
    dists: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions(path=[str(p) for p in site_packages]):
        name = dist.metadata.get("Name")
        if name:
            dists.setdefault(canonicalize_name(name), dist)
    return dists


def _runtime_requirements(dist: metadata.Distribution, extras: tuple[str, ...]) -> list[Requirement]:
    reqs: list[Requirement] = []
    for raw in dist.requires or []:
        try:
            req = Requirement(raw)
        except InvalidRequirement:
            continue
        if req.marker is not None:
            envs = [{"extra": ""}] + [{"extra": e} for e in extras]
            if not any(_marker_ok(req.marker, env) for env in envs):
                continue
        reqs.append(req)
    return reqs


def _marker_ok(marker: Marker, env: dict[str, str]) -> bool:
    try:
        return bool(marker.evaluate(env))
    except Exception:  # unknown marker variables: be inclusive
        return True


def resolve(
    declared: list[Declared], dists: dict[str, metadata.Distribution]
) -> list[Package]:
    """Walk declared dependencies and their installed requirements."""

    packages: dict[str, Package] = {}
    order = sorted(
        declared,
        key=lambda d: (0 if d.scope == RUNTIME else 1 if d.scope.startswith("optional") else 2),
    )
    for dec in order:
        queue: list[tuple[str, tuple[str, ...], str | None]] = [(dec.name, dec.extras, None)]
        while queue:
            name, extras, parent = queue.pop(0)
            if name in packages:
                continue
            dist = dists.get(name)
            display = dist.metadata.get("Name") if dist else name
            pkg = Package(
                name=name,
                display_name=str(display or name),
                version=dist.version if dist else None,
                scope=dec.scope,
                direct=parent is None,
                via=parent,
                declared_in=dec.source if parent is None else None,
                dist=dist,
            )
            packages[name] = pkg
            if dist is None:
                continue
            for req in _runtime_requirements(dist, extras):
                child = canonicalize_name(req.name)
                if child not in packages:
                    queue.append((child, tuple(sorted(req.extras)), pkg.display_name))
    return sorted(packages.values(), key=lambda p: (not p.direct, p.name))


def _top_level_names(dist: metadata.Distribution) -> set[str]:
    names: set[str] = set()
    top = dist.read_text("top_level.txt")
    if top:
        names.update(line.strip() for line in top.splitlines() if line.strip())
    for f in dist.files or []:
        parts = Path(str(f)).parts
        if not parts or parts[0].endswith((".dist-info", ".egg-info", ".data")) or parts[0] == "..":
            continue
        if parts[0] == "__pycache__":
            continue
        head = parts[0]
        if head.endswith(".py"):
            head = head[:-3]
        elif len(parts) == 1:
            continue  # stray file such as a .pth or .so at the root
        if head.isidentifier():
            names.add(head)
    return names


def project_imports(project: Path) -> dict[str, list[str]]:
    """Map imported top-level module names to the project files importing them."""

    found: dict[str, set[str]] = {}
    # A sub-folder with its own pyproject.toml is a separate project (an
    # example, a vendored tool); its imports are not this project's usage.
    nested = [p.parent for p in project.rglob("pyproject.toml")
              if p.parent != project and not any(part in SKIP_DIRS for part in p.relative_to(project).parts)]
    for path in project.rglob("*.py"):
        rel = path.relative_to(project)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if any(path.is_relative_to(n) for n in nested):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                mods = [node.module]
            for mod in mods:
                found.setdefault(mod.split(".")[0], set()).add(rel.as_posix())
    return {k: sorted(v) for k, v in found.items()}


def attach_usage(packages: list[Package], project: Path) -> None:
    imports = project_imports(project)
    for pkg in packages:
        if pkg.dist is None:
            continue
        files: set[str] = set()
        for mod in _top_level_names(pkg.dist):
            files.update(imports.get(mod, []))
        pkg.used_in = sorted(files)
