"""Fetch or validate the pinned Tesseract OCR language data for an offline build."""
import hashlib
import sys
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/"
HASHES = {
    "eng.traineddata": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "deu.traineddata": "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d",
    "fra.traineddata": "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca",
    "ita.traineddata": "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827",
    "spa.traineddata": "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464",
    "LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
}


def verify(directory):
    for name, expected in HASHES.items():
        data = directory / name
        if not data.is_file() or hashlib.sha256(data.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Missing or invalid OCR data: {name}.")


def prepare(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, expected in HASHES.items():
        path = directory / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            continue
        request = urllib.request.Request(SOURCE + name, headers={"User-Agent": "Ocoos DB offline release build"})
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Invalid OCR download checksum: {name}.")
        temporary = directory / (name + ".download")
        temporary.write_bytes(data)
        temporary.replace(path)
    verify(directory)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
