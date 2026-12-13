import contextlib
import json
import os
import subprocess
import zipfile
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pack
import policy
import report


class Policy(unittest.TestCase):
    def test_release(self):
        for path in ("fonts/a.fdt", "ui/x.tex", "layouts/a.json", "corpus/x.json",
                     "pack.json", "inventory-exclusions.json"):
            self.assertTrue(policy.admit(path, "write"))
            self.assertTrue(policy.package(path))
        for path in ("README.md", "docs/a.md", "coverage.json", "glossary/a.json",
                     "gubal-validator/false-positive-reviews.json"):
            self.assertFalse(policy.package(path))
        self.assertTrue(policy.admit("glossary/a.json", "external"))
        self.assertFalse(policy.admit("docs/README.md", "external"))
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.assertTrue(policy.classify("release"))

    def test_source(self):
        for path in ("corpus/a.json", "corpus/a/b.json", "glossary/x.json", "source-sync.json"):
            self.assertTrue(policy.source(path, False))
            self.assertTrue(policy.source(path, True))
        for path in ("config/x", ".github/workflows/test.yml", "glossary/sub/x.json"):
            self.assertTrue(policy.source(path, False))
            self.assertFalse(policy.source(path, True))
        self.assertFalse(policy.source("README.md", False))

    def test_rejections(self):
        for path in ("coverage.json", "README.md\n", "a.sh", "corpus/../x.json",
                     "corpus/.git/x.json", "docs/../a.md", "corpus/a\\b.json", "other.json",
                     "corpus/x.json\n::error::", "corpus//x.json", "corpus/Ã¼.json"):
            with self.assertRaises(ValueError, msg=path):
                policy.admit(path, "admin")
        for path in ("fonts/font.tex", "ui/x.tex", "pack.json", ".github/workflows/a.yml"):
            with self.assertRaises(ValueError):
                policy.admit(path, "external")
        with self.assertRaises(ValueError):
            policy.admit(".github/workflows/a.yml", "write")
        self.assertFalse(policy.admit(".github/workflows/a.yml", "admin"))

    def test_missing_before(self):
        with self.assertRaises(ValueError):
            list(policy.changed(".", "0"*40, "a"*40))

    def test_modes(self):
        for mode in ("120000", "160000", "100755"):
            for old, new in ((mode, "000000"), ("000000", mode)):
                raw = f":{old} {new} a b M\0corpus/a.json\0".encode()
                with patch.object(policy, "git", return_value=raw), self.assertRaises(ValueError):
                    list(policy.changed(".", "a"*40, "b"*40, True))

    def test_git_range_and_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return policy.git(root, *args).decode().strip()
            def commit():
                git("add", ".")
                git("-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-qm", "test")
                return git("rev-parse", "HEAD")
            git("init", "-q")
            (root / "coverage.json").write_bytes(b"{}")
            first = commit()
            (root / "corpus").mkdir()
            (root / "coverage.json").rename(root / "corpus/a.json")
            commit()
            (root / "README.md").write_bytes(b"docs")
            last = commit()
            paths = set(policy.changed(root, first, last, True))
            self.assertEqual(paths, {"README.md", "coverage.json", "corpus/a.json"})
            with self.assertRaises(ValueError):
                [policy.admit(p, "admin") for p in paths]
            pack.extract(root, last, root / "snapshot")
            self.assertEqual((root / "snapshot/corpus/a.json").read_bytes(), b"{}")
            self.assertFalse((root / "snapshot/README.md").exists())

    def test_bad_tree(self):
        for entry in (b"120000 blob a 1\tcorpus/a.json\0", b"100644 blob a 1\t../a\0",
                      b"100644 blob a 999999999\tcorpus/x.json\0"):
            with patch.object(pack, "git", return_value=entry), self.assertRaises(ValueError):
                pack.extract(".", "HEAD", Path("unused"))


