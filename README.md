# Shared localization CI

The templates in `entries/` call the reusable workflows on `main`. The active workflows use the Tools commit in `actions/tools-revision/action.yml`. Validation checks the English corpus and game sheets export IDs and game versions before building.

## Workflows

- `validate-pack.yml` handles internal and fork PRs targeting main. Drafts keep `pack-validation` pending and skip validation and reporting until the PR is ready for review. The workflow checks the live PR and both parents of the merge ref, then classifies a NUL-delimited tree diff with renames disabled. An admitted documentation change needs no Reader key or pack checkout. Missing merges, changed revisions and rejected paths cannot pass. Update regular PR branches after a base change.
- `scripts/policy.py` defines admission and path filters. Both origins can edit regular corpus and glossary JSON and explicit docs. Same-repository changes to fonts, UI, layouts, metadata, glossary notes and validator reviews require write access. CI changes require maintainer authorization and independent owner review. Every PR change to coverage is rejected. Unknown paths fail closed.
- The validation job publishes three trusted .NET tools before extracting data. It reads the exact merge tree with Git plumbing, without filters, hooks, archives or a working checkout. Limits are 30,000 files, 96 MiB per file, 22 GiB total and 20,000 changes. The non-root container has no network, credentials or Docker socket. Inputs are read-only and scratch is a 26 GiB loop filesystem. Only the bounded JSON stream and exit code return to the runner. No public private-data caches are used.
- Manual and PR validation run the required rules in `config/pack.txt`. After validation passes, PackBuilder counts coverage with the precompiled LocalizationKit DLL, builds the ZIP and checks its ULDs. Manual dispatch accepts additional comma-separated rules for the selected branch. Only PR runs set a PR status.
- Pack workflows publish the complete CorpusValidator JSON for 14 days. It can include original text, translations, review hashes and dependencies. A missing, malformed or oversized report blocks success. PR comments include the rule table and links to the ZIP and workflow run. Keep free text from the report out of workflow outputs and comments.
- Pack validation reports the required sort and obsolete review counts by rule. Use the rule, game key and hash in `ObsoleteReviews` in the JSON report to remove matching entries from your local `gubal-validator/false-positive-reviews.json`.
- Manual and automatic sync require source validation. Sync PRs from Writer skip pack validation and the ZIP build. The required check passes when Writer marks the PR ready after the strict target sync check and the merge tree matches the checked tree. Protect `sync/corpus-en` against unauthorized updates.
- `classify.yml` reads before/after trees, including deletions and multi-commit pushes. Missing revisions fail closed. Only source corpus JSON, top-level glossary JSON and source-sync.json trigger automatic sync. Glossary, documentation and coverage pushes never start a release by themselves. PackBuilder does not distribute glossary files. Manual release on main bypasses filtering. Release retains strict sync, full builds, layout checks, provenance, ZIP/manifest checks, notes, tags and the Writer coverage commit.

## Pack news

Write player-facing Markdown in the PR description. Releases use it once per merged PR that changes pack content. Direct commits and PRs without descriptions use commit messages. Put issue closing lines at the end.
The release caller needs pull request read access. Automatic corpus sync PRs do not supply news.

## Activation and rollback

1. Review and merge Tools changes first. Pin the reviewed commit in the shared action. Keep the legacy validator on its compatible toolchain until retired. Run the Check workflows job before merging CI changes.
2. Render callers with `python3 scripts/entries.py ../ffxiv-language-pack-pl`. Use `--check` to verify their contents. The command accepts multiple pack and source checkouts.
3. Verify reusable workflow access across both owners and repository Actions policies. GitHub's [public repository policy](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target) can block the trigger. Keep existing settings until owner approval. If blocked, retain the previous manual fork workflow while reviewing an isolated pilot or a trusted workflow_run relay that independently fetches the PR and consumes no untrusted artifacts.
4. Configure `LOCALIZATION_READER_CLIENT_ID` and `LOCALIZATION_READER_PRIVATE_KEY` for read-only access to the private corpus, tools and game sheets. Configure `LOCALIZATION_WRITER_CLIENT_ID` and `LOCALIZATION_WRITER_PRIVATE_KEY` for source sync and pack coverage only. Set the pack variable `LOCALIZATION_WRITER_LOGIN` to the exact Writer bot login including [bot]. Restrict write access and workflow dispatch to trusted collaborators. Never give contributors access to Reader secrets.
5. Before activation require up-to-date branches, code owner review for workflows, restricted bypass and `pack-validation` from GitHub Actions. Verify no other workflow can publish the context. Keep linguistic review. Test PL on an approved default branch with an internal PR and an independent non-writer fork, including stale, denied and cancelled cases. A feature-branch edit alone cannot exercise the new trigger. Verify sync PR event delivery and old required checks before switching. Only after acceptance deploy identical ES, IT and PT-BR callers. Test the private source caller separately.
6. To roll back a shared workflow change, revert it on CI main and rerun validation. Do not dispatch a release to test a migration.

## Dependency updates

Update `TOOLS_REVISION` in `actions/tools-revision/action.yml`. Compare `CorpusValidator --rule-list` with both rule lists before changing validator rules. Use synthetic data for public CI tests. Keep private validation logs, snapshots and release intermediates local.
