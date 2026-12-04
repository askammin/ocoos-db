import json
import os
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parent.parent
version = json.loads((root / "desktop" / "package.json").read_text())["version"]
expected = "v" + version
tag = os.environ["OCOOS_RELEASE_TAG"]
if tag != expected:
    raise SystemExit(f"Use the draft release tag {expected} for this source version.")
result = subprocess.check_output(["gh", "release", "view", tag, "--json", "isDraft,targetCommitish"])
draft = json.loads(result)
if not draft["isDraft"]:
    raise SystemExit("Build downloads into a draft release.")
if draft["targetCommitish"] != os.environ["GITHUB_SHA"]:
    raise SystemExit("Set the draft target to the exact source commit before uploading builds.")
