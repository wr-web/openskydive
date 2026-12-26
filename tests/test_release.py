"""Offline release contracts, including the real Bash gate with a fake GitHub CLI."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile

import pytest
import yaml

from scripts import check_install, check_packaged_ui, check_ui_suite, release, release_macos


def write_versions(root, python, desktop):
    (root / "openskydive").mkdir()
    (root / "desktop").mkdir()
    (root / "pyproject.toml").write_text(f'[project]\nversion = "{python}"\n')
    (root / "openskydive/__init__.py").write_text(f'__version__ = "{python}"\n')
    package = {"version": desktop}
    (root / "desktop/package.json").write_text(json.dumps(package))
    (root / "desktop/package-lock.json").write_text(json.dumps({**package, "packages": {"": package}}))


def test_repository_release_versions_agree():
    release.versions(release.ROOT, "")


def test_desktop_lock_has_no_local_paths_or_unverified_packages():
    packages = release.read_json(release.DESKTOP / "package-lock.json")["packages"]
    for name, package in packages.items():
        if name:
            assert name.startswith("node_modules/"), name
            assert package.get("resolved", "").startswith("https://"), name
            assert package.get("integrity") and not package.get("link"), name


@pytest.mark.parametrize(("desktop", "python"), [
    ("0.1.0", "0.1.0"), ("1.2.3-alpha.1", "1.2.3a1"),
    ("1.2.3-beta.0", "1.2.3b0"), ("20.0.2-rc.10", "20.0.2rc10"),
])
def test_release_tag_and_python_normalization(tmp_path, desktop, python):
    write_versions(tmp_path, python, desktop)
    assert release.versions(tmp_path, "v" + desktop) == (python, desktop)
    assert release.versions(tmp_path, "") == (python, desktop)


@pytest.mark.parametrize("tag", ["v1.2.4", "1.2.3", "v01.2.3", "v1.2.3-rc.01", "v1.2.3+local", "v1.2.3\n"])
def test_tag_must_match_and_have_a_canonical_spelling(tmp_path, tag):
    write_versions(tmp_path, "1.2.3", "1.2.3" if tag == "v1.2.4" else tag.removeprefix("v"))
    with pytest.raises(ValueError):
        release.versions(tmp_path, tag)


@pytest.mark.parametrize("path", [
    "pyproject.toml", "openskydive/__init__.py", "desktop/package.json", "desktop/package-lock.json",
])
def test_version_drift_fails_before_build(tmp_path, path):
    write_versions(tmp_path, "1.2.3", "1.2.3")
    file = tmp_path / path
    file.write_text(file.read_text().replace("1.2.3", "1.2.4", 1))
    with pytest.raises(ValueError):
        release.versions(tmp_path, "v1.2.3")


@pytest.mark.parametrize("bad", ["missing", "openskydive/web/.env", "training/recording.wav", "model.safetensors"])
def test_packaging_rejects_missing_assets_and_unexpected_files(tmp_path, bad):
    files = [f"openskydive/web/{name}" for name in release.WEB]
    wheel = tmp_path / "runtime.whl"
    source = tmp_path / "runtime.tar.gz"
    with zipfile.ZipFile(wheel, "w") as package:
        for file in files:
            package.writestr(file, b"fixture")
    with tarfile.open(source, "w:gz") as package:
        for file in (files[1:] if bad == "missing" else files + [bad]):
            package.addfile(tarfile.TarInfo(f"runtime/{file}"), io.BytesIO())
    with pytest.raises(ValueError, match="runtime.tar.gz"):
        release.verify_sources(wheel, source)


def workflow(name):
    path = release.ROOT / ".github/workflows" / f"{name}.yml"
    # BaseLoader preserves the GitHub Actions key "on" as a string.
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_runner_selection_preserves_python_coverage_and_arm_release_checks():
    ci = workflow("ci")
    assert ci["on"]["workflow_call"]["inputs"]["stage-release"] == {"type": "boolean", "default": "false"}
    job = ci["jobs"]["test"]
    assert job["runs-on"] == "${{ matrix.os }}"
    assert job["strategy"]["matrix"] == {
        "os": ["ubuntu-latest", "windows-latest",
               "${{ inputs.stage-release && 'macos-latest' || 'macos-26-intel' }}"],
        "python": "${{ fromJSON(inputs.stage-release && '[\"3.10\",\"3.11\",\"3.12\",\"3.13\",\"3.14\"]' || '[\"3.12\"]') }}",
        "include": [
            {"os": "ubuntu-latest", "python": "3.10"},
            {"os": "ubuntu-latest", "python": "3.14"},
        ],
    }
    for name in ("test", "desktop-ui", "windows-integration", "desktop"):
        target = ci["jobs"][name]
        assert "continue-on-error" not in target
        assert all("continue-on-error" not in step for step in target["steps"])


@pytest.mark.parametrize("name", ["test", "windows-integration"])
def test_ci_identifies_the_stalled_case_and_exits_after_a_traceback(name):
    steps = workflow("ci")["jobs"][name]["steps"]
    commands = "\n".join(step.get("run", "") for step in steps)
    [suite] = [line for line in commands.splitlines() if "-m pytest " in line]
    assert "pytest>=9.2" in commands and "-vv" in suite
    assert "faulthandler_timeout=90" in suite and "faulthandler_exit_on_timeout=true" in suite
    if name == "test":
        assert '"$RUNNER_OS" == "macOS"' in commands and "scripts/watch_tests.py" in commands
        assert '"${watcher[@]}" -m pytest' in suite


def test_windows_suites_cover_every_opt_in_module_before_building_packages():
    jobs = workflow("ci")["jobs"]
    checks, packages = jobs["windows-integration"], jobs["desktop"]
    assert checks["runs-on"] == packages["runs-on"] == "windows-latest"
    assert packages["needs"] == "windows-integration" and "if" not in packages
    assert "permissions" not in checks and "continue-on-error" not in checks
    steps = checks["steps"]
    assert all("continue-on-error" not in s and "upload-artifact" not in s.get("uses", "") for s in steps)
    [pytest_step] = [s for s in steps if "-m pytest " in s.get("run", "")]
    assert pytest_step["env"]["OPENSKYDIVE_TEST_HUD"] == "1"
    assert pytest_step["env"]["OPENSKYDIVE_TEST_BROWSER"] == "1"
    selected = pytest_step["env"]["TEST_MODULES"].split()
    modules = set()
    for path in (release.ROOT / "tests").rglob("test_*.py"):
        if path.name == Path(__file__).name:
            continue
        source = path.read_text(encoding="utf-8")
        if "OPENSKYDIVE_TEST_HUD" in source or "OPENSKYDIVE_TEST_BROWSER" in source:
            modules.add(path.relative_to(release.ROOT).as_posix())
    assert modules == set(selected) and len(selected) == len(modules)
    command = pytest_step["run"]
    assert "if" not in pytest_step and 'read -ra modules <<< "$TEST_MODULES"' in command
    assert '--junitxml=.venv/ui-tests.xml "${modules[@]}"' in command
    assert 'scripts/check_ui_suite.py .venv/ui-tests.xml "${modules[@]}"' in command
    assert command.index("-m pytest ") < command.index("scripts/check_ui_suite.py")
    [build] = [s for s in steps if "npm --prefix desktop run build:web" in s.get("run", "")]
    assert steps.index(build) < steps.index(pytest_step)


def test_isolated_linux_leg_runs_private_wayland_smoke():
    steps = workflow("ci")["jobs"]["test"]["steps"]
    [linux_step] = [s for s in steps if "benchmarks.linux_atspi_smoke" in s.get("run", "")]
    assert linux_step["if"] == "matrix.os == 'ubuntu-latest' && matrix.python == '3.10'"
    command = linux_step["run"]
    assert "sway" in command and "grim" in command
    assert command.index("benchmarks.linux_atspi_smoke") < command.index("benchmarks.linux_wayland_smoke")


def _write_ui_fixtures(root: Path) -> list[str]:
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_first.py").write_text(
        "import os\n"
        "import pytest\n"
        "def test_plain():\n"
        "    assert True\n"
        "@pytest.mark.parametrize('x', ['a', 'd::e', 'x[1]', 'with space', '中文'])\n"
        "def test_param(x):\n"
        "    assert x\n"
        "def test_env_gated():\n"
        "    if os.environ.get('OPT_IN') != '1':\n"
        "        pytest.skip('opt-in disabled')\n",
        encoding="utf-8",
    )
    (tests / "test_second.py").write_text(
        "import pytest\n"
        "class TestGroup:\n"
        "    class TestNested:\n"
        "        @pytest.mark.parametrize('n', [1, 2])\n"
        "        def test_item(self, n):\n"
        "            assert n > 0\n",
        encoding="utf-8",
    )
    return ["tests/test_first.py", "tests/test_second.py"]


def _run_fixture_pytest(root: Path, report: Path, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", f"--junitxml={report}", *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.fixture(scope="module")
def ui_baseline(tmp_path_factory):
    import os

    root = tmp_path_factory.mktemp("ui-baseline")
    modules = _write_ui_fixtures(root)
    report = root / "ui.xml"
    env = {**os.environ, "OPT_IN": "1"}
    env.pop("PYTEST_ADDOPTS", None)
    run = _run_fixture_pytest(root, report, modules, env)
    assert run.returncode == 0, run.stdout + run.stderr
    expected = check_ui_suite.collect_cases(modules, cwd=root, env=env)
    return root, modules, report.read_text(encoding="utf-8"), expected


def test_ui_suite_checker_accepts_exact_complete_parameterized_run(ui_baseline, tmp_path, monkeypatch):
    root, modules, xml_text, _ = ui_baseline
    report = tmp_path / "ui.xml"
    report.write_text(xml_text, encoding="utf-8")
    monkeypatch.setenv("OPT_IN", "1")
    # External PYTEST_ADDOPTS must not filter the independent reference collection.
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k test_plain")
    assert check_ui_suite.check(report, modules, cwd=root) == 9


@pytest.mark.parametrize(("fault", "match"), [
    ("absent_file", "Failed to read JUnit XML report"),
    ("malformed_xml", "Failed to read JUnit XML report"),
    ("arbitrary_root", "Expected <testsuites> root"),
    ("no_testsuite", "at least one <testsuite>"),
    ("non_suite_child", "Expected <testsuite> child"),
    ("unexpected_suite_child", "Unexpected child under <testsuite>"),
    ("missing_tests_attr", "Missing testsuite 'tests' count"),
    ("invalid_tests_attr", "Invalid testsuite 'tests' count"),
    ("contradictory_count", "Contradictory testsuite tests="),
    ("suite_skipped", "reported skipped=1"),
    ("missing_param", "Missing required Windows checks"),
    ("duplicate_case", "Duplicate testcase in report"),
    ("unexpected_case", "Unexpected Windows checks"),
    ("skipped_case", "reported skipped:"),
    ("failure", "reported failure:"),
    ("error", "reported error:"),
    ("empty_report", "contains no test cases"),
])
def test_ui_suite_checker_validates_junit_structure_and_outcomes(ui_baseline, tmp_path, fault, match):
    from xml.etree import ElementTree

    _, _, xml_text, expected = ui_baseline
    report = tmp_path / "ui.xml"

    if fault == "absent_file":
        with pytest.raises(ValueError, match=match):
            check_ui_suite.validate_report(report, expected)
        return
    if fault == "malformed_xml":
        report.write_text("<testsuites><testsuite", encoding="utf-8")
    elif fault == "arbitrary_root":
        report.write_text(
            '<report><testcase classname="tests.test_first" name="test_plain" /></report>',
            encoding="utf-8",
        )
    elif fault == "no_testsuite":
        report.write_text("<testsuites></testsuites>", encoding="utf-8")
    elif fault == "non_suite_child":
        report.write_text(
            '<testsuites><other /><testsuite tests="0" errors="0" failures="0" skipped="0" /></testsuites>',
            encoding="utf-8",
        )
    elif fault == "empty_report":
        report.write_text(
            '<testsuites><testsuite tests="0" errors="0" failures="0" skipped="0" /></testsuites>',
            encoding="utf-8",
        )
    else:
        tree = ElementTree.ElementTree(ElementTree.fromstring(xml_text))
        suite = tree.getroot().find("testsuite")
        assert suite is not None
        cases = suite.findall("testcase")
        if fault == "unexpected_suite_child":
            extra = ElementTree.SubElement(suite, "nested")
            ElementTree.SubElement(extra, "testcase", classname="tests.test_extra", name="test_hidden")
        elif fault == "missing_tests_attr":
            del suite.attrib["tests"]
        elif fault == "invalid_tests_attr":
            suite.set("tests", "abc")
        elif fault == "contradictory_count":
            suite.set("tests", str(len(cases) + 1))
        elif fault == "suite_skipped":
            suite.set("skipped", "1")
        elif fault == "missing_param":
            target = next(c for c in cases if "d::e" in c.get("name", ""))
            suite.remove(target)
            suite.set("tests", str(len(cases) - 1))
        elif fault == "duplicate_case":
            suite.append(cases[0])
            suite.set("tests", str(len(cases) + 1))
        elif fault == "unexpected_case":
            ElementTree.SubElement(suite, "testcase", classname="tests.test_extra", name="test_bonus")
            suite.set("tests", str(len(cases) + 1))
        elif fault == "skipped_case":
            ElementTree.SubElement(cases[0], "skipped", message="skip")
        elif fault == "failure":
            ElementTree.SubElement(cases[0], "failure", message="boom")
        elif fault == "error":
            ElementTree.SubElement(cases[0], "error", message="err")
        tree.write(report, encoding="utf-8")

    with pytest.raises(ValueError, match=match):
        check_ui_suite.validate_report(report, expected)


@pytest.mark.parametrize(("fault", "match"), [
    ("pyaddopts_filter", "Missing required Windows checks"),
    ("ini_addopts_filter", "Missing required Windows checks"),
    ("k_subset", "Missing required Windows checks"),
    ("skipped_env", "reported skipped"),
    ("empty_module", "No tests collected"),
    ("module_skip", "No tests collected"),
    ("collection_error", "Independent pytest collection failed"),
    ("empty_modules", "nonempty list"),
    ("duplicate_module", "Duplicate test module"),
    ("selector_arg", "without selectors"),
])
def test_ui_suite_checker_rejects_filtered_or_invalid_collections(tmp_path, fault, match):
    import os

    modules = _write_ui_fixtures(tmp_path)
    report = tmp_path / "ui.xml"
    env = {**os.environ, "OPT_IN": "1"}
    env.pop("PYTEST_ADDOPTS", None)
    args = list(modules)

    if fault == "pyaddopts_filter":
        env["PYTEST_ADDOPTS"] = '-k "test_plain or test_item"'
    elif fault == "ini_addopts_filter":
        (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -k test_plain\n", encoding="utf-8")
    elif fault == "k_subset":
        args = ["-k", "test_plain or test_item[1]", *modules]
    elif fault == "skipped_env":
        env["OPT_IN"] = "0"
    elif fault == "empty_module":
        (tmp_path / "tests" / "test_empty.py").write_text("HELPER = 1\n", encoding="utf-8")
        modules.append("tests/test_empty.py")
        args = list(modules)
    elif fault == "module_skip":
        (tmp_path / "tests" / "test_modskip.py").write_text(
            "import pytest\npytest.skip('skip mod', allow_module_level=True)\n", encoding="utf-8"
        )
        modules.append("tests/test_modskip.py")
        args = list(modules)
    elif fault == "collection_error":
        (tmp_path / "tests" / "test_broken.py").write_text("def test_bad(:\n", encoding="utf-8")
        modules.append("tests/test_broken.py")
        args = modules[:-1]
    elif fault == "empty_modules":
        modules = []
    elif fault == "duplicate_module":
        modules = [modules[0], modules[0]]
    elif fault == "selector_arg":
        modules = [f"{modules[0]}::test_plain"]

    if fault not in {"empty_modules", "duplicate_module", "selector_arg"}:
        run = _run_fixture_pytest(tmp_path, report, args, env)
        if fault in {"pyaddopts_filter", "ini_addopts_filter", "k_subset"}:
            assert run.returncode == 0, run.stdout + run.stderr
    else:
        report.write_text(
            '<testsuites><testsuite tests="0" errors="0" failures="0" skipped="0" /></testsuites>',
            encoding="utf-8",
        )

    with pytest.raises(ValueError, match=match):
        check_ui_suite.check(report, modules, cwd=tmp_path, env=env)


def test_cross_platform_install_check_uses_a_pinned_baseline_without_staging_packages():
    job = workflow("ci")["jobs"]["test"]
    [baseline] = [s for s in job["steps"] if s.get("with", {}).get("path") == ".openskydive/install-baseline"]
    [probe] = [s for s in job["steps"] if "scripts/check_install.py" in s.get("run", "")]
    assert baseline["with"]["ref"] == check_install.BASELINE
    assert baseline["with"]["persist-credentials"] == "false"
    assert baseline["if"] == probe["if"] == "matrix.python == '3.12'"
    assert job["steps"].index(baseline) < job["steps"].index(probe)
    assert "--baseline-repo " + baseline["with"]["path"] in probe["run"]
    assert "permissions" not in job and all("upload-artifact" not in s.get("uses", "") for s in job["steps"])


@pytest.mark.parametrize("defect", ["missing", "changed", "stale"])
def test_wheel_rollback_requires_exact_payload_even_at_the_same_version(tmp_path, defect):
    archive = tmp_path / "fixture.whl"
    package = tmp_path / "openskydive"
    package.mkdir()
    with zipfile.ZipFile(archive, "w") as wheel:
        wheel.writestr("openskydive/__init__.py", b"stable")
        wheel.writestr("openskydive/web/index.html", b"page")
    (package / "__init__.py").write_bytes(b"stable")
    (package / "web").mkdir()
    page = package / "web/index.html"
    page.write_bytes(b"page")
    check_install.check_payload(archive, package)
    if defect == "missing":
        page.unlink()
    elif defect == "changed":
        page.write_bytes(b"different")
    else:
        (package / "later.py").write_bytes(b"newer revision")
    with pytest.raises(ValueError, match="differs"):
        check_install.check_payload(archive, package)


@pytest.mark.parametrize("defect", ["none", "duplicate", "other_source", "failed", "other_value", "unfinished"])
def test_packaged_ui_requires_one_successful_keyboard_delivery(defect):
    task = "Write a note: Sample"
    request = {"type": "task", "data": {"text": task, "source": "text"}}
    events = [request]
    for action in [{"type": "click"}, {"type": "type", "text": "Sample"}, {"type": "done"}]:
        events.append({"type": "action", "data": {"ok": True, "action": action}})
    events.append({"type": "session_end", "data": {"status": "done", "verification": "unknown"}})
    detail = {"session": {"task": task, "mode": "virtual", "status": "done"}, "events": events}
    if defect == "none":
        check_packaged_ui.verify_events(detail, "Sample")
        return
    if defect == "duplicate":
        events.insert(0, request)
    elif defect == "other_source":
        request["data"]["source"] = "voice"
    elif defect == "failed":
        events[2]["data"]["ok"] = False
    elif defect == "other_value":
        events[2]["data"]["action"]["text"] = "Samples"
    else:
        events.pop()
    with pytest.raises(ValueError):
        check_packaged_ui.verify_events(detail, "Sample")


def test_packaged_ui_requires_the_independent_editor_frame():
    from openskydive.backends.base import encode_jpeg
    from openskydive.backends.virtual import VirtualDesktop

    def frame(value):
        return encode_jpeg(VirtualDesktop(active_app="notes", notes_text=value).render())

    check_packaged_ui.verify_editor(frame("Sample"), "Sample")
    for value in ("", "SampleSample", "Samp1e"):
        with pytest.raises(ValueError, match="exactly one copy"):
            check_packaged_ui.verify_editor(frame(value), "Sample")
    with pytest.raises(ValueError, match="exactly one copy"):
        check_packaged_ui.verify_editor(encode_jpeg(VirtualDesktop().render()), "Sample")


@pytest.mark.parametrize("result,stage", [(0, "completed"), (0, "loading hud"), (1, "completed"), ("timeout", "loading settings")])
def test_windows_electron_probe_uses_a_disposable_entry_and_checks_exit_and_status(
    tmp_path, monkeypatch, result, stage,
):
    extracted = tmp_path / "portable"
    app = extracted / "resources/app"
    app.mkdir(parents=True)
    (app / "package.json").write_text("production")
    (extracted / "resources/python").mkdir()
    (extracted / "OpenSkydive.exe").write_bytes(b"runtime")
    work = tmp_path / "Windows 客户端"
    work.mkdir()
    env = {
        "ELECTRON_RUN_AS_NODE": "1",
        "NODE_OPTIONS": "--unwanted",
        "CHROME_LOG_FILE": "ignored",
        "OPENSKYDIVE_DAEMON_TOKEN": "must-not-leak",
    }
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 1, raising=False)

    def fake_run(command, *, cwd, env, timeout, creationflags):
        assert cwd == work / "test-runtime" and creationflags == 1 and timeout <= 60
        assert command[0] == cwd / "OpenSkydive.exe" and command[0].read_bytes() == b"runtime"
        assert f"--user-data-dir={work / 'electron-profile'}" in command
        assert not any(k.startswith(("ELECTRON_", "NODE_", "CHROME_", "OPENSKYDIVE_")) for k in env)
        assert Path(env["PROBE_APP"]) == app
        assert env["PROBE_UI_PORT"] == "43210"
        assert env["PROBE_TOKEN"] == "ephemeral-token"
        assert not (cwd / "resources/python").exists()
        assert release.read_json(cwd / "resources/app/package.json")["main"] == "index.cjs"
        assert (cwd / "resources/app/index.cjs").read_bytes() == (
            release.DESKTOP / "tests/portable-smoke.cjs").read_bytes()
        Path(env["PROBE_STATUS"]).write_text(stage)
        if result == "timeout":
            raise subprocess.TimeoutExpired(command, timeout)
        return subprocess.CompletedProcess(command, result)

    monkeypatch.setattr(subprocess, "run", fake_run)
    if result == 0 and stage == "completed":
        check_packaged_ui.run_renderer(
            work, extracted, "http://127.0.0.1:1234", "Sample", env,
            ui_port=43210, token="ephemeral-token",
        )
    elif result == "timeout":
        with pytest.raises(RuntimeError, match="timed out at loading settings"):
            check_packaged_ui.run_renderer(
                work, extracted, "http://127.0.0.1:1234", "Sample", env,
                ui_port=43210, token="ephemeral-token",
            )
    else:
        with pytest.raises(RuntimeError, match="renderer check failed"):
            check_packaged_ui.run_renderer(
                work, extracted, "http://127.0.0.1:1234", "Sample", env,
                ui_port=43210, token="ephemeral-token",
            )
    assert (app / "package.json").read_text() == "production" and not (app / "index.cjs").exists()


@pytest.mark.parametrize("entry", ["electron/main.cjs", "index.cjs"])
def test_package_builder_propagates_an_incomplete_renderer_check(tmp_path, monkeypatch, entry):
    candidate = tmp_path / "portable.zip"
    with zipfile.ZipFile(candidate, "w") as archive:
        archive.writestr("resources/app/package.json", json.dumps({"main": entry}))
        archive.writestr("resources/app/locales/en.json", "{}")
        for name in release.PAGES:
            archive.writestr(f"resources/app/dist/{name}", '<script src="./assets/ui.js"></script>')
        archive.writestr("resources/app/dist/assets/ui.js", "/* fixture */")
    extracted = tmp_path / "unpacked"
    profiles = []

    def fail_ui(work, python, version, *, renderer):
        assert renderer == extracted and not work.is_relative_to(extracted)
        assert python == extracted / "resources/python/python.exe"
        assert version == "0.1.0" and not any(work.iterdir())
        profiles.append(work)
        raise RuntimeError("renderer failed")

    monkeypatch.setattr(release, "run", lambda *args, **kw: None)
    monkeypatch.setattr(release, "smoke_cli", lambda *args, **kw: None)
    monkeypatch.setattr(release, "smoke_daemon", fail_ui)
    if entry != "electron/main.cjs":
        with pytest.raises(ValueError, match="entry point"):
            release.smoke_desktop(extracted, candidate, "0.1.0")
        assert not profiles
        return
    with pytest.raises(RuntimeError, match="renderer failed"):
        release.smoke_desktop(extracted, candidate, "0.1.0")
    assert len(profiles) == 1 and not profiles[0].exists()


@pytest.mark.parametrize("defect", ["real", "previous", "recordings"])
def test_packaged_hud_never_starts_against_a_live_or_used_profile(tmp_path, monkeypatch, defect):
    class Local:
        def open(self, request, *, timeout):
            assert request.get_header("Authorization") == "Bearer tok"
            url = request.full_url
            if url.endswith("/health"):
                return io.BytesIO(json.dumps({"runtime": "real" if defect == "real" else "virtual"}).encode())
            assert url.endswith("/sessions")
            return io.BytesIO(json.dumps({"sessions": [{}] if defect == "previous" else []}).encode())

    if defect == "recordings":
        (tmp_path / "profile/recordings").mkdir(parents=True)
    monkeypatch.setattr(check_packaged_ui.urllib.request, "build_opener", lambda *_: Local())
    monkeypatch.setattr(check_packaged_ui, "run_renderer", lambda *args, **kw: pytest.fail("unexpected Electron launch"))
    with pytest.raises(ValueError, match="unused virtual profile"):
        check_packaged_ui.check(tmp_path, tmp_path, Path("python"), "http://127.0.0.1:1234", {}, ui_port=43210, token="tok")


def test_smoke_daemon_binds_renderer_origin_and_token_and_cleans_up(tmp_path, monkeypatch):
    seen = {"sockets": [], "open_at_bind": [], "open_at_launch": None}
    ports = iter([41001, 41002])

    class FakeSocket:
        def __init__(self):
            self.closed = False
            self.port = None
            seen["sockets"].append(self)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True
            return False

        def bind(self, addr):
            assert addr == ("127.0.0.1", 0)
            seen["open_at_bind"].append(sum(1 for sock in seen["sockets"] if not sock.closed))
            self.port = next(ports)

        def getsockname(self):
            return ("127.0.0.1", self.port)

    class FakeProcess:
        def __init__(self, command, *, cwd, env):
            seen["open_at_launch"] = sum(1 for sock in seen["sockets"] if not sock.closed)
            seen["command"] = command
            seen["env"] = env
            seen["terminated"] = False
            seen["killed"] = False
            seen["waited"] = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def poll(self):
            return None

        def terminate(self):
            seen["terminated"] = True

        def kill(self):
            seen["killed"] = True

        def wait(self, timeout=None):
            seen["waited"] = True
            if not seen["killed"]:
                raise subprocess.TimeoutExpired(seen["command"], timeout)
            return 0

    class Local:
        def open(self, url, *, timeout):
            assert url.endswith("/api/health")
            return io.BytesIO(json.dumps({"ok": True, "runtime": "virtual", "version": "0.1.0"}).encode())

    def fake_check(work, package, python, origin, env, *, ui_port, token):
        seen["ui_port"] = ui_port
        seen["token"] = token
        assert "OPENSKYDIVE_DAEMON_TOKEN" not in env
        assert "OPENSKYDIVE_ALLOWED_ORIGINS" not in env
        raise RuntimeError("boom")

    monkeypatch.setattr(release.socket, "socket", FakeSocket)
    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(release.urllib.request, "build_opener", lambda *_: Local())
    monkeypatch.setattr(check_packaged_ui, "check", fake_check)
    with pytest.raises(RuntimeError, match="boom"):
        release.smoke_daemon(tmp_path, Path("python"), "0.1.0", renderer=tmp_path / "pkg")
    assert seen["open_at_bind"] == [1, 2]
    assert seen["open_at_launch"] == 0
    assert seen["ui_port"] == 41002 and seen["ui_port"] != 41001
    assert seen["env"]["OPENSKYDIVE_ALLOWED_ORIGINS"] == "http://127.0.0.1:41002"
    assert seen["env"]["OPENSKYDIVE_DAEMON_TOKEN"] == seen["token"] and seen["token"]
    assert seen["terminated"] and seen["killed"] and seen["waited"]


def test_macos_smoke_syntax_checks_all_electron_scripts(tmp_path, monkeypatch):
    checked = []

    def fake_run(*args, **kwargs):
        if len(args) >= 3 and args[1] == "--check":
            checked.append(Path(args[2]).name)

    monkeypatch.setattr(release, "check_pages", lambda app: None)
    monkeypatch.setattr(release, "run", fake_run)
    monkeypatch.setattr(release, "smoke_cli", lambda *args, **kwargs: None)
    monkeypatch.setattr(release, "smoke_daemon", lambda *args, **kwargs: None)
    release_macos.smoke(tmp_path, tmp_path / "OpenSkydive.app", "0.1.0")
    assert checked == list(release.ELECTRON_SCRIPTS) and "ui-server.cjs" in checked


def test_shared_ui_server_enforces_loopback_origin_realpath_and_csp(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    electron_dir = tmp_path / "electron"
    dist_dir = tmp_path / "dist"
    electron_dir.mkdir()
    dist_dir.mkdir()
    shutil.copy2(release.DESKTOP / "electron/ui-server.cjs", electron_dir / "ui-server.cjs")
    (dist_dir / "hud.html").write_text("<!doctype html><title>HUD</title>", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP-SECRET", encoding="utf-8")
    try:
        (dist_dir / "escape.txt").symlink_to(outside)
        has_symlink = True
    except OSError:
        has_symlink = False

    script = """
