import json
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    version = json.loads((ROOT / "desktop" / "package.json").read_text())["version"]
    files = [ROOT / name for name in ("ocoos_db.toml", "LICENSE", "README.md", "THIRD-PARTY.md", "requirements.txt",
                                     "build/install_codex.py", "build/download_drivers.py", "build/download_ocr_data.py",
                                     "ocoos-db-work.md", "docs/workbench.png")]
    files += sorted(path for path in (ROOT / "ocoos-db").rglob("*")
                    if path.is_file() and "__pycache__" not in path.parts)
    with ZipFile(output / f"Ocoos-DB-{version}-Codex.zip", "w", ZIP_DEFLATED, compresslevel=5) as archive:
        for file in files:
            archive.write(file, file.relative_to(ROOT).as_posix())


if __name__ == "__main__":
    main()
