# Gate Windows packaging on complete opt-in UI suites and packaged renderer smoke

- **Date:** 2026-12-26
- **Status:** Accepted

## Context and evidence

In the 0.1.2 CI workflow, `desktop` (Windows portable packaging) ran independently of `windows-integration`, so a skipped, missing, filtered, or failed opt-in Windows UI run could not block package creation. In addition, checking only that at least one passing `<testcase>` appears per requested module cannot detect a filtered subset (for example via `PYTEST_ADDOPTS`, `-k`, `-m`, `--deselect`, or `addopts`), missing parameterized cases, duplicate entries, unexpected extra cases, arbitrary XML roots, or contradictory suite totals.

On Linux, `benchmarks/linux_wayland_smoke.py` is now present in this tree, but the existing isolated Linux CI leg (`ubuntu-latest`, Python `3.10`) only installed and ran the X11/AT-SPI smoke test without exercising read-only Wayland capture.

Separately, the existing `windows-integration` job tests the compiled web renderer (`desktop/dist/`) in headless Edge and private Win32 controls, while `scripts/check_install.py --portable` starts only the bundled Python CLI and daemon. Neither exercises the shipped packaged Windows Electron renderer against an isolated virtual Notes workflow before staging.

## Decision and trade-offs

1. **Gate Windows packaging on verified completeness of the three existing opt-in UI modules.** `desktop` declares `needs: windows-integration`. The `windows-integration` job runs `tests/test_hud_integration.py`, `tests/test_settings_integration.py`, and `tests/test_windows_apps.py` with both `OPENSKYDIVE_TEST_HUD=1` and `OPENSKYDIVE_TEST_BROWSER=1`, writes a JUnit XML report (`.venv/ui-tests.xml`), and runs `scripts/check_ui_suite.py` against that report and the explicit module list.
2. **Verify report structure, counters, and exact case identities against an independent unfiltered collection.** `scripts/check_ui_suite.py` collects the requested modules in a fresh subprocess using the same Python interpreter and environment except external filter variables (`PYTEST_ADDOPTS`) and configured `addopts` (`-o addopts=`). It validates pytest's `<testsuites>` / `<testsuite>` structure and declared `tests`, `errors`, `failures`, and `skipped` counters, compares exact `(classname, name)` identities (including parameterized IDs) against the report, and rejects absent or malformed XML, arbitrary roots, missing `<testsuite>` elements, contradictory test counts, missing or empty inputs, empty modules, filtered subsets, duplicates, unexpected cases, skips (including module-level skips), failures, errors, and non-zero collection exit codes. No hardcoded test counts or new dependencies are introduced.
3. **Require a packaged Windows renderer smoke before staging.** Release verification must also launch the packaged Windows renderer and exercise the shipped UI against an isolated virtual Notes workflow before staging a Windows release archive. That packaged smoke check is required by this decision and tracked separately from this change.
4. **Run the private read-only Wayland smoke in the existing isolated Linux CI leg.** Install `sway` and `grim` alongside the existing X11/AT-SPI packages on `ubuntu-latest` Python `3.10` and run `/usr/bin/python3 -m benchmarks.linux_wayland_smoke` after `benchmarks.linux_atspi_smoke`.

**Alternatives rejected:**

- *Hardcoded expected test counts per module:* brittle whenever tests or parameters are added or removed.
- *One-case-per-module XML check:* passes even when `-k` or `PYTEST_ADDOPTS` drops most of a module.
- *Splitting `windows-integration` into a second matrix job immediately:* unnecessary on 0.1.2 because `windows-integration` is already separate from `desktop` and only runs three modules (no `test_browser_forms.py`).

**Accepted costs:** Ordinary CI runs `desktop` after `windows-integration` finishes rather than in parallel, and `check_ui_suite.py` adds one pytest collection pass per Windows UI run. The isolated Linux Python `3.10` leg installs `sway` and `grim`.

## Migration and rollback

- Existing configs, runtime defaults, protocols, permissions, and version files are unchanged.
- Keep `faulthandler_timeout=90`, `faulthandler_exit_on_timeout=true`, `pytest>=9.2`, the macOS `scripts/watch_tests.py` observer, the current CI matrix, and all staging/publish gates unchanged.
- To roll back, revert `.github/workflows/ci.yml`, `scripts/check_ui_suite.py`, `tests/test_release.py`, and the corresponding doc updates. If the Wayland package or compositor fails on a specific runner image, keep `sway`/`grim` isolated to the `ubuntu-latest` Python `3.10` leg and investigate without loosening the Windows packaging gate.
