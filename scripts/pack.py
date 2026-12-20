"""Only Git objects cross the PR boundary. Never checkout or unpack an archive."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from policy import PACK, SHA, admit, changed, git, output, require, safe

env = os.environ
repo = env.get("GITHUB_REPOSITORY")
objects = Path("objects.git")


def api(path, **body):
    cmd = ["gh", "api", f"repos/{repo}/{path}"]
    if body:
        cmd += ["--input", "-"]
    return json.loads(subprocess.check_output(cmd, input=json.dumps(body).encode() if body else None))


def status(head, state, description):
    api("statuses/" + head, context="pack-validation", state=state,
        target_url=run_url(), description=description)


def run_url():
    return f"https://github.com/{repo}/actions/runs/{env['GITHUB_RUN_ID']}/attempts/{env['GITHUB_RUN_ATTEMPT']}"


def current(pr, base, head):
    return (pr["state"] == "open" and not pr["draft"] and pr["base"]["ref"] == "main"
            and pr["base"]["repo"]["full_name"] == repo and pr["base"]["sha"] == base
            and pr["head"]["sha"] == head)


def writer_sync(pr):
    writer = env.get("SYNC_BOT")
    head = pr["head"]
    return bool(writer and (pr.get("user") or {}).get("login") == writer
                and (head.get("repo") or {}).get("full_name") == repo
                and head.get("ref") == "sync/corpus-en")


def role(pr):
    if pr["head"]["repo"]["full_name"] != repo:
        return "external"
    login = pr["user"]["login"]
    if writer_sync(pr) and login == env["GITHUB_ACTOR"]:
        return "write"
    permissions = [api("collaborators/" + quote(user, safe="") + "/permission")["permission"]
                   for user in {login, env["GITHUB_ACTOR"]}]
    if all(p in ("maintain", "admin") for p in permissions):
        return "maintain"
    return "write" if all(p in ("write", "maintain", "admin") for p in permissions) else "external"


def fetch(ref, blobs=False):
    objects.mkdir()
    git(objects, "init", "--bare", "-q")
    git(objects, "fetch", "--no-tags", "--depth=1" if blobs else "--depth=2",
        "--filter=blob:limit=100m" if blobs else "--filter=blob:none",
        f"https://github.com/{repo}.git", ref)
    return git(objects, "rev-parse", "FETCH_HEAD").decode().strip()


def classify(pr, action=None):
    if not pr:
        require(env["GITHUB_EVENT_NAME"] == "workflow_dispatch")
        output(required="true", revision=env["GITHUB_SHA"])
        return
    sync = writer_sync(pr)
    if sync and (action != "ready_for_review" or env["GITHUB_ACTOR"] != env.get("SYNC_BOT")):
        return
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    require(re.fullmatch(SHA, head) and re.fullmatch(SHA, base))
    if not pr["draft"]:
        status(head, "pending", "Checking the proposed merge")
    live = api(f"pulls/{pr['number']}")
    if pr["draft"] or live["draft"]:
        # A late draft event must not replace the status of a ready PR.
        if live["draft"] and live["state"] == "open" and live["head"]["sha"] == head:
            status(head, "pending", "Validation will start when the PR is ready for review")
        return
    require(current(live, base, head))
    merge = fetch(f"refs/pull/{int(pr['number'])}/merge")
    require(git(objects, "rev-list", "--parents", "-n", "1", merge).decode().split() == [merge, base, head])
    paths = list(changed(objects, base, merge, True))
    require(len(paths) <= 20000)
    access = role(live)
    # Evaluate every path even after the first path requiring a build.
    try:
        required = [admit(p, access) for p in paths]
    except ValueError:
        print("Rejected change. Use regular pack data or documentation. Coverage is generated. "
              "Fork data must be corpus or glossary JSON.")
        raise
    if sync:
        require(git(objects, "rev-parse", f"{merge}^{{tree}}") == git(objects, "rev-parse", f"{head}^{{tree}}"))
    output(required=str(not sync and any(required)).lower(), revision=merge)


def extract(directory, revision, dest):
    entries = []
    total = 0
    tree = git(directory, "ls-tree", "-rlz", revision)
    for record in tree.split(b"\0")[:-1]:
        info, path = record.decode().split("\t", 1)
        mode, kind, oid, size = info.split()
        require(mode == "100644" and kind == "blob" and safe(path))
        total += int(size)
        require(int(size) <= 96*1024**2 and total <= 22*1024**3 and len(entries) < 30000)
        if path.startswith(("corpus/", "glossary/", "fonts/", "layouts/", "ui/", "gubal-validator/")) or path in (
                "pack.json", "inventory-exclusions.json"):
            entries.append((oid, path, int(size)))

    dest.mkdir()
    with subprocess.Popen(["git", "-C", directory, "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for oid, path, size in entries:
                proc.stdin.write((oid + "\n").encode())
                proc.stdin.flush()
                require(proc.stdout.readline() == f"{oid} blob {size}\n".encode())
                target = dest / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as file:
                    while size:
                        block = proc.stdout.read(min(size, 1024**2))
                        require(block)
                        file.write(block)
                        size -= len(block)
                require(proc.stdout.read(1) == b"\n")
        finally:
            proc.stdin.close()
        require(proc.wait() == 0)


def snapshot(pr, language):
    revision = env["REVISION"]
    require(re.fullmatch(SHA, revision))
    ref = f"refs/pull/{int(pr['number'])}/merge" if pr else revision
    require(fetch(ref, True) == revision)
    dest = Path("pack")
    extract(objects, revision, dest)
    require((dest / "pack.json").stat().st_size <= 65536)
    identity = json.loads((dest / "pack.json").read_bytes())
    require(identity["repo"] == repo and identity["language"].lower() == language)
    output(language=language)


def report(pr):
    if not pr:
        return
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    number = int(pr["number"])
    passed = env["CLASSIFIED"] == "success" and (
        (env["REQUIRED"] == "true" and env["VALIDATED"] == "success") or
        (env["REQUIRED"] == "false" and env["VALIDATED"] == "skipped"))
    live = api(f"pulls/{number}")
    if live["draft"] or live["head"]["sha"] != head:
        return
    latest = next((s for s in api(f"commits/{head}/status")["statuses"]
                   if s["context"] == "pack-validation"), None)
    if latest and latest["target_url"] != run_url():
        raise ValueError("Superseded validation")
    fresh = current(live, base, head) and api("git/ref/heads/main")["object"]["sha"] == base
    if passed and fresh and latest and latest["state"] == "pending":
        result = "success"
        if writer_sync(pr):
            message = "Target sync check passed"
        else:
            message = "Validation passed" if env["REQUIRED"] == "true" else "Data validation not required"
    else:
        result = "failure"
        message = "Validation failed or revision unavailable"
    status(head, result, message)
    if fresh:
        parts = [f"{message} for {head[:12]}."]
        if env.get("VALIDATION_SUMMARY"):
            parts.append(env["VALIDATION_SUMMARY"])
        artifact = env.get("ARTIFACT_ID", "")
        if re.fullmatch(r"[0-9]+", artifact):
            url = f"https://github.com/{repo}/actions/runs/{env['GITHUB_RUN_ID']}/artifacts/{artifact}"
            parts.append(f"[Full report (ZIP)]({url})")
        parts.append(f"[Actions run]({run_url()})")
        api(f"issues/{number}/comments", body="\n\n".join(parts))
    require(result == "success")


if __name__ == "__main__":
    try:
        language = re.fullmatch(PACK, repo).group(1)
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
        pr = event.get("pull_request")
        if sys.argv[1] == "snapshot":
            snapshot(pr, language)
        elif sys.argv[1] == "classify":
            classify(pr, event.get("action"))
        else:
            report(pr)
    except Exception:
        sys.exit("Pack check failed. Check admission, merge availability and the current revision.")