class Reports(unittest.TestCase):
    def test_canary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "corpus/flat").mkdir(parents=True)
            (path / "corpus/flat/A.json").write_bytes(b'{"gameKey":"A#42"}')
            secret = "PRIVATE_CANARY"
            rows = [{"Severity": 1, "Message": "A#42: " + secret, "Where": "A.json"},
                    {"Severity": 0, "Message": secret, "Where": "../" + secret, "GameKey": secret}]
            runs = [{"Name": "[pl]lp-macros-syntax " + secret, "Ran": True,
                     "Reason": secret, "Findings": rows, "NotChecked": rows, "Dependencies": secret}]
            public = report.project(path, runs, "pl", 40, False)
            self.assertNotIn(secret, json.dumps(public))
            first = public["rules"][0]["Findings"][0]
            self.assertEqual(first["gameKey"], "A#42")
            self.assertEqual(first["file"], "corpus/flat/A.json")
            with self.assertRaises(ValueError):
                report.project(path, runs, "pl", 0, False)
            with self.assertRaises(ValueError):
                report.project(path, runs, "pl", 137, False)

    def test_rule_coverage(self):
        self.assertEqual(len(set(report.RULES)), 32)
        self.assertEqual(len(set((ROOT / "config/source.txt").read_text().split())), 8)

    def test_revision(self):
        pr = dict(state="open", draft=False, base=dict(ref="main", sha="base",
                  repo=dict(full_name=pack.repo)), head=dict(sha="head"))
        self.assertTrue(pack.current(pr, "base", "head"))
        self.assertFalse(pack.current(pr, "new", "head"))
        self.assertFalse(pack.current(pr, "base", "new"))
        self.assertFalse(pack.current(dict(pr, draft=True), "base", "head"))
        pr["base"]["ref"] = "other"
        self.assertFalse(pack.current(pr, "base", "head"))

    def test_status(self):
        pr = dict(number=4, state="open", draft=False, base=dict(ref="main", sha="base",
                  repo=dict(full_name=pack.repo)), head=dict(sha="head"))
        with patch.dict(os.environ, GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1",
                        CLASSIFIED="success", REQUIRED="false", VALIDATED="skipped"):
            for validated, expected in (("skipped", "success"), ("cancelled", "failure"),
                                        ("failure", "failure")):
                os.environ["VALIDATED"] = validated
                pending = dict(context="pack-validation", target_url=pack.run_url(), state="pending")
                with patch.object(pack, "api", side_effect=[pr, {"statuses": [pending]},
                                  {"object": {"sha": "base"}}, {}]), patch.object(pack, "status") as status:
                    if expected == "success":
                        pack.report(pr)
                    else:
                        with self.assertRaises(ValueError):
                            pack.report(pr)
                    self.assertEqual(status.call_args.args[1], expected)


