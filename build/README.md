# Build and verify

Python 3.12 builds both targets from the checked-in source. Packaging the Mac release requires Apple Silicon macOS 15 or later for the Tesseract fallback wheel and ad hoc signing. On macOS 13 and 14, the application uses the system Vision engine for OCR. The Windows x64 release can be cross-packaged on macOS. Go 1.27 or later is needed only for the optional self-extracting Windows EXE. For its embedded icon, build the optional `rsrc` utility from [github.com/akavel/rsrc](https://github.com/akavel/rsrc).

```sh
python3.12 -m pip install -r requirements.txt
python3.12 build/download_runtimes.py .work/downloads
python3.12 build/download_drivers.py .drivers
python3.12 build/download_ocr_data.py .tessdata
python3.12 -m pip install --only-binary=:all: --target .work/mac-packages -r requirements.txt
grep -v '^pyobjc-' requirements.txt > .work/windows-requirements.txt
python3.12 -m pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 \
  --implementation cp --abi cp312 --dest .work/windows-wheels -r .work/windows-requirements.txt
python3.12 -m pip install --no-index --only-binary=:all: --no-compile --platform win_amd64 \
  --python-version 3.12 --implementation cp --abi cp312 --find-links .work/windows-wheels \
  --target .work/windows-packages -r .work/windows-requirements.txt
python3.12 build/package_app.py --downloads .work/downloads --drivers .drivers \
  --mac-packages .work/mac-packages --windows-packages .work/windows-packages \
  --go "$(command -v go)" --output dist
```

The first build downloads upstream artifacts. Running a packaged desktop build uses the bundled runtimes and files. For local development, generate the sample with `python3.12 build/demo.py desktop/demo.sqlite` and launch the `desktop` directory with Electron 45. Set `OCOOS_DB_PYTHON` to the full Python 3.12 path when needed. Tests run with `python3.12 -m unittest discover -s tests -v`.

The driver download uses Maven publisher checksums. Runtime downloads are checked against the versions and digests in the build script. Distribution hashes are written to `SHA256SUMS.txt`.

To publish an update, create a draft release matching the application version and set its target to the exact Git commit and dispatch **Build release downloads** on the main branch. The workflow verifies both bundled apps and attaches the platform downloads, Codex bundle, and checksums. Publish the draft after checking its assets.
