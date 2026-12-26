"""Build and verify the exact files staged by the Windows release job."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import shutil
import socket
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
PYTHON = "3.13.17"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"({NUMBER}\.{NUMBER}\.{NUMBER})(?:-(alpha|beta|rc)\.({NUMBER}))?")
WEB = ("app.js", "favicon.svg", "index.html", "styles.css")
PAGES = ("hud.html", "overlay.html", "settings.html", "welcome.html")
ELECTRON_SCRIPTS = ("main.cjs", "preload.cjs", "ui-server.cjs")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def versions(root: Path, tag: str) -> tuple[str, str]:
    """Translate the desktop SemVer prerelease to its canonical Python spelling."""
    desktop = read_json(root / "desktop/package.json")["version"]
    match = VERSION.fullmatch(desktop)
    if not match or (tag and tag != f"v{desktop}"):
        raise ValueError(f"Invalid desktop version or tag mismatch: {desktop!r}, {tag!r}")
    python, phase, index = match.groups()
    if phase:
        python += {"alpha": "a", "beta": "b", "rc": "rc"}[phase] + index
    lock = read_json(root / "desktop/package-lock.json")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    runtime = runpy.run_path(str(root / "openskydive/__init__.py"))
    if not (project["project"]["version"] == runtime["__version__"] == python):
        raise ValueError(f"pyproject.toml and openskydive.__version__ must both be {python}")
    if not (lock["version"] == lock["packages"][""]["version"] == desktop):
        raise ValueError(f"Both root versions in desktop/package-lock.json must be {desktop}")
    return python, desktop


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(directory: Path, files: list[Path]) -> None:
    if set(directory.iterdir()) != set(files):
        raise ValueError("Unexpected release files")
    # Explicit binary mode gives GNU and Windows sha256sum the same format.
    manifest = "".join(f"{sha256(file)} *{file.name}\n" for file in files)
    (directory / "SHA256SUMS").write_text(manifest, encoding="ascii", newline="\n")
    print(manifest, end="")


def download(url: str, expected: str, directory: Path) -> Path:
    path = directory / url.rsplit("/", 1)[1]
    with urllib.request.urlopen(url, timeout=120) as response, path.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    if sha256(path) != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}")
    return path


def run(*args: str | Path, cwd: Path = ROOT, **kwargs) -> None:
    subprocess.run(args, cwd=cwd, check=True, **kwargs)


def verify_sources(wheel: Path, source: Path) -> None:
    """Restrict both archives to the runtime, web UI and package metadata."""
    web = {f"openskydive/web/{name}" for name in WEB}
    with zipfile.ZipFile(wheel) as package:
        files = set(package.namelist())
    with tarfile.open(source) as package:
        members = {item.name.split("/", 1)[-1] for item in package if item.isfile()}
    for archive, names in ((wheel, files), (source, members)):
        if not web.issubset(names):
            raise ValueError(f"Missing web resources in {archive.name}")
        for name in names - web:
            if name.startswith("openskydive/") and name.endswith(".py"):
                continue
            if archive == wheel and re.fullmatch(r"openskydive-[^/]+\.dist-info/.+", name):
                continue
            if archive == source and (name.startswith("openskydive.egg-info/") or name in {
                "LICENSE", "README.md", "PKG-INFO", "setup.cfg", "pyproject.toml", "MANIFEST.in",
            }):
                continue
            raise ValueError(f"Unexpected file in {archive.name}: {name}")


def install_python(work: Path, resources: Path, wheel: Path, version: str) -> None:
    embedded = download(
        f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip",
        PYTHON_SHA256, work,
    )
    runtime = resources / "python"
    with zipfile.ZipFile(embedded) as archive:
        archive.extractall(runtime)
    # Keep the embeddable runtime isolated from PATH, user site and PYTHONPATH.
    (runtime / "python313._pth").write_text("python313.zip\n.\nLib/site-packages\n", encoding="ascii")
    wheels = work / "wheels"
    pip = (sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check")
    run(*pip, "download", "--only-binary=:all:", "--require-hashes", "-d", wheels,
        "-r", ROOT / "scripts/windows-runtime.txt")
    shutil.copy2(wheel, wheels)
    # Resolve the wheel's actual requirements from the verified files only.
    run(*pip, "install", "--no-index", "--find-links", wheels, "--no-compile",
        "--target", work / "packages", f"openskydive=={version}")
    shutil.copytree(work / "packages", runtime / "Lib/site-packages",
                    ignore=shutil.ignore_patterns("Scripts", "bin", "__pycache__"))


def install_client(app: Path) -> None:
    """Copy the compiled pages and Electron scripts. Both desktop bundles ship the same files."""
    (app / "electron").mkdir(parents=True)
    package = read_json(DESKTOP / "package.json")
    metadata = {key: package[key] for key in ("name", "version", "main")}
    (app / "package.json").write_text(json.dumps(metadata), encoding="utf-8")
    for name in (*ELECTRON_SCRIPTS, "winfocus.py"):
        shutil.copy2(DESKTOP / "electron" / name, app / "electron")
    shutil.copytree(DESKTOP / "locales", app / "locales")
    (app / "dist/assets").mkdir(parents=True)
    for name in PAGES:
        shutil.copy2(DESKTOP / "dist" / name, app / "dist")
    for asset in (DESKTOP / "dist/assets").iterdir():
        if asset.suffix in {".css", ".js"}:
            shutil.copy2(asset, app / "dist/assets")


def install_licenses(destination: Path) -> None:
    shutil.copy2(ROOT / "LICENSE", destination / "LICENSE-OpenSkydive.txt")
    for dependency in ("react", "react-dom", "scheduler"):
        shutil.copy2(DESKTOP / "node_modules" / dependency / "LICENSE", destination / f"LICENSE-{dependency}.txt")


def check_pages(app: Path) -> None:
    for name in PAGES:
        html = (app / "dist" / name).read_text(encoding="utf-8")
        assets = re.findall(r'(?:src|href)="(\./assets/[^"]+)"', html)
        if not assets or not all((app / "dist" / path).is_file() for path in assets):
            raise ValueError(f"Missing resources for {name}")
    if not list((app / "locales").glob("*.json")):
        raise ValueError("Missing interface languages")


def electron_archive(work: Path, target: str) -> Path:
    """Download the locked Electron build for one platform, such as win32-x64."""
    modules = DESKTOP / "node_modules"
    electron = read_json(modules / "electron/package.json")["version"]
    locked = read_json(DESKTOP / "package-lock.json")["packages"]["node_modules/electron"]
    if electron != locked["version"]:
        raise ValueError("Electron does not match desktop/package-lock.json")
    name = f"electron-v{electron}-{target}.zip"
    return download(
        f"https://github.com/electron/electron/releases/download/v{electron}/{name}",
        read_json(modules / "electron/checksums.json")[name], work,
    )


def install_desktop(work: Path, destination: Path) -> None:
    with zipfile.ZipFile(electron_archive(work, "win32-x64")) as archive:
        archive.extractall(destination)
    (destination / "electron.exe").rename(destination / "OpenSkydive.exe")
    if (destination / "electron_wer.dll").exists():
        (destination / "electron_wer.dll").rename(destination / "OpenSkydive_wer.dll")
    (destination / "resources/default_app.asar").unlink()
    install_client(destination / "resources/app")
    install_licenses(destination)
    (destination / "Start Demo.cmd").write_text(
        '@echo off\nsetlocal\nset "OPENSKYDIVE_MODE=demo"\nstart "" "%~dp0OpenSkydive.exe"\n',
        encoding="ascii", newline="\r\n",
    )


def smoke_environment(work: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("OPENSKYDIVE_", "PYTHONPATH", "PYTHONHOME"))}
    env.update(OPENSKYDIVE_HOME=str(work / "profile"), PYTHONUTF8="1")
    return env


def smoke_cli(work: Path, command: list[str | Path], version: str, *,
              task: str = "Write a note: release smoke test") -> None:
    env = smoke_environment(work)
    output = subprocess.check_output([*command, "--version"], cwd=work, env=env, text=True)
    if output.strip() != f"openskydive {version}":
        raise ValueError(f"Unexpected installed version: {output!r}")
    run(*command, "doctor", "--demo", cwd=work, env=env, timeout=60)
    run(*command, "run", task, "--demo", "--yes", cwd=work, env=env, timeout=60)


def smoke_distribution(work: Path, archive: Path, version: str) -> None:
    run(sys.executable, "-m", "venv", work)
    scripts = work / "Scripts"
    run(scripts / "python.exe", "-m", "pip", "install", "--disable-pip-version-check",
        archive, cwd=work)
    run(scripts / "python.exe", "-m", "pip", "check", cwd=work)
    smoke_cli(work, [scripts / "openskydive.exe"], version)


def smoke_daemon(work: Path, python: Path, version: str, *, renderer: Path | None = None) -> None:
    """Start only the packaged virtual daemon. Use a fresh profile for UI verification."""
    host = "127.0.0.1"
    daemon_env = smoke_environment(work)
    ui_port = 0
    daemon_token = ""
    with socket.socket() as sock:
        sock.bind((host, 0))
        port = sock.getsockname()[1]
        if renderer is not None:
            # Keep the daemon socket open while picking the UI port so they cannot collide.
            with socket.socket() as ui_sock:
                ui_sock.bind((host, 0))
                ui_port = ui_sock.getsockname()[1]
            daemon_token = secrets.token_hex(32)
            daemon_env.update(
                OPENSKYDIVE_ALLOWED_ORIGINS=f"http://{host}:{ui_port}",
                OPENSKYDIVE_DAEMON_TOKEN=daemon_token,
            )
    command = [python, "-m", "openskydive", "daemon", "--host", host, "--port", str(port),
               "--demo", "--embedded-gateway", "--provider", "mock"]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with subprocess.Popen(command, cwd=work, env=daemon_env) as process:
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with opener.open(f"http://{host}:{port}/api/health", timeout=2) as response:
                        health = json.load(response)
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.2)
                    continue
                if not (health["ok"] and health["runtime"] == "virtual" and health["version"] == version):
                    raise ValueError("Unexpected packaged daemon health response")
                print(f"Packaged daemon {version} is ready in virtual mode.")
                if renderer is not None:
                    if __package__:
                        from . import check_packaged_ui
                    else:
                        import check_packaged_ui
                    check_packaged_ui.check(
                        work, renderer, python, f"http://{host}:{port}", smoke_environment(work),
                        ui_port=ui_port, token=daemon_token,
                    )
                return
            raise RuntimeError(f"Packaged daemon failed to become ready (exit={process.poll()})")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def smoke_desktop(work: Path, archive: Path, version: str) -> None:
    with zipfile.ZipFile(archive) as package:
        package.extractall(work)
    app = work / "resources/app"
    if read_json(app / "package.json").get("main") != "electron/main.cjs":
        raise ValueError("Unexpected portable application entry point")
    check_pages(app)
    for script in ELECTRON_SCRIPTS:
        run(work / "OpenSkydive.exe", "--check", app / "electron" / script,
            env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"}, cwd=work, timeout=30)
    python = work / "resources/python/python.exe"
    run(python, "-c", "import aiohttp, comtypes, mss, numpy, PIL, sherpa_onnx, openskydive.server", cwd=work)
    smoke_cli(work, [python, "-m", "openskydive"], version)
    with tempfile.TemporaryDirectory(prefix="Windows 客户端 ", dir=work.parent) as profile:
        smoke_daemon(Path(profile), python, version, renderer=work)


def build(tag: str, output: Path) -> None:
    version, desktop = versions(ROOT, tag)
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 13):
        raise RuntimeError("Build with CPython 3.13 on Windows x64")
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Use an empty output directory: {output}")
    with tempfile.TemporaryDirectory(prefix="OpenSkydive release ") as tmp:
        work = Path(tmp)
        dist = work / "dist"
        wheel = dist / f"openskydive-{version}-py3-none-any.whl"
        source = dist / f"openskydive-{version}.tar.gz"
        portable = dist / f"OpenSkydive-{desktop}-windows-x64.zip"
        run(sys.executable, "-m", "build", "--outdir", dist)
        run(sys.executable, "-m", "twine", "check", "--strict", wheel, source)
        verify_sources(wheel, source)
        for archive in (wheel, source):
            smoke_distribution(work / archive.suffix[1:], archive, version)
        bundle = work / "portable"
        install_desktop(work, bundle)
        install_python(work, bundle / "resources", wheel, version)
        shutil.make_archive(str(portable.with_suffix("")), "zip", bundle)
        smoke_desktop(work / "extracted app", portable, version)

        write_checksums(dist, [wheel, source, portable])
        shutil.copytree(dist, output, dirs_exist_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="", help="Require the exact v-prefixed version tag")
    parser.add_argument("--out", type=Path, default=ROOT / "dist/release")
    args = parser.parse_args()
    build(args.tag, args.out)
