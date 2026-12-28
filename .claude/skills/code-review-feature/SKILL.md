---
name: code-review-feature
description: Run the Spendly security and quality reviewers together and combine their reports
argument-hint: <spec name, optional, e.g. 05-backend-routes-profile-page>
disable-model-invocation: true
---

Review the Spendly feature: $ARGUMENTS

1. Work out what to review. Use the uncommitted changes (`git diff HEAD` and
   new untracked files). If there are none, use `git diff main...HEAD`. If both
   are empty, say there is nothing to review and ask which files to look at.
2. If a spec name was given, find it in `.claude/specs/`. If it matches none or
   several, stop, list the specs and ask which one.
3. Start the spendly-security-reviewer and spendly-quality-reviewer subagents
   at the same time. Give both the same list of files, how to get the diff, and
   the spec path if there is one.
4. When both have finished, give one combined report:
   - findings ordered by severity, bugs and security problems first
   - each one marked "security" or "quality", with `file:line`, why it matters
     and the suggested fix
   - a problem found by both listed once
   - older problems and "Polish" items in their own short lists
   - "Doing well"
   - an action plan: a numbered checklist of fixes, most severe first
   - one verdict:
     - "approved": nothing to fix
     - "approved with suggestions": only low-severity or polish items, fine to
       commit
     - "changes requested": any bug, missing spec requirement, or medium or
       high security finding
5. If there is anything to fix, end by asking: "Do you want me to implement the
   action plan now?" Change no files until the user says yes.

If a reviewer fails or returns nothing, say so, call the review incomplete and
do not approve it.
