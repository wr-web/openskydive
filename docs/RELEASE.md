# Release guide

OpenSkydive is a development preview. The [release workflow](../.github/workflows/release.yml) publishes the Python CLI, an unsigned Windows x64 portable client and an ad hoc signed macOS app for Apple silicon to GitHub Releases. See [D083](DECISIONS.md#d083--2026-12-22--gate-github-releases-on-tested-python-and-windows-packages). Model and dataset eligibility has a separate [training verifier](../training/verify_v2_release.py). This workflow never publishes to PyPI, npm or a model hub.

## Try a build

Download the archive for your platform and **SHA256SUMS** from the same release. From that directory, use `sha256sum --ignore-missing --check SHA256SUMS`, `shasum -a 256 <file>` on a Mac, or `Get-FileHash -Algorithm SHA256 <file>` in PowerShell and compare the value with the corresponding line. A checksum detects changed bytes. It does not establish the identity of the publisher.

| File | How to use it |
| --- | --- |
| `OpenSkydive-<version>-windows-x64.zip` | Extract the complete archive to a fresh directory. Run `Start Demo.cmd` first. It selects the virtual desktop and mock provider. `OpenSkydive.exe` uses the normal desktop mode, which can operate real applications. |
| `OpenSkydive-<version>-macos-arm64.dmg` | Open the image and drag OpenSkydive to Applications. Requires macOS 13 or later on Apple silicon. Open it once, then choose **Open Anyway** under System Settings → Privacy & Security. The guide offers a scripted demo and requests permissions one at a time. |
| `openskydive-<version>-py3-none-any.whl` | In a clean Python 3.10+ environment, run `python -m pip install <wheel>` and `openskydive doctor --demo`. |
| `openskydive-<version>.tar.gz` | Install with `python -m pip install <source-archive>` to build from the published Python sources. |

The ZIP and the disk image include Electron, the compiled HUD, overlay, settings and first-run windows, an isolated Python runtime and the core wheel dependencies, including the offline voice engine. Its model is not included. The user downloads it once in Settings. The macOS app also includes `cliclick` for pointer input. Its ad hoc signature needs no Apple Developer account, for the maintainer or the user. macOS ties permissions to the signature. After an update, it can ask for Screen Recording and Accessibility again. Local model inference and browser automation require additional dependencies. For an existing configured environment, set `OPENSKYDIVE_PYTHON` to its Python executable with a matching OpenSkydive version. No credentials, training data or model weights belong in these files.

## Test installation without publishing

Run `python scripts/check_install.py` in a clone containing commit
`522bb2af998b8b4f79ad8883d92f8b3f8d4d28e8` (v0.1.0). If history is
shallow, pass `--baseline-repo PATH` for a checkout containing that object.
Use a trusted checkout. The script runs the build backend for each revision.
It uses `HEAD` for the candidate, including only committed package sources.
Wheel building can download dependencies. The three installation steps
use local wheels in the same temporary environment outside the checkout.

The [install check](../scripts/check_install.py) compares actual package
files after baseline installation, replacement and rollback. It exercises
the installed CLI in Guide with a virtual Photos marker task supported
by the reference build. This checks CLI flow only. The reference mock
also marks Photos on a Notes request, so a clean exit cannot establish
target accuracy. The installation check also verifies
masked configuration, takeover and recording preferences, retained profile
bytes and removal of the package, metadata and launcher on uninstall.
The test needs no version change, tag, desktop capture or release workflow.
CI runs it on Python 3.12 on all three systems under
[D122](DECISIONS.md#d122--2026-12-23--verify-package-replacement-using-revisions-at-the-same-version).
This does not test signing, shell integration, OS prompts or a future
database migration. Keep an independent profile backup before any rollback.

The macOS matrix runs the same pytest cases under a
[separate observer](DECISIONS.md#d152--2026-12-23--detect-silent-macos-test-workers-outside-pytest).
The first deadline is 90 seconds in a test. After four minutes with no
pytest output, including collection and interpreter shutdown, the
observer requests a Python stack, stops its own worker group and exits
with status 124. Inspect the last reported case and thread stacks before
rerunning. A lost runner can still prevent log delivery. On a POSIX host
use `python -u scripts/watch_tests.py -m pytest -vv` to exercise this
path, or run the focused `tests/test_ci_watch.py` checks.

The `windows-integration` job runs the three opt-in Windows UI modules
(`tests/test_hud_integration.py`, `tests/test_settings_integration.py`,
and `tests/test_windows_apps.py`) with both `OPENSKYDIVE_TEST_HUD=1` and
`OPENSKYDIVE_TEST_BROWSER=1`, writes `.venv/ui-tests.xml`, and validates
it with [scripts/check_ui_suite.py](../scripts/check_ui_suite.py). The
checker performs a fresh independent unfiltered pytest collection of the
requested modules using the same interpreter and environment (excluding
`PYTEST_ADDOPTS` and INI `addopts`), validates pytest's `<testsuites>` /
`<testsuite>` structure and declared counters, and compares exact
`(classname, name)` case identities including parameterized IDs. Absent
or malformed XML, arbitrary roots, contradictory `tests` counts, missing
or empty inputs, empty modules, filtered subsets, duplicates, unexpected
cases, skips, failures, and errors block the `desktop` packaging job
(`needs: windows-integration`). See the
[decision record](decisions/2026-12-26-gate-windows-packaging-on-complete-ui-suites.md),
which also records the requirement to run a packaged Windows renderer
smoke against an isolated virtual Notes workflow before staging. See
[Packaged Windows renderer](#packaged-windows-renderer).

On Linux, the isolated Python `3.10` leg installs `sway` and `grim`
alongside the X11/AT-SPI dependencies and runs
`/usr/bin/python3 -m benchmarks.linux_wayland_smoke` after
`benchmarks.linux_atspi_smoke`.

### Windows portable rollback

Use `python scripts/check_install.py --portable PATH_TO_TRUSTED_ZIP` on
Windows x64 to exercise a package from this checkout. This **runs code**
from both packages. The [baseline](https://github.com/wr-web/openskydive/releases/tag/v0.1.0)
is pinned by SHA-256. A matching local ZIP in `dist/v0.1.0` avoids a
download. An unexpected local digest fails before extraction.

The [Windows check](DECISIONS.md#d124--2026-12-23--check-windows-portable-rollback-with-the-shipped-baseline)
installs the two bundles in temporary folders side by side, including a
path with spaces and Unicode. It starts each embedded Python CLI and
daemon against one disposable Guide profile. It removes the candidate
before opening the original again, then removes the original and checks
saved preferences and the marker file. The check reads packaged entry
points and the reported module paths. It does not launch the Electron
windows, capture the screen, connect to a model or test physical devices.
For a manual rollback, exit the app and use the old, intact folder.
Never overlay a new archive on top of the old installation.

### Packaged Windows renderer

The [Windows package builder](#reproduce-the-windows-package-job) runs a
separate Electron check on the newly built ZIP before staging (see the
[decision record](decisions/2026-12-26-gate-windows-packaging-on-complete-ui-suites.md)).
In a disposable folder outside the extracted package it starts a copy of
the runtime with a [test main process](../desktop/tests/portable-smoke.cjs).
Only that disposable copy uses the test entry point. The production
archive retains `electron/main.cjs`, and its [shared HTTP server](../desktop/electron/ui-server.cjs),
preload, built pages and Python daemon come directly from the extracted
package. The hidden sandboxed windows use a fresh profile, receive an
ephemeral loopback daemon origin and token matching production IPC, and
deny all permission, device, navigation, and new-window requests.

1. Load the HUD, settings and overlay on loopback. Require a connected
   input field, the active connection mode button and a mounted overlay
   canvas.
2. Submit a generated note through the HUD DOM events to the embedded
   demo gateway. Require a single virtual text task and the expected
   successful actions with recording disabled.
3. [Read back](../scripts/check_packaged_ui.py) the virtual editor from
   the daemon's frame endpoint. Compare the decoded editor pixels with a
   separate rendering of the requested text. A blank, altered or
   duplicated note must fail even if the daemon reported completion.

A timeout, exit error or missing completion marker fails the build and
terminates both the renderer copy and daemon. The test uses the virtual
desktop only. It does not exercise the production main process, tray,
Windows focus, system shortcuts, microphone or model. The
[rollback check](#windows-portable-rollback) remains independent.

## Rehearse before tagging

1. Keep the version in [pyproject.toml](../pyproject.toml) and [the runtime](../openskydive/__init__.py) synchronized with [desktop/package.json](../desktop/package.json) and both root version entries in [desktop/package-lock.json](../desktop/package-lock.json). Use the following spellings.
2. Run **Actions → Release → Run workflow** on the candidate ref, or run `gh workflow run release.yml --ref main` for the default branch. [Manual dispatch](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch) requires the workflow on the default branch. A manual run always stops after download verification, even on a tag. The run retains its artifact for seven days.
3. Confirm that [CI](../.github/workflows/ci.yml) passed for the exact commit. Ordinary CI covers Python 3.10, 3.12, and 3.14 on Linux plus Python 3.12 on Windows and Intel macOS, offline CPU model tests on Linux Python 3.12, the desktop UI tests, TypeScript, Vite, Windows HUD and isolated app integration tests, and the Windows package checks below. Rehearsal and release runs (`stage-release`) run the full Python 3.10–3.14 matrix across Linux, Windows, and Arm64 macOS plus the macOS disk image under [D112](DECISIONS.md#d112--2026-12-22--keep-macos-checks-available-during-arm64-capacity-limits). Review the run summary and try the downloaded files.
4. Record supported platforms and outstanding permission, installation, upgrade and uninstall checks for this commit following [M8](ROADMAP.md) and the [evaluation protocol](EVALUATION.md). Automated virtual checks cannot establish real desktop success.

| Git tag | Desktop version | Python version | GitHub release |
| --- | --- | --- | --- |
| `v1.2.3` | `1.2.3` | `1.2.3` | Stable |
| `v1.2.3-alpha.1` | `1.2.3-alpha.1` | `1.2.3a1` | Prerelease |
| `v1.2.3-beta.2` | `1.2.3-beta.2` | `1.2.3b2` | Prerelease |
| `v1.2.3-rc.1` | `1.2.3-rc.1` | `1.2.3rc1` | Prerelease |

## Publish and recover

Restrict the creation of `v*` tags to trusted maintainers. After review, create a new matching tag at the reviewed commit and push just that tag. A new tag runs the same CI and builds fresh artifacts. Tag deletion, updates, branch pushes and pull requests cannot publish through this workflow.

The Windows job builds the wheel from the source distribution, checks metadata and contents, installs each in a new environment, and runs the CLI outside the checkout. It then extracts the portable ZIP, checks renderer assets and Electron scripts, runs a simulated task, and checks that the local daemon reports the expected version and virtual runtime.

The final job alone has repository write access. It downloads the same run's artifact by ID, verifies the transfer digests and the four files against the Windows and macOS manifests, and confirms that the remote tag still names the tested commit. [GitHub CLI](https://cli.github.com/manual/gh_release_create) creates a release with generated notes. Prereleases cannot become Latest. No separate publishing secret is needed.

- For a transient failure, inspect the logs and check for an existing release or an incomplete draft before rerunning. The workflow never overwrites a published release or moves a tag.
- To stop publication, disable the Release workflow. Withdraw a broken release, retain the previous good build, and use a new version for the fix.
- To roll back locally, exit the client and start the previous extracted directory or reinstall the previous wheel in a fresh environment. Keep the user profile and credentials separate from the program files. Back up the profile before testing a different version.

## Reproduce the macOS image

Use an Apple silicon Mac with the Xcode command line tools, Python 3.10+ and Node.js 22.12+. The output directory must be empty.

```bash
npm --prefix desktop ci
npm --prefix desktop run build:web
python -m pip install build==1.6.1
python scripts/release_macos.py --out dist/release-macos
```

[The builder](../scripts/release_macos.py) checks the [standalone CPython build](https://github.com/astral-sh/python-build-standalone), [cliclick](https://github.com/BlueM/cliclick) and Electron against pinned SHA-256 digests and installs only the wheels in [the macOS lock](../scripts/macos-runtime.txt). It mounts the finished image read-only, then runs the packaged CLI and virtual daemon from it. This does not test Gatekeeper, permission prompts or real input. If Python reports a missing certificate, set `SSL_CERT_FILE=/etc/ssl/cert.pem` for this command. See the [decision record](decisions/2026-12-24-publish-a-self-contained-macos-app.md).

## Reproduce the Windows package job

Use a clean checkout on Windows x64, CPython 3.13 in an isolated build environment and Node.js 22.12+. Run from the repository root. The output directory must be empty. Omitting `--tag` checks all four version locations without requiring a Git tag.

```powershell
npm --prefix desktop ci --ignore-scripts --no-audit --no-fund --registry=https://registry.npmjs.org/ --replace-registry-host=always
node --experimental-strip-types --test desktop/tests/*.test.mjs
npm --prefix desktop run typecheck
npm --prefix desktop run build:web
python -m pip install build==1.6.1 twine==7.0.0
python scripts/release.py --out dist/release
```

[The builder](../scripts/release.py) checks the [CPython embeddable ZIP](https://www.python.org/downloads/release/python-31317/) against the published SHA-256 and [Electron](https://www.electronjs.org/docs/latest/tutorial/application-distribution) against the checksums in the locked npm package. When changing the runtime or dependencies, resolve the wheel with `python -m pip download --only-binary=:all: --dest build/wheels <wheel>` in an empty directory on the target platform. Review every dependency, update [the Windows lock](../scripts/windows-runtime.txt) with `python -m pip hash <dependency-wheel>` for each third-party wheel, and repeat the rehearsal. The portable app resolves dependencies only from these verified wheels and the newly built OpenSkydive wheel.
