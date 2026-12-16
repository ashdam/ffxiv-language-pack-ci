"""Render callers for the selected local checkouts at this CI revision."""
import argparse
import re
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repositories", nargs="+", type=Path)
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
revision = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()

for repo in args.repositories:
    if repo.name == "ffxiv-corpus-en":
        kind = "source"
    elif re.fullmatch("ffxiv-language-pack-(pl|it|es-es|pt-br|tr)", repo.name):
        kind = "pack"
    else:
        parser.error(f"Unexpected repository {repo}")
    for template in (root / "entries" / kind).glob("*.yml"):
        target = repo / ".github/workflows" / template.name
        expected = template.read_text(encoding="utf8").replace("@CI_SHA", "@" + revision)
        if args.check:
            if target.read_text(encoding="utf8") != expected:
                raise SystemExit(f"Outdated workflow: {target}")
        else:
            target.write_text(expected, encoding="utf8", newline="\n")
