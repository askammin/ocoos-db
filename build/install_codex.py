import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def main():
    cli = argparse.ArgumentParser(description="Install the Ocoos DB skill and agent for the current user")
    cli.add_argument("--copy", action="store_true", help="Copy the skill instead of linking to the source checkout")
    args = cli.parse_args()
    home = Path.home()
    skill = home / ".agents" / "skills" / "ocoos-db"
    agent = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "agents" / "ocoos_db.toml"
    if any(path.exists() or path.is_symlink() for path in (skill, agent)):
        raise SystemExit("An Ocoos DB skill or agent is already present. Compare versions before changing it.")
    skill.parent.mkdir(parents=True, exist_ok=True)
    agent.parent.mkdir(parents=True, exist_ok=True)
    if args.copy or os.name == "nt":
        shutil.copytree(ROOT / "ocoos-db", skill)
    else:
        skill.symlink_to(ROOT / "ocoos-db", target_is_directory=True)
    with agent.open("xb") as destination:
        destination.write((ROOT / "ocoos_db.toml").read_bytes())
    print(skill)
    print(agent)

if __name__ == "__main__":
    main()
