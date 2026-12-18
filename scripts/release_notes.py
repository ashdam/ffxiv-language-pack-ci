"""Use the Markdown from merged pull requests as the pack news."""
import json
import os
import re
import subprocess
import sys

from policy import git


def pages(path):
    repo = os.environ["GITHUB_REPOSITORY"]
    data = subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/{path}?per_page=100"],
        timeout=30)
    return [item for page in json.loads(data) for item in page]


def description(body):
    text = (body or "").replace("\r\n", "\n")
    text = re.sub(r"(?i)(?:^|\n)(?:(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?) +#\d+[. \n]*)+\Z", "", text)
    return text.strip("\n") if text.strip() else ""


def commit_text(message):
    message = re.sub(r"(?im)^(?:Co-authored-by|Signed-off-by|Reviewed-by|Acked-by|"
                     r"Tested-by|Reported-by|Suggested-by|Change-Id):.*$", "", message)
    return description(re.sub(r" \(#\d+\)$", "", message, flags=re.MULTILINE))


def notes(directory, revision):
    commits = git(directory, "log", "--first-parent", "--format=%H", revision, "--",
                  "corpus", "translations", "fonts", "layouts", "ui", "pack.json",
                  "inventory-exclusions.json").decode().splitlines()
    seen = set()
    for sha in commits:
        try:
            pr = next((p for p in pages(f"commits/{sha}/pulls")
                       if p["merged_at"] and p["base"]["ref"] == "main"), None)
            if pr:
                number = pr["number"]
                if number in seen:
                    continue
                seen.add(number)
                # The sync template links to the private English corpus.
                if pr["head"]["ref"] == "sync/corpus-en":
                    continue
                body = description(pr["body"])
                if body:
                    yield body
                else:
                    for item in pages(f"pulls/{number}/commits"):
                        yield commit_text(item["commit"]["message"])
                continue
        except (subprocess.SubprocessError, json.JSONDecodeError):
            print(f"Cannot read pull request notes for {sha}. Use the commit message.", file=sys.stderr)
        yield commit_text(git(directory, "show", "-s", "--format=%B", sha).decode())


if __name__ == "__main__":
    blocks = dict.fromkeys(text for text in notes(*sys.argv[1:]) if text)
    sys.stdout.buffer.write("\n\n".join(blocks).encode("utf-8"))
