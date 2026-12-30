---
description: Test, commit, push, open a PR and merge the current Spendly feature
argument-hint: "Optional commit message e.g. feat: let users delete expenses"
allowed-tools: Read, Grep, Glob, Agent, Bash(git:*), Bash(gh:*)
disable-model-invocation: true
---

Ship the current Spendly feature to `main`. Follow the rules in CLAUDE.md.
Run the steps in order. If one fails, stop, show the error and say what has
already happened (committed, pushed, PR opened).

User input: $ARGUMENTS

## Step 1 - Check there is something to ship
Run `git status`, `git branch --show-current`, `git fetch origin` and
`git log origin/main..HEAD --oneline`.

- No uncommitted changes and no commits ahead of `origin/main`: say there is
  nothing to ship and stop.
- A merge or rebase is in progress, or there are conflicts: stop.

## Step 2 - Get onto a feature branch
If the current branch is `main`, create `feature/<short-kebab-name>` from the
changes and switch to it. Never commit or push directly to `main`. If local
`main` already has commits that `origin/main` lacks, stop and ask.

## Step 3 - Run the tests
Use the spendly-test-runner subagent to run the whole test suite. If any test
fails, report the failures and stop. Do not edit code or tests to make them
pass.

## Step 4 - Check what is going in
Look at `git diff HEAD`, the untracked files and
`git diff origin/main...HEAD`. Stop and ask if you find:

- secrets, `.env`, database files, `venv/` or `__pycache__/`
- names of courses, instructors or channels, in files or commit messages
- leftover debug prints or commented-out code
- files that have nothing to do with this feature

## Step 5 - Commit
Skip if there is nothing uncommitted. Stage the feature's files by name, not
with `git add -A`.

Use the message in the user input if one was given. Otherwise write a
Conventional Commit message:

- `feat:` new feature, `fix:` bug fix, `style:` formatting only,
  `chore:` config or tooling, `docs:` documentation only
- lowercase, no period at the end, under 72 characters
- say what the user can now do, not what the code does
- good: `feat: let signed-in users edit their expenses`
- bad: `feat: added edit route to app.py`

No AI attribution: no `Co-Authored-By` trailer and no "Generated with" line,
here or in the pull request.

## Step 6 - Push
`git push -u origin <branch>`. Never force push. If the push is rejected, stop.

## Step 7 - Open the pull request
If `gh pr view` shows an open PR for this branch, reuse it. Otherwise find the
feature's spec in `.claude/specs/` and run `gh pr create --base main`.

Title: the feature in plain English, with no `feat:` prefix.

Description:
```markdown
## What this PR does
<one paragraph based on the spec's Overview, matching what was actually built>

## Changes
<one bullet per changed file, with a one-line description>

## Definition of done
<the spec's checklist. Mark [x] only for items a passing test or your own check
confirmed. Leave the rest as [ ].>

## How to test
1. Run `python app.py` and open port 5001
2. <steps from the spec that show the feature working>
```

If no spec matches, say so and write only "What this PR does" and "Changes".
The Step 4 checks apply to the title and description too.

## Step 8 - Confirm the merge
Show the PR link, the files changed and the test result. Ask "Merge into main?"
and wait. Merge only after a yes.

## Step 9 - Merge and clean up
Run:
```
gh pr merge --merge --delete-branch
git checkout main
git pull origin main
```
If GitHub blocks the merge (conflicts, failing checks, required review), report
why and stop. Do not bypass it with `--admin`.

## Step 10 - Report
```
Commit: <hash> <subject>
PR:     <url>
Tests:  <passed count>
Branch: main, up to date
```