class Integration(unittest.TestCase):
    def test_merge_and_authorization(self):
        base, head = "b"*40, "a"*40
        pr = dict(number=5, state="open", draft=False,
                  base=dict(ref="main", sha=base, repo=dict(full_name=pack.repo)),
                  head=dict(sha=head, repo=dict(full_name="contributor/fork")))
        with patch.object(pack, "api", return_value=pr), patch.object(pack, "status"), \
                patch.object(pack, "fetch", return_value="merge"), patch.object(pack, "output") as output, \
                patch.object(pack, "git") as git, patch.object(pack, "changed") as changed:
            git.return_value = b"merge wrong parents"
            with self.assertRaises(ValueError):
                pack.classify(pr)
            git.return_value = f"merge {base} {head}".encode()
            changed.return_value = ["corpus/a.json", "coverage.json"]
            with self.assertRaises(ValueError):
                pack.classify(pr)
            changed.return_value = ["README.md"]
            pack.classify(pr)
            output.assert_called_once_with(required="false", revision="merge")
            changed.return_value = ["glossary/x.json"]
            pack.classify(pr)
            output.assert_called_with(required="true", revision="merge")
            changed.return_value = ["layouts/a.json"]
            with self.assertRaises(ValueError):
                pack.classify(pr)

    def test_internal_authorization(self):
        pr = dict(user=dict(login="writer"), head=dict(repo=dict(full_name=pack.repo), ref="sync/corpus-en"))
        with patch.dict(os.environ, GITHUB_ACTOR="writer", SYNC_BOT="app[bot]"):
            with patch.object(pack, "api", return_value={"permission": "read"}):
                self.assertEqual(pack.role(pr), "external")
            with patch.object(pack, "api", return_value={"permission": "write"}):
                self.assertEqual(pack.role(pr), "write")
            os.environ["GITHUB_ACTOR"] = pr["user"]["login"] = "app[bot]"
            self.assertEqual(pack.role(pr), "write")

    def test_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "pack.zip"
            manifest = Path(tmp) / "manifest.json"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("gubal-manifest.json", b'{"a":1}')
            for change in ({}, {"a": 2}, {"installedBytes": 5}, {"downloadBytes": 0}):
                data = {"a": 1, "installedBytes": 7, "downloadBytes": archive.stat().st_size}
                manifest.write_text(json.dumps(data | change))
                result = subprocess.run([sys.executable, ROOT / "scripts/manifest.py", archive, manifest],
                                        capture_output=True)
                self.assertEqual(result.returncode == 0, not change)

    def test_trust_boundary(self):
        text = (ROOT / ".github/workflows/validate-pack.yml").read_text()
        self.assertNotIn("secrets: inherit", text)
        self.assertNotIn("pull_request.head.sha", text)
        self.assertNotIn("actions/cache", text)
        self.assertEqual(text.count("ref: ${{ job.workflow_sha }}"), 3)
        self.assertEqual(text.count("uses: actions/upload-artifact@"), 1)
        self.assertIn("path: validation.json", text)
        self.assertNotIn("PRIVATE_KEY", text.split("  report:")[-1])
        entry = (ROOT / "entries/pack/validate.yml").read_text()
        self.assertIn("pull_request_target:", entry)
        self.assertNotIn("paths:", entry)
        self.assertNotIn("secrets: inherit", entry)

    def test_real_merge_ref(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            origin = Path("origin").resolve()
            origin.mkdir()
            def git(*args):
                return policy.git(origin, *args).decode().strip()
            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "t@example.org")
            git("config", "uploadpack.allowFilter", "true")
            (origin / "README.md").write_bytes(b"test")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (origin / "corpus").mkdir()
            (origin / "corpus/a.json").write_bytes(b"{}")
            git("add", ".")
            git("commit", "-qm", "head")
            head = git("rev-parse", "HEAD")
            merge = git("commit-tree", "HEAD^{tree}", "-p", base, "-p", head, "-m", "merge")
            git("update-ref", "refs/pull/1/merge", merge)
            repo = "ashdam/ffxiv-language-pack-pl"
            pr = dict(number=1, state="open", draft=False,
                      base=dict(ref="main", sha=base, repo=dict(full_name=repo)),
                      head=dict(sha=head, repo=dict(full_name="person/fork")))
            with patch.dict(os.environ, GIT_CONFIG_COUNT="1", GIT_NO_LAZY_FETCH="1",
                            GIT_CONFIG_KEY_0="url." + origin.as_uri() + ".insteadOf",
                            GIT_CONFIG_VALUE_0="https://github.com/" + repo + ".git"), \
                    patch.object(pack, "repo", repo), patch.object(pack, "status"), \
                    patch.object(pack, "api", return_value=pr), patch.object(pack, "output") as output:
                if os.name == "nt":
                    # Local upload-pack launches sh on Windows. Exercise the same tree directly.
                    with patch.object(pack, "objects", origin), patch.object(pack, "fetch", return_value=merge):
                        pack.classify(pr)
                        output.assert_called_once_with(required="true", revision=merge)
                        pack.extract(origin, merge, Path("pack"))
                        self.assertEqual(Path("pack/corpus/a.json").read_bytes(), b"{}")
                    return
                pack.classify(pr)
                output.assert_called_once_with(required="true", revision=merge)
                with patch.object(pack, "objects", Path("second.git")):
                    self.assertEqual(pack.fetch("refs/pull/1/merge", True), merge)
                    pack.extract(pack.objects, merge, Path("pack"))
                    self.assertEqual(Path("pack/corpus/a.json").read_bytes(), b"{}")
