"""Build and verify the self-contained macOS app and its disk image. Apple silicon only."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import release  # noqa: E402

RUNTIME = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
           "cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz")
RUNTIME_SHA256 = "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"
# The desktop runtime moves and clicks the pointer through this BSD-3-Clause tool.
CLICLICK = "https://github.com/BlueM/cliclick/archive/refs/tags/5.1.tar.gz"
CLICLICK_SHA256 = "58bb36bca90fdb91b620290ba9cc0f885b80716cb7309b9ff4ad18edc96ce639"
MINIMUM_MACOS = "13.0"  # Electron's own minimum
IDENTIFIER = "io.github.wr-web.openskydive"
MICROPHONE = "OpenSkydive listens only while the microphone is on, so you can speak instructions."
KEYBOARD = "OpenSkydive types text and presses keys through System Events for the tasks you start."
# Unused by the client. The interpreter runs without them.
UNUSED = ("ensurepip", "idlelib", "lib2to3", "pydoc_data", "tkinter", "turtledemo", "site-packages/pip")


def install_python(work: Path, resources: Path, wheel: Path) -> Path:
    archive = release.download(RUNTIME, RUNTIME_SHA256, work)
    release.run("tar", "-xzf", archive, "-C", resources)
    runtime = resources / "python"
    python = runtime / "bin/python3"
    pip = (python, "-m", "pip", "--isolated", "--disable-pip-version-check", "install", "--no-compile")
    release.run(*pip, "--only-binary=:all:", "--require-hashes", "-r", release.ROOT / "scripts/macos-runtime.txt")
    release.run(*pip, "--no-index", "--no-deps", wheel)
    release.run(python, "-m", "pip", "check")
    library = runtime / "lib/python3.13"
    for name in UNUSED:
        shutil.rmtree(library / name, ignore_errors=True)
    shutil.rmtree(runtime / "include", ignore_errors=True)
    # The signature seals these caches. The app never writes new ones into the bundle.
    release.run(python, "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", library,
                stdout=subprocess.DEVNULL)
    return python


def install_cliclick(work: Path, resources: Path, licenses: Path) -> None:
    archive = release.download(CLICLICK, CLICLICK_SHA256, work)
    release.run("tar", "-xzf", archive, "-C", work)
    source = work / "cliclick-5.1"
    release.run("make", cwd=source, env={**os.environ, "MACOSX_DEPLOYMENT_TARGET": MINIMUM_MACOS},
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tools = resources / "bin"
    tools.mkdir()
    shutil.copy2(source / "cliclick", tools)
    shutil.copy2(source / "LICENSE", licenses / "LICENSE-cliclick.txt")


def install_icon(work: Path, destination: Path) -> None:
    iconset = work / "OpenSkydive.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            release.run("sips", "-z", str(size * scale), str(size * scale), release.ROOT / "assets/icon.png",
                        "--out", iconset / name, stdout=subprocess.DEVNULL)
    release.run("iconutil", "-c", "icns", iconset, "-o", destination)


def build_app(work: Path, wheel: Path, version: str) -> Path:
    # zipfile drops the framework symlinks and executable bits.
    release.run("ditto", "-x", "-k", release.electron_archive(work, "darwin-arm64"), work / "electron")
    app = work / "OpenSkydive.app"
    (work / "electron/Electron.app").rename(app)
    contents = app / "Contents"
    resources = contents / "Resources"
    (contents / "MacOS/Electron").rename(contents / "MacOS/OpenSkydive")
    (resources / "default_app.asar").unlink()
    (resources / "electron.icns").unlink()
    install_icon(work, resources / "OpenSkydive.icns")
    info = contents / "Info.plist"
    plist = plistlib.loads(info.read_bytes())
    # Electron's own description strings cover devices this client never opens.
    for key in [key for key in plist if key.endswith("UsageDescription")]:
        del plist[key]
    plist.update(CFBundleName="OpenSkydive", CFBundleDisplayName="OpenSkydive", CFBundleExecutable="OpenSkydive",
                 CFBundleIdentifier=IDENTIFIER, CFBundleIconFile="OpenSkydive.icns",
                 CFBundleShortVersionString=version, CFBundleVersion=version.split("-")[0],
                 NSMicrophoneUsageDescription=MICROPHONE, NSAppleEventsUsageDescription=KEYBOARD)
    info.write_bytes(plistlib.dumps(plist))
    release.install_client(resources / "app")
    licenses = resources / "licenses"
    licenses.mkdir()
    release.install_licenses(licenses)
    for name in ("LICENSE", "LICENSES.chromium.html"):
        shutil.copy2(work / "electron" / name, licenses / f"electron-{name}")
    install_cliclick(work, resources, licenses)
    install_python(work, resources, wheel)
    # Ad hoc: Apple silicon requires a signature. This does not identify the publisher.
    release.run("codesign", "--force", "--deep", "--sign", "-", app)
    return app


def smoke(work: Path, app: Path, python_version: str) -> None:
    """Exercise the read-only app inside the finished disk image."""
    resources = app / "Contents/Resources"
    release.check_pages(resources / "app")
    for script in release.ELECTRON_SCRIPTS:
        release.run(app / "Contents/MacOS/OpenSkydive", "--check", resources / "app/electron" / script,
                    env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"}, cwd=work, timeout=60)
    python = resources / "python/bin/python3"
    release.run(python, "-I", "-c", "import aiohttp, mss, numpy, PIL, sherpa_onnx, openskydive.server", cwd=work)
    release.run(resources / "bin/cliclick", "-V", cwd=work, stdout=subprocess.DEVNULL)
    release.smoke_cli(work, [python, "-m", "openskydive"], python_version)
    release.smoke_daemon(work, python, python_version)
    release.run("codesign", "--verify", "--deep", "--strict", app)


def build(tag: str, output: Path) -> None:
    version, desktop = release.versions(release.ROOT, tag)
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise RuntimeError("Build on an Apple silicon Mac")
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Use an empty output directory: {output}")
    os.environ.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    with tempfile.TemporaryDirectory(prefix="OpenSkydive release ") as tmp:
        work = Path(tmp)
        release.run(sys.executable, "-m", "build", "--wheel", "--outdir", work / "wheel")
        [wheel] = (work / "wheel").glob("*.whl")
        volume = work / "volume"
        volume.mkdir()
        build_app(work, wheel, desktop).rename(volume / "OpenSkydive.app")
        (volume / "Applications").symlink_to("/Applications")
        dist = work / "dist"
        dist.mkdir()
        image = dist / f"OpenSkydive-{desktop}-macos-arm64.dmg"
        release.run("hdiutil", "create", "-quiet", "-volname", "OpenSkydive", "-srcfolder", volume,
                    "-fs", "HFS+", "-format", "UDZO", image)
        mount = work / "mounted"
        release.run("hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", "-mountpoint", mount, image)
        try:
            smoke(work, mount / "OpenSkydive.app", version)
        finally:
            release.run("hdiutil", "detach", "-quiet", "-force", mount)
        release.write_checksums(dist, [image])
        (dist / "SHA256SUMS").rename(dist / "SHA256SUMS-macos")
        shutil.copytree(dist, output, dirs_exist_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="", help="Require the exact v-prefixed version tag")
    parser.add_argument("--out", type=Path, default=release.ROOT / "dist/release-macos")
    args = parser.parse_args()
    build(args.tag, args.out)
