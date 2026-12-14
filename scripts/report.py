"""Regenerate the public artifact. Never forward messages, rule labels or private paths."""
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from policy import require, safe

RULES = (Path(__file__).resolve().parents[1] / "config/pack.txt").read_text().split()
HELP = {
    "gv-structure-falsepositivereviews": "Check the review file. CorpusValidator --clean-reviews sorts reviews and removes obsolete entries.",
    "macros": "Check the macro name, arguments, delimiters and icons against the source.",
    "structure": "Check the JSON schema, game version, row keys and hashes. Run target sync.",
    "inventory": "Review inventory exclusions and remove excluded translations.",
    "consistency": "Use the same translated name for related entries.",
    "terminology": "Compare the translation with the glossary and related names.",
    "textures": "Check banner format, size, coverage and variants.",
    "puzzles": "Check the puzzle clue and answer together.",
}


@lru_cache(maxsize=4)
def keys(file):
    return set(re.findall(rb'"gameKey"\s*:\s*"([a-zA-Z0-9_#.:/-]{1,160})"', file.read_bytes()))


@lru_cache(maxsize=1)
def filenames(pack):
    index = {}
    for path in (pack / "corpus").rglob("*.json"):
        index[path.name] = path.relative_to(pack).as_posix() if path.name not in index else None
    return index


def finding(pack, item):
    result = {"severity": "error" if item["Severity"] == 1 else "warning"}
    where = item["Where"].replace("\\", "/").removeprefix("/work/pack/")
    if not safe(where):
        return result
    where = filenames(pack).get(where) or where
    for name in (where, "corpus/" + where):
        file = pack / name
        if not file.is_file():
            continue
        result["file"] = name
        if name.startswith("corpus/") and name.endswith(".json"):
            candidate = item.get("GameKey") or item["Message"].partition(": ")[0]
            if candidate.encode() in keys(file):
                result["gameKey"] = candidate
        break
    return result


def project(pack, runs, language, code, manual):
    require(code in (0, 40, 41, 42) and runs)
    report = {"validator": "failed" if code == 40 else "passed",
              "packBuilder": "skipped" if code == 40 else "failed" if code == 41 else "passed",
              "layouts": "skipped" if code in (40, 41) else "failed" if code == 42 else "passed",
              "rules": []}
    seen = set()
    for run in runs:
        name = run["Name"].removeprefix(f"[{language}]").split()[0]
        if name not in RULES and not (manual and name in ("lp-structure-glossary", "lp-terminology-drift-peoples")):
            name = "additional-rule"
        seen.add(name)
        rule = {"rule": name, "ran": run["Ran"] is True,
                "guidance": HELP.get(name) or HELP.get(name.split("-")[1], "Review the selected rule and its inputs.")}
        if name == "gv-structure-falsepositivereviews":
            counts = run.get("ObsoleteReviewsByRule", {})
            require(isinstance(counts, dict))
            allowed = set(RULES)
            if manual:
                allowed.add("lp-terminology-drift-peoples")
            require(all(key in allowed and type(n) is int and 0 < n <= 10000000 for key, n in counts.items()))
            rule["sortRequired"] = run.get("ReviewSortRequired") is True
            rule["obsoleteReviewsByRule"] = counts
        for field in ("Findings", "NotChecked"):
            rule[field] = [finding(pack, item) for item in run[field]]
        report["rules"].append(rule)
    if code == 0:
        require(seen >= set(RULES))
    return report


def publish(raw, code, language):
    require(raw.stat().st_size <= 64*1024**2)
    report = project(Path("pack"), json.loads(raw.read_bytes()), language, code,
                     os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
        print(f"Validator {report['validator']}, PackBuilder {report['packBuilder']}, "
              f"layouts {report['layouts']}.\n\n|Rule|Ran|Errors|Warnings|Unchecked|\n|---|---|---|---|---|", file=out)
        for rule in report["rules"]:
            errors = sum(f["severity"] == "error" for f in rule["Findings"])
            print(f"|{rule['rule']}|{rule['ran']}|{errors}|{len(rule['Findings'])-errors}|"
                  f"{len(rule['NotChecked'])}|", file=out)
        for rule in report["rules"]:
            if rule.get("sortRequired"):
                print("\nRun `CorpusValidator --clean-reviews` to sort reviews by rule, game key and hash.", file=out)
            if rule.get("obsoleteReviewsByRule"):
                print("\nRun `CorpusValidator --clean-reviews` to remove obsolete reviews.\n", file=out)
                for name, count in rule["obsoleteReviewsByRule"].items():
                    print(f"- `{name}` ({count})", file=out)
    Path("validation.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        code = int(sys.argv[2])
        publish(Path(sys.argv[1]), code, sys.argv[3])
    except Exception:
        sys.exit("No complete public report could be generated.")
    sys.exit(code)
