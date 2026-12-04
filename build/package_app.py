import argparse
import glob
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from demo import create
from download_ocr_data import verify as verify_ocr_data
from download_runtimes import ELECTRON, JDK, JDK_BUILD, PYTHON, PYTHON_BUILD

ROOT = Path(__file__).resolve().parent.parent
VERSION = json.loads((ROOT / "desktop" / "package.json").read_text())["version"]


def execute(*command, **options):
    subprocess.run([str(value) for value in command], check=True, **options)


def unzip(archive, destination, *, apple=False):
    destination.mkdir(parents=True, exist_ok=True)
    if apple:
        execute("ditto", "-x", "-k", archive, destination)
    else:
        with zipfile.ZipFile(archive) as source:
            source.extractall(destination)


def untar(archive, destination):
    with tarfile.open(archive) as source:
        source.extractall(destination, filter="data")


def icons(directory):
    from PIL import Image, ImageDraw

    original = Image.open(ROOT / "desktop" / "assets" / "beaver.png").convert("RGBA")
    original.thumbnail((850, 650), Image.Resampling.LANCZOS)
    icon = Image.new("RGBA", (1024, 1024))
    canvas = ImageDraw.Draw(icon)
    canvas.rounded_rectangle((65, 65, 959, 959), radius=202, fill="#30234a", outline="#614986", width=9)
    icon.alpha_composite(original, ((1024 - original.width) // 2, (1024 - original.height) // 2))
    icon.save(directory / "OcoosDB.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
    if sys.platform == "darwin":
        icon.save(directory / "OcoosDB.icns", format="ICNS")


def copy_resources(resources, downloads, packages, drivers, *, platform):
    runtime = resources / "runtime"
    runtime.mkdir(parents=True)
    shutil.copytree(ROOT / "desktop", resources / "app", ignore=shutil.ignore_patterns("demo.sqlite", ".DS_Store"))
    shutil.copytree(ROOT / "ocoos-db" / "scripts", runtime / "engine", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(packages, runtime / "packages", ignore=shutil.ignore_patterns("__pycache__", "bin", "Scripts"))
    shutil.copytree(drivers, runtime / "drivers")
    for document in ("LICENSE", "THIRD-PARTY.md"):
        shutil.copyfile(ROOT / document, resources / document)
    create(runtime / "demo.sqlite")
    mac = platform == "mac"
    tessdata = ROOT / ".tessdata"
    verify_ocr_data(tessdata)
    shutil.copytree(tessdata, runtime / "engine" / "tessdata")
    python_platform = "aarch64-apple-darwin" if mac else "x86_64-pc-windows-msvc"
    python_archive = downloads / f"cpython-{PYTHON}+{PYTHON_BUILD}-{python_platform}-install_only_stripped.tar.gz"
    untar(python_archive, runtime)
    java_platform = "aarch64_mac" if mac else "x64_windows"
    java_extension = "tar.gz" if mac else "zip"
    java_archive = downloads / f"OpenJDK21U-jre_{java_platform}_hotspot_{JDK}_{JDK_BUILD}.{java_extension}"
    with tempfile.TemporaryDirectory(dir=runtime) as java_directory:
        expanded = Path(java_directory)
        if mac:
            untar(java_archive, expanded)
        else:
            unzip(java_archive, expanded)
        top = next(expanded.glob("jdk-*"))
        java_home = top / "Contents" / "Home" if mac else top
        shutil.move(java_home, runtime / "jre")
    if mac:
        launcher = resources / "ocoos-db"
        launcher.write_text(
            '#!/bin/sh\nset -eu\nhere=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
            'export OCOOS_DB_PACKAGES="$here/runtime/packages" OCOOS_DB_DRIVERS="$here/runtime/drivers" JAVA_HOME="$here/runtime/jre"\n'
            'exec "$here/runtime/python/bin/python3.12" -s -B "$here/runtime/engine/ocoos_db.py" "$@"\n'
        )
        launcher.chmod(0o755)
    else:
        launcher = resources.parent / "Ocoos DB CLI.cmd"
        launcher.write_text(
            '@echo off\nsetlocal\nset "OCOOS_DB_PACKAGES=%~dp0resources\\runtime\\packages"\n'
            'set "OCOOS_DB_DRIVERS=%~dp0resources\\runtime\\drivers"\nset "JAVA_HOME=%~dp0resources\\runtime\\jre"\n'
            'set "PYTHONUTF8=1"\n"%~dp0resources\\runtime\\python\\python.exe" -s -B '
            '"%~dp0resources\\runtime\\engine\\ocoos_db.py" %*\n'
        )


def mac_release(output, downloads, packages, drivers, design):
    extraction = output / "mac"
    unzip(downloads / f"electron-v{ELECTRON}-darwin-arm64.zip", extraction, apple=True)
    app = extraction / "Ocoos DB.app"
    (extraction / "Electron.app").rename(app)
    props = app / "Contents" / "Info.plist"
    with props.open("rb") as source:
        info = plistlib.load(source)
    binary = app / "Contents" / "MacOS"
    (binary / info["CFBundleExecutable"]).rename(binary / "Ocoos DB")
    info.update({
        "CFBundleDisplayName": "Ocoos DB", "CFBundleName": "Ocoos DB",
        "CFBundleIdentifier": "org.ocoos.db", "CFBundleExecutable": "Ocoos DB",
        "CFBundleIconFile": "OcoosDB.icns", "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION, "LSApplicationCategoryType": "public.app-category.developer-tools"
    })
    with props.open("wb") as destination:
        plistlib.dump(info, destination)
    resources = app / "Contents" / "Resources"
    original = resources / "default_app.asar"
    original.unlink(missing_ok=True)
    shutil.copyfile(design / "OcoosDB.icns", resources / "OcoosDB.icns")
    copy_resources(resources, downloads, packages, drivers, platform="mac")
    for name in ("LICENSE", "LICENSES.chromium.html"):
        original = extraction / name
        if original.is_file():
            shutil.copyfile(original, resources / ("Electron-" + name))
    execute("codesign", "--force", "--deep", "--sign", "-", app)
    execute("codesign", "--verify", "--deep", "--strict", app)
    archive = output / f"Ocoos-DB-{VERSION}-macOS-arm64.zip"
    execute("ditto", "-c", "-k", "--keepParent", app, archive)
    return archive


def write_zip(folder, zip_file):
    with zipfile.ZipFile(zip_file, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                archive.write(file, file.relative_to(folder).as_posix())


def windows_release(output, downloads, packages, drivers, design, go, rsrc):
    folder = output / "windows"
    unzip(downloads / f"electron-v{ELECTRON}-win32-x64.zip", folder)
    (folder / "electron.exe").rename(folder / "Ocoos DB.exe")
    resources = folder / "resources"
    (resources / "default_app.asar").unlink(missing_ok=True)
    copy_resources(resources, downloads, packages, drivers, platform="windows")
    shutil.copyfile(design / "OcoosDB.ico", folder / "Ocoos DB.ico")
    if go and (go.parent.parent / "LICENSE").is_file():
        shutil.copyfile(go.parent.parent / "LICENSE", folder / "Go-LICENSE.txt")
    archive = output / f"Ocoos-DB-{VERSION}-Windows-x64.zip"
    write_zip(folder, archive)
    if go:
        work = output / "bootstrap"
        work.mkdir()
        shutil.copyfile(ROOT / "build" / "launcher_windows.go", work / "main.go")
        if rsrc:
            execute(rsrc, "-arch", "amd64", "-ico", design / "OcoosDB.ico", "-o", work / "beaver.syso")
        env = dict(os.environ, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0",
                   GOCACHE=str(output / "go-cache"), GO111MODULE="off", GOTOOLCHAIN="local", GOTELEMETRY="off")
        bootstrap = work / "launcher.exe"
        execute(go, "build", "-trimpath", "-ldflags=-s -w -H=windowsgui", "-o", bootstrap, ".", env=env, cwd=work)
        self_extracting = output / f"Ocoos-DB-{VERSION}-Windows-x64.exe"
        shutil.copyfile(bootstrap, self_extracting)
        with self_extracting.open("ab") as destination, archive.open("rb") as source:
            shutil.copyfileobj(source, destination)
        with zipfile.ZipFile(self_extracting) as verification:
            if verification.testzip() is not None or "Ocoos DB.exe" not in verification.namelist():
                raise RuntimeError("Windows installer payload did not validate")
        return archive, self_extracting
    return (archive,)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--downloads", type=Path, required=True)
    parser.add_argument("--drivers", type=Path, required=True)
    parser.add_argument("--mac-packages", type=Path)
    parser.add_argument("--windows-packages", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--go", type=Path)
    parser.add_argument("--rsrc", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    design = output / "icons"
    design.mkdir()
    icons(design)
    checkpoints = []
    if args.mac_packages:
        checkpoints.append(mac_release(output, args.downloads, args.mac_packages, args.drivers, design))
    if args.windows_packages:
        checkpoints.extend(windows_release(output, args.downloads, args.windows_packages, args.drivers, design, args.go, args.rsrc))
    with (output / "SHA256SUMS.txt").open("w") as manifest:
        for file in checkpoints:
            with file.open("rb") as data:
                digest = hashlib.file_digest(data, "sha256").hexdigest()
            print(digest + "  " + file.name, file=manifest)
            print(file)


if __name__ == "__main__":
    main()
