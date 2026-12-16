# AGENTS.md

Guidelines for agents working in this repository. Privacy protection is mandatory.

## Privacy boundary

Real personal data MUST stay local and untracked:

- Allowed locations for real personal data:
  - `input/` — photos, `input/anniversaries.json`, and the generated `input/anniversaries.tex`
  - generated `main.pdf`
  - generated `build/` directory
- These paths are git-ignored. Never remove them from `.gitignore`, never `git add -f` them, and never copy their contents into tracked files.

Tracked files MUST NOT contain real personal names, birthdays, anniversaries, absolute private paths, or real personal dates (including birth years). This applies to:

- `README.md`, comments, examples, tests, commit messages, tags
- `main.tex`: it must contain only generic placeholders such as `\AnnivTags{month}` / `\AnnivFooterNote{month}` and `\InputIfFileExists{input/anniversaries.tex}{}{}`. Never inline real anniversary labels or footer text into `main.tex`.
- Any other tracked artifact.

When documentation needs an example, use obviously fictitious placeholder names and fictitious dates that differ from any real user data.

## Data flow

1. `input/anniversaries.json` holds real personal data (git-ignored).
2. `generate_calendar.py` reads it and writes the git-ignored `input/anniversaries.tex` fragment.
3. `main.tex` loads that fragment at compile time via placeholders; it stays clean and safe to commit.
4. `main.pdf` embeds the rendered dates and is git-ignored.

If a change would put real data into `main.tex`, the generator source, logs in the repository, or docs, reject the change and use the placeholder/fragment mechanism instead.

## Git commit and push authorization

- Do NOT run `git commit` or `git push` proactively or as part of finishing a task.
- Only create commits or push when the user explicitly asks for it (for example, "git commit", "git commit push", or an explicit instruction to commit/push).
- Previous commit/push requests in the same session do not authorize later commits or pushes; each request needs to be explicit.
- Preparing and editing files, running checks, and showing `git diff` are allowed without asking, but never continue from staging to commit/push unless the user explicitly requested it.
- Before any authorized commit or push, still run the mandatory privacy checks below; never commit or push if a check fails.

## Mandatory checks before commit and push

Run these from the repository root and review the output:

```bash
# 1. Confirm private files remain ignored and are not staged
git status --short --ignored

# 2. Inspect exactly what will be committed
git diff --cached --stat
git diff --cached

# 3. Ensure no private files are tracked (only input/.gitkeep is allowed under input/)
git ls-files

# 4. Check tracked tree and every local commit for real anniversary names from input/anniversaries.json
python3 - <<'PY'
import json
import re
import subprocess
from pathlib import Path

src = Path("input/anniversaries.json")
if not src.exists():
    raise SystemExit("input/anniversaries.json missing; cannot run privacy audit")
items = json.loads(src.read_text(encoding="utf-8"))
if isinstance(items, dict):
    items = items.get("anniversaries", [])
names = [str(item["name"]) for item in items if "name" in item]
if not names:
    raise SystemExit("no names found in input/anniversaries.json")
pattern = "|".join(re.escape(name) for name in names)
revs = subprocess.check_output(["git", "rev-list", "--all"], text=True).split()
result = subprocess.run(["git", "grep", "-n", "-I", "-E", pattern, *revs], text=True)
if result.returncode == 0:
    raise SystemExit("PRIVACY LEAK: real anniversary labels appear in tracked history")
print("privacy audit passed")
PY
```

Also manually review `git diff --cached` for dates, years, relationship terms, and any `\AnnivTags` / `\AnnivFooterNote` content beyond the placeholder calls.

Rules:

- Never commit or push a commit that contains real personal data, even temporarily or on a branch that will be deleted later.
- Never force-push private data, even to a private fork.
- If leaked data is found before push: amend/rewrite the local commits and re-run the checks.
- If leaked data was already pushed: stop, rewrite the affected history, expire reflogs, prune unreachable objects, and force-push with lease. Treat the remote as compromised: because GitHub may keep unreachable commits accessible by SHA, deleting and recreating the remote repository (or asking GitHub Support to purge) is required for full removal. Notify the user and confirm before destructive remote actions.
- Re-run the history search after any history rewrite.

## Do not

- Do not add real data to fixtures, sample JSON in docs, comments, or commit messages.
- Do not disable, weaken, or narrow the ignore rules protecting `input/`, `main.pdf`, or `build/`.
- Do not print real personal data from committed scripts.