const http = require("node:http");
const assert = require("node:assert/strict");
const { createUiServer } = require(process.argv[1]);
const hasSymlink = process.argv[2] === "1";

function request(port, path, headers = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port, path, headers }, (res) => {
      let body = "";
      res.on("data", (chunk) => { body += chunk; });
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

(async () => {
  const server = createUiServer("http://127.0.0.1:9998", "ws://127.0.0.1:9998/ws");
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const ok = await request(port, "/");
    assert.equal(ok.status, 200);
    assert.match(ok.headers["content-type"], /^text\\/html/);
    assert.equal(ok.headers["cache-control"], "no-cache");
    assert.equal(ok.headers["x-content-type-options"], "nosniff");
    const csp = ok.headers["content-security-policy"];
    assert.ok(csp.includes("default-src 'self'"));
    assert.ok(csp.includes("script-src 'self'"));
    assert.ok(csp.includes("connect-src 'self' http://127.0.0.1:9998 ws://127.0.0.1:9998"));
    assert.ok(csp.includes("object-src 'none'"));
    assert.ok(csp.includes("frame-ancestors 'none'"));

    assert.equal((await request(port, "/hud.html", { Host: "evil.example" })).status, 403);
    assert.equal((await request(port, "/hud.html", { Host: `127.0.0.1:${port}`, Origin: "http://localhost:1234" })).status, 200);
    assert.equal((await request(port, "/hud.html", { Host: `127.0.0.1:${port}`, Origin: "https://evil.example" })).status, 403);
    assert.equal((await request(port, "/hud.html", { Host: `127.0.0.1:${port}`, Origin: "null" })).status, 403);
    assert.equal((await request(port, "/hud.html", { Host: `127.0.0.1:${port}`, Origin: "file:///etc/passwd" })).status, 403);
    assert.equal((await request(port, "/%00hud.html")).status, 400);
    assert.equal((await request(port, "/missing.html")).status, 404);
    const traversal = await request(port, "/../secret.txt");
    assert.ok(traversal.status === 403 || traversal.status === 404);
    assert.ok(!traversal.body.includes("TOP-SECRET"));
    if (hasSymlink) {
      const escaped = await request(port, "/escape.txt");
      assert.equal(escaped.status, 403);
      assert.ok(!escaped.body.includes("TOP-SECRET"));
    }
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
})().catch((err) => { console.error(err); process.exit(1); });
"""
    result = subprocess.run(
        [node, "-e", script, str(electron_dir / "ui-server.cjs"), "1" if has_symlink else "0"],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_portable_smoke_script_stays_isolated_and_uses_current_selectors():
    source = (release.DESKTOP / "tests/portable-smoke.cjs").read_text(encoding="utf-8")
    for required in (
        "sandbox: true",
        "contextIsolation: true",
        "nodeIntegration: false",
        "show: false",
        'ipcMain.on("skydive:language"',
        'ipcMain.handle("skydive:config"',
        'method === "OPTIONS" && apiAllowed.has(url)',
        '.segments[aria-label=\\"Connection mode\\"] button[aria-pressed=true]',
        "canvas.overlay-canvas",
        ".pill-input",
        ".send-circle-btn",
        ".notice-line.done",
    ):
        assert required in source, required
    for forbidden in ("new Tray", "globalShortcut", "openExternal", ".architectures"):
        assert forbidden not in source, forbidden
    main_source = (release.DESKTOP / "electron/main.cjs").read_text(encoding="utf-8")
    assert 'require("./ui-server.cjs")' in main_source


def test_portable_check_uses_the_tested_zip_before_staging():
    steps = workflow("ci")["jobs"]["desktop"]["steps"]
    [check] = [s for s in steps if "--portable" in s.get("run", "")]
    assert "scripts/check_install.py --portable dist/release/OpenSkydive-*-windows-x64.zip" in check["run"]
    ids = [s.get("id") for s in steps]
    assert ids.index("build") < steps.index(check) < ids.index("upload")
    assert "if" not in check and not check.get("continue-on-error")


def test_macos_image_is_built_only_for_releases_from_pinned_inputs():
    job = workflow("ci")["jobs"]["macos-app"]
    assert job["if"] == "inputs.stage-release" and "permissions" not in job
    ids = [s.get("id") for s in job["steps"]]
    assert ids.index("build") < ids.index("upload")
    for digest in (release_macos.RUNTIME_SHA256, release_macos.CLICLICK_SHA256):
        assert re.fullmatch(r"[0-9a-f]{64}", digest)

    def locked(name):
        lines = (release.ROOT / "scripts" / name).read_text(encoding="utf-8").splitlines()
        rows = [line for line in lines if not line.startswith("#")]
        assert all(re.fullmatch(r"\S+==\S+ --hash=sha256:[0-9a-f]{64}", row) for row in rows)
        return {row.split()[0] for row in rows}

    windows = {name for name in locked("windows-runtime.txt") if not name.startswith("comtypes==")}
    assert locked("macos-runtime.txt") == windows
    # The apps have no pip. Whatever a normal installation brings must already be inside them.
    project = release.tomllib.loads((release.ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    required = {re.match(r"[\w-]+", item)[0].lower() for item in project["dependencies"] if "win32" not in item}
    assert required <= {name.split("==")[0] for name in windows} and "sherpa-onnx" in required


def test_every_built_page_ships_in_both_desktop_bundles():
    config = (release.DESKTOP / "vite.config.ts").read_text(encoding="utf-8")
    assert set(re.findall(r'"(\w+\.html)"', config)) == set(release.PAGES)


def test_both_desktop_bundles_ship_every_interface_language(tmp_path, monkeypatch):
    desktop = tmp_path / "desktop"
    for name in (*release.ELECTRON_SCRIPTS, "winfocus.py"):
        (desktop / "electron").mkdir(parents=True, exist_ok=True)
        (desktop / "electron" / name).touch()
    (desktop / "dist/assets").mkdir(parents=True)
    (desktop / "dist/assets/page.js").touch()
    for name in release.PAGES:
        (desktop / "dist" / name).write_text('<script src="./assets/page.js"></script>', encoding="utf-8")
    (desktop / "package.json").write_text('{"name": "app", "version": "1.0.0", "main": "main.cjs"}', encoding="utf-8")
    shutil.copytree(release.DESKTOP / "locales", desktop / "locales")
    monkeypatch.setattr(release, "DESKTOP", desktop)
    app = tmp_path / "app"
    release.install_client(app)
    release.check_pages(app)
    assert {p.name for p in (app / "locales").iterdir()} == {p.name for p in (desktop / "locales").iterdir()}
    shutil.rmtree(app / "locales")
    with pytest.raises(ValueError, match="interface languages"):
        release.check_pages(app)


def test_a_corrupt_portable_reference_is_never_extracted_or_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "download", lambda *_: pytest.fail("unexpected reference download"))
    local = tmp_path / "dist/v0.1.0" / check_install.REFERENCE
    local.parent.mkdir(parents=True)
    local.write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="digest"):
        check_install.portable(tmp_path, tmp_path / "candidate.zip")
    assert local.read_bytes() == b"unexpected"
    assert not (tmp_path / "profile").exists()


@pytest.mark.parametrize("defect", ["none", "profile", "recording", "old_files", "wrong_runtime"])
def test_portable_rollback_checks_isolation_and_detects_changes(tmp_path, monkeypatch, defect):
    old, new = tmp_path / "original.zip", tmp_path / "replacement.zip"
    monkeypatch.setattr(check_install, "portable_baseline", lambda _: old)
    monkeypatch.setattr(release, "versions", lambda *_: ("0.1.0", "0.1.0"))
    script = "resources/app/electron/main.cjs"
    for archive in (old, new):
        with zipfile.ZipFile(archive, "w") as files:
            files.writestr("resources/app/package.json", json.dumps({"version": "0.1.0"}))
            for name in ("Start Demo.cmd", script, "resources/app/dist/hud.html",
                         "resources/python/Lib/site-packages/openskydive/agent.py"):
                files.writestr(name, archive.name)
    folders = []

    def fake_probe(work, env, python, prefix):
        assert Path(env["OPENSKYDIVE_HOME"]) == tmp_path / "profile" and prefix == python.parent
        folders.append(prefix.parents[1])
        if defect == "wrong_runtime" and len(folders) == 2:
            prefix = folders[0] / "resources/python"
        return prefix / "Lib/site-packages/openskydive", "0.1.0"

    def check_daemon(work, python, version):
        assert (folders[-1] / script).read_text() == (new if len(folders) == 2 else old).name
        if len(folders) == 2:
            if defect == "profile":
                (work / "profile/config.json").write_bytes(b"{}")
            if defect == "recording":
                (work / "profile/recordings").mkdir()
            if defect == "old_files":
                (folders[0] / script).write_bytes(b"changed")
        if len(folders) == 3:
            assert not folders[1].exists() and folders[0] == folders[2]

    monkeypatch.setattr(check_install, "probe", fake_probe)
    monkeypatch.setattr(release, "smoke_cli", lambda *args, **kwargs: None)
    monkeypatch.setattr(release, "smoke_daemon", check_daemon)
    if defect == "none":
        check_install.portable(tmp_path, new)
        assert len(folders) == 3
    else:
        with pytest.raises(ValueError, match="modified|mismatch|Unexpected portable"):
            check_install.portable(tmp_path, new)
    assert folders and all(not folder.exists() for folder in folders)
    assert (tmp_path / "profile/saved-session.txt").read_text() == "preserve"


def test_only_the_tag_job_can_publish():
    ci, release_workflow = workflow("ci"), workflow("release")
    for document in (ci, release_workflow):
        assert document["permissions"] == {"contents": "read"}
    assert "workflow_call" in ci["on"]
    assert "workflow_dispatch" in release_workflow["on"]
    assert release_workflow["on"]["push"] == {"tags": ["v*"]}
    jobs = release_workflow["jobs"]
    assert jobs["verify"]["uses"] == "./.github/workflows/ci.yml"
    assert jobs["verify"]["with"]["stage-release"] == "true"
    publish = jobs["publish"]
    assert jobs["preview"]["if"] == "github.event_name == 'workflow_dispatch'"
    assert jobs["preview"]["steps"] == publish["steps"][:-1]
    assert "permissions" not in jobs["preview"]
    assert publish["needs"] == "verify"
    assert publish["if"] == "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"
    assert publish["permissions"] == {"contents": "write"}
    assert all("checkout" not in step.get("uses", "") for step in publish["steps"])
    download = next(step for step in publish["steps"] if "download-artifact" in step.get("uses", ""))
    assert "needs.verify.outputs.artifact-id" in download["with"]["artifact-ids"]
    assert download["with"]["digest-mismatch"] == "error"


@pytest.mark.parametrize("case", ["stable", "prerelease", "missing", "changed", "extra", "manifest", "moved",
                                  "changed_image", "missing_image"])
def test_publisher_runs_only_for_the_verified_bytes_and_commit(tmp_path, case):
    if sys.platform == "win32":
        bash = Path(shutil.which("git") or "").parent.parent / "bin/bash.exe"
        if not bash.is_file():
            pytest.skip("Git Bash is not installed")
    elif sys.platform == "linux":
        bash = "bash"
    else:
        pytest.skip("The publisher runs on Linux and requires GNU coreutils")

    prerelease = case == "prerelease"
    tag = "v1.2.3-rc.1" if prerelease else "v1.2.3"
    python = "1.2.3rc1" if prerelease else "1.2.3"
    names = [
        f"openskydive-{python}-py3-none-any.whl", f"openskydive-{python}.tar.gz",
        f"OpenSkydive-{tag[1:]}-windows-x64.zip",
    ]
    image = f"OpenSkydive-{tag[1:]}-macos-arm64.dmg"
    manifest = tmp_path / "SHA256SUMS"
    for name in names:
        (tmp_path / name).write_bytes(name.encode())
    release.write_checksums(tmp_path, [tmp_path / name for name in names])
    expected = hashlib.sha256(manifest.read_bytes()).hexdigest()
    (tmp_path / image).write_bytes(image.encode())
    line = f"{hashlib.sha256(image.encode()).hexdigest()} *{image}\n"
    (tmp_path / "SHA256SUMS-macos").write_text(line, encoding="ascii", newline="\n")
    combined = manifest.read_text(encoding="ascii") + line
    if case == "changed":
        (tmp_path / names[0]).write_bytes(b"tampered")
    elif case == "missing":
        (tmp_path / names[2]).unlink()
    elif case == "extra":
        (tmp_path / "openskydive-extra-py3-none-any.whl").touch()
    elif case == "manifest":
        manifest.write_bytes(b"")
    elif case == "changed_image":
        (tmp_path / image).write_bytes(b"tampered")
    elif case == "missing_image":
        (tmp_path / image).unlink()

    # Override gh before running the workflow commands. No GitHub token or network is needed.
    script = """
set -euo pipefail
gh() {
  if [[ "$1" == api ]]; then
    echo commit
  elif [[ "$1" == release && "$2" == create ]]; then
    printf '%s\\n' "$@" > published
  else
    return 1
  fi
}
"""
    steps = workflow("release")["jobs"]["publish"]["steps"]
    script += "\n".join(step["run"] for step in steps if "run" in step)
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-c", script], cwd=tmp_path, capture_output=True,
        env={
            "EXPECTED_SHA256": expected, "ARTIFACT_ID": "123", "GITHUB_REF_NAME": tag,
            "EXPECTED_MACOS_SHA256": hashlib.sha256(line.encode()).hexdigest(), "MACOS_ARTIFACT_ID": "124",
            "GITHUB_STEP_SUMMARY": "summary",
            "GITHUB_REF": f"refs/tags/{tag}", "GITHUB_REPOSITORY": "test/repo",
            "GITHUB_SHA": "old-commit" if case == "moved" else "commit",
        },
        timeout=20,
    )
    published = tmp_path / "published"
    if case not in ("stable", "prerelease"):
        assert result.returncode != 0 and not published.exists()
        return
    assert result.returncode == 0, result.stderr
    args = published.read_text().splitlines()
    assert args[:3] == ["release", "create", tag]
    assert args[-5:] == ["SHA256SUMS", *names, image]
    assert manifest.read_text(encoding="ascii") == combined
    assert "--verify-tag" in args
    assert ("--prerelease" in args) == ("--latest=false" in args) == prerelease
