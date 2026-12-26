"""Verify a pytest JUnit XML report matches a fresh unfiltered collection of the requested modules."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

_FILTER_ENV_VARS = frozenset({"PYTEST_ADDOPTS"})
_BAD_OUTCOMES = ("skipped", "failure", "error")
_SUITE_CHILDREN = frozenset({"testcase", "properties", "system-out", "system-err"})
_COLLECT_SCRIPT = """
import json
import sys
import pytest

out_path, *targets = sys.argv[1:]
collected = []


class _Collector:
    def pytest_collection_finish(self, session):
        for item in session.items:
            collected.append((item.nodeid, str(item.path.resolve())))


code = pytest.main(
    ["--collect-only", "-q", "-o", "addopts=", "--color=no", *targets],
    plugins=[_Collector()],
)
if code != 0:
    sys.exit(code)
with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(collected, handle)
"""


def _nodeid_to_case(nodeid: str) -> tuple[str, str]:
    path, sep, rest = nodeid.partition("::")
    if not sep or not path or not rest:
        raise ValueError(f"Unexpected pytest nodeid {nodeid!r}")
    name_part, bracket, params = rest.partition("[")
    parts = name_part.split("::")
    if not all(parts):
        raise ValueError(f"Invalid pytest nodeid {nodeid!r}")
    module = path.removesuffix(".py").replace("/", ".")
    classname = ".".join([module, *parts[:-1]])
    name = parts[-1] + bracket + params
    return classname, name


def _validate_modules(modules: list[str], base: Path) -> set[Path]:
    if not modules:
        raise ValueError("Expected a nonempty list of test modules")
    resolved: set[Path] = set()
    for raw in modules:
        if not raw or raw.startswith("-") or "::" in raw:
            raise ValueError(f"Expected a test module path without selectors, got {raw!r}")
        path = Path(raw)
        if path.suffix != ".py":
            raise ValueError(f"Expected a .py test module path, got {raw!r}")
        full = (base / path).resolve() if not path.is_absolute() else path.resolve()
        if not full.is_file():
            raise ValueError(f"Test module does not exist: {raw!r}")
        if full in resolved:
            raise ValueError(f"Duplicate test module: {raw!r}")
        resolved.add(full)
    return resolved


def collect_cases(
    modules: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> set[tuple[str, str]]:
    base = Path.cwd() if cwd is None else Path(cwd)
    expected_paths = _validate_modules(modules, base)
    clean_env = {
        key: value
        for key, value in (os.environ if env is None else env).items()
        if key not in _FILTER_ENV_VARS
    }
    with tempfile.TemporaryDirectory(prefix="osd-ui-collect-") as tmp:
        out_file = Path(tmp) / "collected.json"
        result = subprocess.run(
            [sys.executable, "-c", _COLLECT_SCRIPT, str(out_file), *modules],
            cwd=base,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise ValueError(
                f"Independent pytest collection failed (exit {result.returncode}): {detail}"
            )
        raw_items = json.loads(out_file.read_text(encoding="utf-8"))

    if not raw_items:
        raise ValueError("Independent pytest collection returned no test cases")

    cases: set[tuple[str, str]] = set()
    seen_paths: set[Path] = set()
    for nodeid, item_path in raw_items:
        case = _nodeid_to_case(nodeid)
        if case in cases:
            raise ValueError(f"Duplicate collected test case {case!r}")
        cases.add(case)
        seen_paths.add(Path(item_path).resolve())

    if missing_modules := expected_paths - seen_paths:
        names = sorted(p.name for p in missing_modules)
        raise ValueError(f"No tests collected for requested modules: {names}")
    return cases


def _format_cases(cases: set[tuple[str, str]], limit: int = 5) -> str:
    items = [f"{cls}::{name}" for cls, name in sorted(cases)]
    shown = ", ".join(items[:limit])
    return shown if len(items) <= limit else f"{shown}, ... ({len(items)} total)"


def _suite_counter(suite: ElementTree.Element, attr: str) -> int:
    raw = suite.get(attr)
    if raw is None:
        raise ValueError(f"Missing testsuite {attr!r} count")
    if not raw.isascii() or not raw.isdigit():
        raise ValueError(f"Invalid testsuite {attr!r} count: {raw!r}")
    return int(raw)


def validate_report(report: Path, expected: set[tuple[str, str]]) -> int:
    if not expected:
        raise ValueError("Expected a nonempty set of test cases")
    try:
        root = ElementTree.parse(report).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise ValueError(f"Failed to read JUnit XML report {report}: {exc}") from exc

    if root.tag != "testsuites":
        raise ValueError(f"Expected <testsuites> root element, got <{root.tag}>")
    suites = list(root)
    if not suites:
        raise ValueError("JUnit XML report must contain at least one <testsuite>")

    seen: set[tuple[str, str]] = set()
    for suite in suites:
        if suite.tag != "testsuite":
            raise ValueError(f"Expected <testsuite> child under <testsuites>, got <{suite.tag}>")
        declared_tests = _suite_counter(suite, "tests")
        for attr in ("errors", "failures", "skipped"):
            count = _suite_counter(suite, attr)
            if count != 0:
                raise ValueError(f"Required Windows checks reported {attr}={count}")
        unexpected = [child.tag for child in suite if child.tag not in _SUITE_CHILDREN]
        if unexpected:
            raise ValueError(f"Unexpected child under <testsuite>: <{unexpected[0]}>")
        suite_cases = suite.findall("testcase")
        if len(suite_cases) != declared_tests:
            raise ValueError(
                f"Contradictory testsuite tests={declared_tests} for {len(suite_cases)} testcase entries"
            )
        for case in suite_cases:
            classname = case.get("classname", "")
            name = case.get("name", "")
            if not classname or not name:
                raise ValueError(f"Invalid testcase identity ({classname!r}, {name!r})")
            for tag in _BAD_OUTCOMES:
                if case.find(tag) is not None:
                    raise ValueError(
                        f"Required Windows check reported {tag}: {classname}::{name}"
                    )
            identity = (classname, name)
            if identity in seen:
                raise ValueError(f"Duplicate testcase in report: {classname}::{name}")
            seen.add(identity)

    if not seen:
        raise ValueError("JUnit XML report contains no test cases")
    if missing := expected - seen:
        raise ValueError(f"Missing required Windows checks: {_format_cases(missing)}")
    if extra := seen - expected:
        raise ValueError(f"Unexpected Windows checks: {_format_cases(extra)}")
    return len(seen)


def check(
    report: Path,
    modules: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> int:
    expected = collect_cases(modules, cwd=cwd, env=env)
    return validate_report(report, expected)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print("Usage: check_ui_suite.py <junit-xml> <module.py> [...]", file=sys.stderr)
        return 2
    count = check(Path(args[0]), args[1:])
    print(f"Verified {count} required Windows tests across {len(args) - 1} modules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
