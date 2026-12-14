"""Keep the validator JSON intact. Only trusted labels and counts go into Markdown."""
import json
import math
import os
import sys
from pathlib import Path

from policy import require

RULES = (Path(__file__).resolve().parents[1] / "config/pack.txt").read_text().split()


def summary(runs, language, code, manual):
    require(code in (0, 40, 41, 42) and isinstance(runs, list) and runs)
    allowed = set(RULES)
    if manual:
        allowed.update(("lp-structure-glossary", "lp-terminology-drift-peoples"))
    validator = "failed" if code == 40 else "passed"
    builder = "skipped" if code == 40 else "failed" if code == 41 else "passed"
    layouts = "skipped" if code in (40, 41) else "failed" if code == 42 else "passed"
    lines = [f"Validator {validator}, PackBuilder {builder}, layouts {layouts}.", "",
             "| Rule | Errors | Warnings | Status | Unchecked | Time |",
             "|---|---:|---:|---|---:|---:|"]
    notes = []
    seen = set()
    for run in runs:
        name = run["Name"].removeprefix(f"[{language}]").split()[0]
        if name not in allowed:
            name = "additional-rule"
        seen.add(name)
        findings, unchecked = run["Findings"], run["NotChecked"]
        require(isinstance(findings, list) and isinstance(unchecked, list) and type(run["Ran"]) is bool)
        errors = sum(item["Severity"] == 1 for item in findings)
        status = "Checked"
        if not run["Ran"] or unchecked:
            status = "Not run" if not run["Ran"] and not run.get("Rows") else "Partial"
        ms = run.get("ElapsedMilliseconds")
        duration = f"{ms/1000:.3f} s" if type(ms) in (int, float) and math.isfinite(ms) else "-"
        lines.append(f"| {name} | {errors} | {len(findings)-errors} | {status} | {len(unchecked)} | {duration} |")
        if name == "gv-structure-falsepositivereviews":
            if run.get("ReviewSortRequired") is True:
                notes.append("Sort reviews by rule, game key and hash.")
            for rule, count in run.get("ObsoleteReviewsByRule", {}).items():
                require(rule in allowed and type(count) is int and 0 < count <= 10000000)
                notes.append(f"- {rule} ({count} obsolete reviews)")
    if code == 0:
        require(seen >= set(RULES))
    if notes:
        lines.extend(["", "Review cleanup", "", *notes])
    table = "\n".join(lines)
    require(len(table) <= 50000)
    return table


def publish(raw, code, language):
    require(raw.stat().st_size <= 64*1024**2)
    data = raw.read_bytes()
    table = summary(json.loads(data), language, code, os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
        print(table, file=out)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"summary<<END_TABLE\n{table}\nEND_TABLE", file=out)
    temporary = Path("validation.json.tmp")
    temporary.write_bytes(data)
    temporary.replace("validation.json")


if __name__ == "__main__":
    try:
        code = int(sys.argv[2])
        publish(Path(sys.argv[1]), code, sys.argv[3])
    except Exception:
        sys.exit("No complete validation report could be generated.")
    sys.exit(code)
