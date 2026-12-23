---
name: codebase-migration
description: Plan and run the migration of a codebase with agents doing most of the work - porting it to another language, moving it to another framework or runtime, or replacing a core library. Use it when the user wants to migrate, port, rewrite or convert a project or a large part of one, asks for a migration strategy or plan, or continues a migration that already has a PLAN.md. Not for routine version upgrades.
---

# Codebase migration

**Strategy: build a small working version first, porting the modules it needs from the bottom up. Then add the rest feature by feature. Accept each piece only when it matches recordings of the old program.**

Translating is the fast part. Knowing that the result is right is the slow part, so most of the care goes into checks, small pieces and review.

## Where to start

If the project has its own migration skill or rules, they win over this one.

- **No `PLAN.md`:** research and plan first, with [references/planning.md](references/planning.md). Port nothing until the user approves the plan.
- **A draft plan:** settle its open questions and get it approved.
- **An approved plan:** go on with its first unfinished step.
- **A small migration** (one area, a few thousand lines): skip the plan file. Agree on the scope, then follow "One area at a time".

## Roles

| Role | Does |
|---|---|
| Orchestrator | Plans, builds the checks, writes tasks, reviews, merges, talks to the user |
| Worker | Does tasks that a check can prove |
| Senior worker | Does work that no check can prove or where a mistake is expensive: signatures, core data structures, saving and recovery, concurrency, memory shared with foreign code. Also what a worker failed twice. |
| Reviewer | Compares old and new code without seeing the author's reasoning |

Ask the user which models, tools and limits fill these roles, and write the answer in `PLAN.md`. One agent can fill several, but nobody reviews their own work: use a fresh session that gets the code and not the conversation.

## Rules

1. **The old program decides what's correct,** or a reference that it follows itself. Pin its commit, and the versions of the new language and tools.
2. **The check comes before the code.** Commit an area's recordings and tests before anyone ports it.
3. **Never weaken a check.** Changing a recording, a tolerance or a skip list takes the user's approval and a commit of its own.
4. **Translate, don't improvise.** Keep names and the order of operations, so both versions can be compared. Improve the design only where the plan says so, with a check for each improvement.
5. **Port bugs as they are, and write them down.** Fixing while translating hides mistakes.
6. **Unfinished code fails loudly.** It stops the program and names its place in the old code. No silent stubs.
7. **People will maintain this.** Hold the code to the style in `PORTING.md`, and send back what reads badly even when it passes.
8. **Turn repeated mistakes into rules.** The second time, add a line to `PORTING.md`, or better, a check.
9. **Keep parallel workers apart.** Each gets its own checkout and files. No shared `git stash` or `git reset`.
10. **Limit what you run.** Random or generated input and background work get a memory limit and a time limit that cover child processes too.

## Phases

| Phase | Ends with |
|---|---|
| 0. Groundwork | Recordings that the old program replays exactly, its speed measured, the workspace, the first porting rules, and a tested way to hand out tasks |
| 1. Pilot | One small area with clear edges and a strong check, finished to the final standard. Give some of its tasks to every worker model to compare them. **Stop for the user's OK.** |
| 2. Foundation | Missing libraries and core data structures, each tested and timed against what it replaces |
| 3. First working version | The smallest version someone could use. Split it into steps with a check each. **Stop after the first step that uses planned improvements,** because the pilot tested none. |
| 4 and up. Features | One group of features at a time, each useful by itself |
| Last. Release | Nothing unfinished left, all checks and speed limits pass on every platform, old data still opens, and the user has worked with it |

After every phase, show the results, what changed in the old program since the pin, and the updated forecast.

## One area at a time

1. **Record** what the old program does there. See [references/checks.md](references/checks.md).
2. **Signatures.** A senior worker writes the types and function signatures with loud placeholders as bodies. This settles who owns what, so review it line by line.
3. **Tests.** Translate the old tests. They compile and fail.
4. **Code.** Workers fill in the bodies, up to about 450 old lines per task. See [references/delegation.md](references/delegation.md).
5. **Review** for differences in behavior and for style.
6. **Merge** and run everything again. The number of passing checks never goes down.
7. **Learn.** Update `PORTING.md`, `BUGS.md`, `IDEAS.md` and the job log.

An area is done when its recordings pass in both versions, tests and linter are clean, it meets its speed limits, and `PLAN.md` lists every difference that remains.

## Project files

| File | Holds |
|---|---|
| `RESEARCH.md` | Measurements and findings, each marked as checked or not |
| `PLAN.md` | The approved plan: decisions, pins, phases, which new files each old file becomes, remaining differences ([template](templates/PLAN.md)) |
| `PORTING.md` | Code style with example files, how old patterns look in the new language, look-alikes ([template](templates/PORTING.md)) |
| `BUGS.md` | Every bug found, in the old program, its libraries or the new tools: place, effect, shortest test, confirmed or suspected, and what the port does. Bugs that can lose data, hang or crash go on top, and the user hears about them right away. |
| `IDEAS.md` | Simpler designs found along the way: place, today, simpler, saves, could break, effort. None gets built without the user's OK. |
| `AGENTS.md` | Project rules for every session: these files, the allowed sources, the commands. If Claude Code is used, a `CLAUDE.md` with the line `@AGENTS.md` loads it too. |

When a decision changes, update every file that states it in the same commit, including the workers' rules.

## Ask the user first

- Before porting starts, and at the stops above
- To change a check, a pin, the scope or the plan, or to build an idea
- To push, publish, open an issue, or change the old repository
- When a speed or quality limit is missed by something that other work will build on

When working unattended, write such questions in `QUESTIONS.md` with a recommendation, and go on with work that doesn't depend on the answer.

## Look up the rest

- Researching, choosing the architecture, or writing the plan → [references/planning.md](references/planning.md)
- Recordings, comparisons, speed, crashes, limits → [references/checks.md](references/checks.md)
- Tasks, choosing a worker, parallel work, review, forecast → [references/delegation.md](references/delegation.md)
- The user asks why, or wants another strategy → [references/evidence.md](references/evidence.md)
