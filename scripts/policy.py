"""Classify Git tree differences without checking out contributor files."""
import base64
import os
import re
import subprocess
import sys
from pathlib import Path

PACK = r"ashdam/ffxiv-language-pack-(es-es|it|pl|pt-br|tr)"
SHA = r"[0-9a-f]{40}"
DATA = r"(corpus|glossary)/([A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.json"
CONTROLLED = r"(fonts/.*\.(fdt|tex)|layouts/.*\.json|ui/.*\.(tex|png)|pack\.json|inventory-exclusions\.json|glossary/[^/]+\.md|gubal-validator/.*\.json)"
DOC = r"((README|LICENSE)(\.md|\.txt)?|docs/.*\.(md|txt|png))"


def require(condition):
    if not condition:
        raise ValueError("Revision, path or admission check failed")


def safe(path):
    return len(path) <= 240 and all(
        re.fullmatch(r"[a-zA-Z0-9_.-]+", part) and part.lower() not in (".", "..", ".git")
        and not part.endswith(".") for part in path.split("/"))


def package(path):
    return path.startswith(("corpus/", "layouts/", "ui/", "fonts/")) or path in (
        "pack.json", "inventory-exclusions.json")


def source(path, sync):
    if path == "source-sync.json" or (path.startswith("corpus/") and path.endswith(".json")):
        return True
    if sync:
        return bool(re.fullmatch(r"glossary/[^/]+\.json", path))
    return path.startswith(("glossary/", "config/", ".github/workflows/"))


def admit(path, role):
    require(safe(path))
    if re.fullmatch(DOC, path):
        return False
    if re.fullmatch(DATA, path):
        return True
    if role in ("write", "maintain", "admin") and re.fullmatch(CONTROLLED, path):
        return True
    if role in ("maintain", "admin") and (
            path.startswith(".github/") or path in (".gitattributes", ".gitignore")):
        return False  # Separate mandatory owner review.
    raise ValueError("Path outside the contribution policy")


def git(directory, *args):
    return subprocess.check_output(["git", "-C", directory, *args], stderr=subprocess.DEVNULL)


def changed(directory, base, head, check_modes=False):
    for sha in (base, head):
        require(re.fullmatch(SHA, sha) and sha != "0"*40)
    raw = git(directory, "diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff",
              "-z", base, head, "--").split(b"\0")
    require(raw.pop() == b"" and len(raw) % 2 == 0)
    for entry, name in zip(raw[::2], raw[1::2]):
        old, new, _, _, op = entry[1:].split()
        if check_modes:
            require(op in (b"A", b"M", b"D") and all(
                m in (b"100644", b"000000") for m in (old, new)))
        yield name.decode("utf8")


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for name, value in values.items():
            print(f"{name}={value}", file=out)


def classify(kind):
    require(kind in ("source", "release", "sync"))
    env = os.environ
    if env["GITHUB_EVENT_NAME"] not in ("pull_request", "push"):
        return True
    before, after = env["BEFORE"], env["GITHUB_SHA"]
    repo = Path("history")
    repo.mkdir()
    git(repo, "init", "-q", "--bare")
    # Fetch trees only, including the complete before/after range of a push.
    for sha in (before, after):
        require(re.fullmatch(SHA, sha) and sha != "0"*40)
    auth = base64.b64encode(("x-access-token:" + env["GH_TOKEN"]).encode()).decode()
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
    env["GIT_CONFIG_VALUE_0"] = "Authorization: Basic " + auth
    git(repo, "fetch", "--filter=blob:none", "--depth=1", "--no-tags",
        "https://github.com/" + env["GITHUB_REPOSITORY"] + ".git", before, after)
    paths = changed(repo, before, after)
    return any(package(p) if kind == "release" else source(p, kind == "sync") for p in paths)


if __name__ == "__main__":
    output(required=str(classify(sys.argv[1])).lower())
