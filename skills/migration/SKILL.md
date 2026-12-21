---
name: migration
description: Assess, pilot, expand, resume, verify, or plan the cutover of a language or framework migration. Use only when explicitly invoked.
---

# Migration

Use the requested mode or its plain-language equivalent. Default to **assess** if the user hasn't requested implementation. A successful check never starts the next stage on its own. Honor a request covering several stages in order, within its scope and budget.

| Invocation | Scope |
|---|---|
| `$migration assess` | Inspect the project read-only and propose the smallest useful trial. |
| `$migration pilot` | Establish independent checks, port representative units and decide whether to expand. |
| `$migration expand --batch-size 20` | Complete one batch of up to 20 eligible units. Expansion requires an explicit request. |
| `$migration resume` | Recover the active run and its remaining budget. With no active run, report the last decision and next eligible action. |
| `$migration verify` | Rebuild and compare the entire planned scope against the reference. |
| `$migration cutover` | Prepare a release and rollback plan for the verified candidate. |

Treat these as instructions to Codex. The bundled [checkpoint helper](scripts/progress.py) manages local records. You perform the actual implementation, review and validation. A migration request alone does not authorize publishing, paid fleets, changing live traffic, deleting the old implementation or irreversible data changes.

## Assess

- Identify the intended benefit, pinned source, target, real entry points, maintainers' constraints and a measurable success criterion. Cite code and tests. Separate tests that exercise a stable public surface from ones coupled to the old internals.
- Select a small slice covering ordinary behavior, a difficult semantic difference and a shared or stateful boundary. Prefer three representative units. For a redesign, compare a user journey end to end.
- Propose an independent comparison, known gaps, budget and rollback path. Explain if a smaller change could meet the goal. For assessment only, return feasibility, evidence, blockers and a trial proposal. Leave files untouched.

## Start or resume

For any other mode, read [the checkpoint protocol](references/checkpoints.md). Use the project's existing migration directory or the user's specified location. Locate state before creating anything. Keep trial edits isolated from the working original.

- Read the plan, rules, decisions, findings, parity agreement, progress and latest report. Reconcile the recorded outputs with the actual files, including local edits. Check source drift, build flags, fixtures, upstream fixes and corresponding tests. Never infer completion from a generated file or a past green run alone.
- Before editing a batch, record its unit IDs, limits, output paths and candidate identity. Checkpoint partial work in the run notes after meaningful milestones. Keep one coordinator responsible for shared records, Git, integration and expensive builds.
- On **resume**, continue only the recorded active scope. Recover valid patches and check completed steps before repeating them. Never reset the budget or take another batch implicitly. If evidence is missing, results are stale or ownership is unclear, resolve that before trusting the checkpoint. Preserve unrelated work.

## Pilot

1. **Define the agreement.** Map the planned units and dependencies. Pin the original binary, tools, build options, fixtures, runners and comparison rules. Specify public outputs, errors, side effects, ordering, permitted differences, performance thresholds, required builds, inherited failures and exclusions. Replay nondeterministic inputs. Prevent duplicate live writes.
2. **Prove the checks work.** Run the original twice. If existing tests import internals, build a driver around the public boundary. Require rejection of a wrong value, wrong error and missing result. Confirm permitted differences pass. Plant a plausible semantic mistake in a disposable copy, such as a stale binding or double rounding. If the suite misses it, add a discriminating case and rerun. Separate planted faults from real findings. Keep held-out cases out of worker contexts.
3. **Decide the translation rules.** Record ambiguous mappings with source evidence. Trace lifetimes, cleanup and error paths across callers. Preserve recognizable structure when practical. For a disputed rule, compare a literal draft with an idiomatic one against the original. Mark unresolved assumptions.
4. **Run the batch loop below.** When comparing methods, give a solo agent with self-checks and a reviewed team the same source, model, rules, visible tests, tools and per-run ceilings in separate workspaces. Save the draft before review. Freeze both final candidates before scoring on identical held-out and reviewer cases. Report unique reviewer contributions, time and spend separately.

## Expand and review

Use this loop for both the pilot and later batches. Expansion requires a passing pilot. Select the next dependency-ready units in plan order, up to the requested ceiling. Default to the size of the pilot. Do not fill spare capacity with unrelated work.

1. **Translate.** Assign disjoint outputs. Parallelize independent units when available. Keep shared interfaces under one owner. Run inexpensive checks locally. Batch slow builds centrally and distribute grouped diagnostics by root cause.
2. **Challenge the frozen draft.** Give two independent reviewers the source, rules and draft without the author's rationale. One looks for observable differences. The other traces ownership, ordering and error paths. Require a minimal input, command, both observations and source locations. Have the other reviewer try to refute each suspected difference. Record confirmed, refuted and unresolved findings. If independent review is unavailable, disclose reduced coverage.
3. **Repair the cause.** Have one fixer address confirmed findings. Retain reproducers as regression tests. For recurring mistakes, change the rule, identify previous users and reopen affected work and dependents. Recheck revised patches. Keep unresolved risks visible.
4. **Integrate and checkpoint.** Check protected inputs and rerun affected and cumulative regression tests against the integrated result. Audit stubs, disabled tests and safety assumptions. Track case IDs and skips. Use fresh hidden cases after revealing results. End the batch with evidence and a decision. Never keep expanding solely because tests are green.

## Verify and cut over

- **Verify** only once all planned units have passed. Compare the inventory with the live source to catch omissions. Rebuild from the pinned reference and exact integrated candidate. Run every required workload, build mode and platform from scratch. Audit test edits, skips, open defects, operational goals and drift. A partial pass cannot authorize cutover. Reopen work when the evidence identifies a broken rule or unit.
- **Cutover** requires current full verification. Match the recorded candidate, reference and verification inputs to the actual artifacts. If they changed, reverify first. Write `CUTOVER.md` with the exact artifacts, staged rollout, canary workload, monitoring, decision owners, stop thresholds, rollback commands, data compatibility and a safe rehearsal. Flag any untested recovery step. Keep the working original available.

## Decision

For implementation and verification, lead with **proceed**, **revise and repeat**, or **stop**. Proceed only when all required checks ran, the agreed goal and budget were met and no material risk or unexplained difference remains. Stop at the agreed ceiling or after two repair rounds without progress. Respect hard spend limits before incurring costs.

Report scope and revisions, reproduction commands, cases passed/failed/skipped, findings, repairs, remaining risks, time, worker usage, human effort and cost. Mark unavailable measurements explicitly. Include the state path and exact next invocation. Distinguish passing a batch from release readiness.

Based on [Jarred Sumner's Bun port](https://bun.com/blog/bun-in-rust), [the subsequent checker review](https://github.com/oven-sh/bun/pull/44361) and [Anthropic's generalized kit](https://github.com/anthropics/code-migration-kit-with-claude-code/tree/cf91c9d5068d9aaf95a36164169f08c3e636c909). The local checkpoint protocol and comparative pilot are adaptations.
