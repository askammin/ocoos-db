import concurrent.futures
import hashlib
import pathlib
import sys
import urllib.parse
import urllib.request

directory = pathlib.Path(sys.argv[1])
directory.mkdir(parents=True, exist_ok=True)
ELECTRON = "45.6.1"
PYTHON = "3.12.16"
PYTHON_BUILD = "20261201"
JDK = "21.0.13.1"
JDK_BUILD = "2"


def download(name, url, expected=None):
    destination = directory / name
    if destination.is_file() and expected:
        with destination.open("rb") as existing:
            if hashlib.file_digest(existing, "sha256").hexdigest() == expected:
                return destination
    temporary = directory / (name + ".download")
    request = urllib.request.Request(url, headers={"User-Agent": "Ocoos DB release build"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, temporary.open("wb") as output:
            digest = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
        if expected and digest.hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {name}")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    print(name, destination.stat().st_size, digest.hexdigest(), flush=True)
    return destination


def fetch():
    choice = sys.argv[2] if len(sys.argv) > 2 else "both"
    electron = f"https://github.com/electron/electron/releases/download/v{ELECTRON}/"
    signed_list = download("electron-SHASUMS256.txt", electron + "SHASUMS256.txt",
                           "30c5bfd5423450e0329cb63c71a203554dbeaa5a2d9bf6fdbe1d95fb5bec4403")
    checksums = {name.lstrip("*"): digest for digest, name in
                 (line.split() for line in signed_list.read_text().splitlines() if line.strip())}
    python = f"https://github.com/astral-sh/python-build-standalone/releases/download/{PYTHON_BUILD}/"
    java = f"https://github.com/adoptium/temurin21-binaries/releases/download/jdk-{JDK}%2B{JDK_BUILD}/"
    assets = []
    for platform in ("darwin-arm64", "win32-x64"):
        if (choice == "windows" and platform != "win32-x64") or (choice == "mac" and platform != "darwin-arm64"):
            continue
        name = f"electron-v{ELECTRON}-{platform}.zip"
        assets.append((name, electron + name, checksums[name]))
    for platform, expected in (
        ("aarch64-apple-darwin", "36a3944fac60849b70a557f7b3ae6bbe71ffd8776a903b836e9517067de83f65"),
        ("x86_64-pc-windows-msvc", "952f83b16f7e8023bac5e1c48dba9e4c1b9a14d63341eb5433c05869093acb97"),
    ):
        if (choice == "windows" and "windows" not in platform) or (choice == "mac" and "darwin" not in platform):
            continue
        name = f"cpython-{PYTHON}+{PYTHON_BUILD}-{platform}-install_only_stripped.tar.gz"
        assets.append((name, python + urllib.parse.quote(name), expected))
    for target in ("x64_windows", "aarch64_mac"):
        if (choice == "windows" and not target.endswith("windows")) or (choice == "mac" and not target.endswith("mac")):
            continue
        extension = ".zip" if target.endswith("windows") else ".tar.gz"
        name = f"OpenJDK21U-jre_{target}_hotspot_{JDK}_{JDK_BUILD}" + extension
        with urllib.request.urlopen(java + name + ".sha256.txt", timeout=25) as response:
            digest = response.read().decode().split()[0]
        assets.append((name, java + name, digest))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as work:
        for future in concurrent.futures.as_completed([work.submit(download, *args) for args in assets]):
            future.result()


if __name__ == "__main__":
    fetch()
