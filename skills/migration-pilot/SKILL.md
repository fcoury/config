---
name: migration-pilot
description: Assess whether a language or framework migration can be verified, or run a bounded trial comparing a small port with the original. Use only when explicitly invoked.
---

# Migration pilot

Decide whether to expand a migration. Default to a read-only assessment. When asked to run a pilot, carry it through the decision in an isolated local workspace. Keep the original intact. Treat rollout, paid infrastructure and a full rewrite as separate scope.

## 1. Assess

- Identify the goal, source and target, source revision, actual entry points, and a measurable property the migration should improve. Cite code and tests. Distinguish tests that drive public interfaces from tests that would have to change with the implementation.
- Pick a thin slice spanning ordinary logic, a hard semantic difference, and a shared or stateful boundary. Prefer three representative units. For a redesign, compare a user journey end to end.
- Define the comparison in advance. List inputs, outputs, errors, side effects, ordering, build modes and platforms. Specify any acceptable differences, performance limits, excluded surfaces, inherited failures and rollback path. Replay nondeterminism. Keep duplicate writes out of live systems.
- For assessment only, return the evidence, smallest useful trial, and blockers. Leave files untouched. If no independent test can distinguish correct from broken behavior, recommend building one before translation.

## 2. Pilot

**Freeze the checks first.** Record the agreement and limits in the trial workspace. Bound elapsed time, worker count and repair rounds. Respect any spend cap. If a hard budget cannot be enforced, stop before incurring it.

- Pin the original binary, build flags, tool versions, inputs and comparator. If tests depend on internals, build a small driver around the public surface. Run the original twice. Preserve case identities, counts, and skip reasons. Keep held-out cases out of implementation and review contexts.
- Test the comparator with a wrong value, a wrong error and a missing result. Check that permitted differences pass too.
- Test the *cases* by planting a plausible semantic mistake in a disposable copy, such as capturing a variable too early or rounding twice. If it escapes, add a discriminating case and rerun. Record which suite caught it. Keep planted faults separate from defects discovered in the actual port.

**Share decisions.** Record each ambiguous mapping, its source evidence and target rule. Trace lifetime, cleanup and error paths across callers. Preserve recognizable structure when practical. Mark unresolved items. Assign disjoint writable paths. The coordinator owns tests, Git and expensive builds. Verify protected file hashes when workers finish.

**Compare methods when requested.** Use a single agent with self-checks as the baseline. Give both arms the same source, model, rules, visible tests, tools and per-arm ceiling. Use fresh contexts and separate directories. Freeze both candidates before scoring on hidden cases. Save the reviewed arm's initial draft too, so reviewers get credit only for differences they actually fixed. If recording spend or isolation is impossible, disclose the limitations.

**Review an immutable draft.** Give two independent readers the original, rules and draft without the author's reasoning. One looks for behavior differences. One traces ownership, ordering and error paths. For a suspected discrepancy require the smallest runnable input, command, both observations and source locations. After independent submissions, have the other reader rerun and try to refute each case. Record confirmed, refuted and unresolved findings separately. A risk without a reproducer stays visible. If independent readers are unavailable, report the reduced review coverage.

**Repair and verify.** For confirmed defects, use a single fixer and keep the examples as regression cases. For recurring mistakes, revise the shared rule, inspect every affected site and invalidate stale passes. Check the revised patch. Stop at the ceiling or after two rounds without progress. Rebuild the final candidate and rerun the complete required matrix, including optimized builds where relevant. Audit stubs, disabled tests and safety assumptions. Score all arms on the same cases. Deduplicate cases and report reviewer contributions separately. Use fresh held-out cases after revealing previous results.

## 3. Decide

Lead with **proceed to the next slice**, **revise and repeat**, or **stop**. Proceed only if all required cases ran, there are no unexplained differences or unresolved material risks, and the operational goal and budget were met.

Report revisions or hashes, scope, reproduction commands, cases passed/failed/skipped by build, independent findings and repairs, remaining risks, elapsed time, worker usage, human time and cost. Mark unavailable measurements explicitly. Separate tested results from release readiness. One small run cannot establish scale or the value of extra reviewers.

## Method and provenance

Adapted from [Jarred Sumner's Bun account](https://bun.com/blog/bun-in-rust), [his later checker review](https://github.com/oven-sh/bun/pull/44361) and [Anthropic's generalized migration kit](https://github.com/anthropics/code-migration-kit-with-claude-code/tree/cf91c9d5068d9aaf95a36164169f08c3e636c909). The controlled baseline and bounded decision are pilot design choices. No external kit or historical workflow is required.
