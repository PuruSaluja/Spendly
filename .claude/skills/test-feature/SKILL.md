---
name: test-feature
description: Write and run tests for a Spendly feature from its spec
argument-hint: <spec name, e.g. 05-backend-routes-profile-page>
disable-model-invocation: true
---

Test the Spendly feature described by: $ARGUMENTS

1. Find the matching spec in `.claude/specs/`. If nothing was given, or more
   than one spec or none matches, list the specs and ask which one.
2. Use the spendly-test-writer subagent to write tests from that spec. Give it
   the spec path, and do not describe the implementation to it.
3. After it has finished, use the spendly-test-runner subagent to run the test
   file it wrote or changed. Give it that file path.
4. Report the results, and any gaps the writer found in the spec.

Do not change application code or tests to make them pass without asking.
