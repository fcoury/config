# Checkpoint protocol

Use one state directory per migration, normally `migration/` in the project. Keep the working implementation in the agreed checkout or trial workspace. Preserve unrelated directories, including existing database migrations. For a collision use a dedicated location and report it. The examples use fish, Python 3.9+ and the default user installation. Resolve the helper relative to the loaded skill for other installations.

## Read first

```fish
set helper ~/.codex/skills/migration/scripts/progress.py
env -u NO_COLOR python3 "$helper" status
```

Use `--dir PATH` before the subcommand for another directory. On a fresh pilot with no checkpoint, initialize once. In other modes, a missing or unreadable checkpoint calls for recovery from durable evidence. Never initialize over existing work. Inspect any repository scripts before running them.

| Record | What to keep |
|---|---|
| `PLAN.md` | Goal, scope, source and target paths, candidate location, work breakdown, dependencies, success criteria, active run limits and recovery instructions |
| `PORTING.md` | Shared mappings, ownership and error semantics, forbidden shortcuts, examples, dated rule revisions |
| `DECISIONS.tsv` | Unit, symbol, source evidence, target rule and disposition |
| `PROGRESS.json` | Helper-owned plan, completed units, active run, decisions with evidence hashes and verified candidate |
| `PARITY.md` | Reference, case inventory, runner commands, equality rules, approved exceptions, performance budgets and build matrix |
| `FINDINGS.md` | Reproducer, outcomes, reviewer verdicts, corrections, affected units, open risks and follow-up |
| `scripts/` | Project-specific, reproducible checks and adapters without credentials or live side effects |
| `runs/<id>.md` | In-progress log, then immutable decision evidence. Include paths, hashes, completed steps, pending work, actual commands, test counts and consumed budget. |

## Initialize and run

Create a JSON manifest in scratch space. Use a source revision or content digest and describe the target. List the full agreed scope in scheduling order. Each unit maps to the other units it needs. Combine dependency cycles into one jointly reviewed unit or resolve the shared boundary before starting. Include the pilot's prerequisites in the pilot.

```json
{
  "source": "tool@b4d31a2",
  "target": "Rust CLI",
  "units": {
    "lexer": [],
    "diagnostics": ["lexer"],
    "binding": ["lexer"],
    "format": ["diagnostics"],
    "evaluator": ["binding"],
    "cli": ["format", "evaluator"]
  },
  "pilot": ["lexer", "diagnostics", "binding"]
}
```

```fish
env -u NO_COLOR python3 "$helper" init < /path/to/manifest.json
env -u NO_COLOR python3 "$helper" start pilot --minutes 30
```

Fill in the records above. Copy the returned active ID and scope to the run notes. Record the time, worker and repair limits before work starts. Replace example limits with the agreed values. Use one writer. Never have workers update the log concurrently. A run remains active across sessions until it is finished or invalidated.

```fish
env -u NO_COLOR python3 "$helper" finish 1 pass --candidate 58c4b0e --report runs/1.md
env -u NO_COLOR python3 "$helper" start expand --batch-size 20 --minutes 60
```

These are separate operations. Only start expansion when the user has requested it. Replace example IDs and hashes with actual values. For uncommitted outputs hash a deterministic manifest of relevant paths and contents, excluding the log. Include the reference, rule and test hashes in the report. The helper records your decision and checks sequencing. It cannot judge results, run tests or identify source changes for you.

## Recover or change direction

- **Interrupted.** Read `active` and its notes. Reconcile files with recorded hashes. Continue that ID without calling `start` again. With `--minutes`, status reports `remaining_seconds` including time away. At zero, save the stop decision without starting more work. Otherwise check the recorded budget manually. If notes are missing, reconstruct only what evidence supports. A finished run has no active ID. Return its verdict and the next eligible command on a plain resume.
- **Failed.** Use `finish ID revise` or `finish ID stop` with a candidate identifier and saved report. Neither advances coverage. Keep existing patches and document the remaining work. A new run needs an explicit request for that mode.
- **Changed.** Before trusting a pass, inspect any changed reports and recover the originals or invalidate the affected units. For example, `python3 "$helper" invalidate format --reason "Escaping rule changed"` also reopens dependent units and clears verification. Invalidation interrupts an active batch. Preserve notes and unapplied patches first. Omitting units or invalidating a pilot unit reopens everything. Review live upstream changes alongside their tests. If the agreed inventory or baseline changes, preserve the prior history and create a revised plan in a separate directory. Reuse evidence only after rechecking it.
- **Earlier pilot without a ledger.** Recover the agreement, units, original and candidate from saved files. Initialize a fresh directory, rerun the pilot checks against the existing candidate, and record the actual outcome. Never infer a pass from a report title. If the original or proof is unavailable, identify what must be rebuilt.

## Final gate

Use `start verify` after coverage is complete. Save the full verification report with `finish ID pass --candidate HASH --report runs/ID.md` only when the exact candidate passed. Repeating verification clears the old verdict until the new run passes.

Before preparing cutover, recompute the candidate identity from the current files. Run `check-cutover --candidate HASH` with this fresh value. It requires no active run, intact reports and an exact match with `verified`. Independently compare the reference, rules, build and test inputs to the verification report. Record the plan in `CUTOVER.md`. No helper command changes production.
