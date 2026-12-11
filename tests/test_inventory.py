"""Inventory tests against synthetic, installed-style metadata (no network)."""

from pathlib import Path

from clearance import inventory, pipeline


def make_dist(site: Path, name: str, version: str, *, requires=(), license_field=None,
              classifiers=(), expression=None, license_text=None, top_level=None) -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    if expression:
        lines.append(f"License-Expression: {expression}")
    if license_field:
        lines.append(f"License: {license_field}")
    lines += [f"Classifier: License :: {c}" for c in classifiers]
    lines += [f"Requires-Dist: {r}" for r in requires]
    record = [f"{info.name}/METADATA,,"]
    if license_text is not None:
        (info / "licenses").mkdir()
        (info / "licenses" / "LICENSE").write_text(license_text)
        lines.append("License-File: LICENSE")
        record.append(f"{info.name}/licenses/LICENSE,,")
    pkg_name = top_level or name.replace("-", "_").lower()
    (site / pkg_name).mkdir()
    (site / pkg_name / "__init__.py").write_text("")
    record.append(f"{pkg_name}/__init__.py,,")
    (info / "METADATA").write_text("\n".join(lines) + "\n")
    (info / "RECORD").write_text("\n".join(record) + "\n")


def build_project(tmp_path: Path) -> Path:
    project = tmp_path / "app"
    site = project / ".venv" / "lib" / "python3.11" / "site-packages"
    site.mkdir(parents=True)
    (project / "pyproject.toml").write_text(
        """
[project]
name = "app"
dependencies = ["webby>=1", "slugger", "vaguebsd"]
[project.optional-dependencies]
cli = ["fancycli"]
[dependency-groups]
dev = ["gpltool"]
"""
    )
    (project / "src").mkdir()
    (project / "src" / "main.py").write_text("import webby\nfrom slugger import slug\n")
    make_dist(site, "webby", "2.0", requires=["certs", "colors; extra == 'color'", "winonly; sys_platform == 'nonexistent'"],
              expression="Apache-2.0")
    make_dist(site, "certs", "1.0", license_field="MPL-2.0")
    make_dist(site, "colors", "1.0", license_field="MIT")
    make_dist(site, "slugger", "1.4", license_field="GPL", classifiers=["OSI Approved :: GNU General Public License v2 or later (GPLv2+)"])
    make_dist(site, "vaguebsd", "3.0", classifiers=["OSI Approved :: BSD License"],
              license_text="Redistribution and use in source and binary forms ... Neither the name of the project")
    make_dist(site, "fancycli", "0.1", license_field="MIT")
    make_dist(site, "gpltool", "1.0", license_field="GPL-3.0-or-later")
    return project


def test_declared_scopes(tmp_path):
    project = build_project(tmp_path)
    declared = {d.name: d.scope for d in inventory.load_declared(project)}
    assert declared == {"webby": "runtime", "slugger": "runtime", "vaguebsd": "runtime",
                        "fancycli": "optional:cli", "gpltool": "dev"}


def test_resolve_transitive_and_markers(tmp_path):
    project = build_project(tmp_path)
    dists = inventory.installed_distributions(inventory.find_site_packages(project))
    pkgs = {p.name: p for p in inventory.resolve(inventory.load_declared(project), dists)}
    assert pkgs["certs"].via == "webby" and not pkgs["certs"].direct
    assert "colors" not in pkgs  # only behind an extra nobody asked for
    assert "winonly" not in pkgs  # marker false
    assert pkgs["gpltool"].scope == "dev"


def test_usage_attached(tmp_path):
    project = build_project(tmp_path)
    dists = inventory.installed_distributions(inventory.find_site_packages(project))
    pkgs = inventory.resolve(inventory.load_declared(project), dists)
    inventory.attach_usage(pkgs, project)
    used = {p.name: p.used_in for p in pkgs}
    assert used["webby"] == ["src/main.py"] and used["slugger"] == ["src/main.py"]


def test_scan_without_model(tmp_path):
    project = build_project(tmp_path)
    sc = pipeline.scan(project)
    rows = {r.package: r for r in sc.rows}
    assert rows["slugger"].verdict == "blocked"
    assert rows["certs"].verdict == "conditions"
    assert rows["gpltool"].verdict == "clear"  # strong copyleft, dev only
    assert rows["vaguebsd"].verdict == "review"
    assert sc.ambiguous == ["vaguebsd"]


def test_run_without_agent_writes_after_approval(tmp_path):
    project = build_project(tmp_path)
    asked = []

    def approve(tool, args, approval_id):
        asked.append(tool)
        return True

    out = pipeline.run(project, state_dir=tmp_path / "state", agent_factory=None, approval=approve, say=lambda m: None)
    assert asked == ["write_disclosure"] and out.written
    text = (project / "DEPENDENCIES.md").read_text()
    assert "**Verdict: blocked.**" in text and "slugger" in text


def test_run_denied_writes_nothing(tmp_path):
    project = build_project(tmp_path)
    out = pipeline.run(project, state_dir=tmp_path / "state", agent_factory=None,
                       approval=lambda *a: False, say=lambda m: None)
    assert not out.written and not (project / "DEPENDENCIES.md").exists()


def test_nested_projects_do_not_count_as_usage(tmp_path):
    project = build_project(tmp_path)
    example = project / "examples" / "demo"
    (example / "src").mkdir(parents=True)
    (example / "pyproject.toml").write_text("[project]\nname = 'demo'\n")
    (example / "src" / "use.py").write_text("import gpltool\n")
    imports = inventory.project_imports(project)
    assert "gpltool" not in imports
    assert imports["webby"] == ["src/main.py"]
