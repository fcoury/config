# Handing out work

## A task

Use [the task template](../templates/task.md) and give every worker [the rules](../templates/worker-rules.md) and `PORTING.md`. A good task:

- covers one module or one group of functions, up to about 450 old lines
- names the old lines, the files it may write, and the exact check
- has a check that fails now, passes afterwards, and only needs code that's merged or part of the task
- includes nothing the worker has to guess: dependencies are locked, signatures are final, improvements are named or ruled out

If the check can only compile the code so far, say so, and say what will test it later.

## Around the worker

Use a small script rather than doing this by hand, so that every job runs the same way:

1. Give the worker a checkout of its own, from the last commit.
2. Take back only the files that the task lists. Tests, recordings and project rules stay as they were.
3. Run the check and the linter yourself. The worker's word isn't enough.
4. If they fail, send the output back once. After that, it's the orchestrator's turn.
5. Commit to a branch for this job, and log the model, effort, kind of task, attempts, time and tokens.

Run jobs in parallel when they write different files. Merge in small batches, and run the full checks after each.

**When a task fails, suspect the task first.** Read the check and the description before you retry or blame the worker. A test with a mistake, or one that needs code from another task, looks like a bad worker. If two workers fail in the same way, it's almost certainly the task.

## Choosing a worker

- Start with the cheapest worker that a check can hold to account.
- Give the senior worker the first task of each new kind. Its pattern goes into `PORTING.md`, and workers do the rest.
- In the pilot, give the same tasks to each model. Compare first-try success, review findings, time and tokens, and write the result in `PLAN.md`.
- Update the split when the log disagrees with it.

## Review

The reviewer gets the old code, the new code, the check and the task's improvements, but not the author's notes. Ask for differences in behavior first: order of effects, edge cases, errors, overflow, ownership, and things that look the same in both languages but aren't. Then style, compared with the example files that `PORTING.md` names.

A passing check isn't a review. Read the diff yourself before you merge.

**Read every reply for bugs and ideas,** also from versions you don't merge, before you delete anything. Try to confirm each bug with a small test. Put bugs in `BUGS.md` and good ideas in `IDEAS.md`. At each stop, show the user the best three to five ideas: now, later or not at all.

## Forecast

After the pilot, forecast time and tokens from the log, as a range, and update it after each phase. Count the orchestrator too. Reviewing and merging usually take longer than writing the code. Leave out what you can't know, such as the user's limits, and say so.

## Leaving it running

Before the user leaves, one job has gone all the way from task to merge, the limits are tested, and the computer won't sleep. Agree on what may happen without them, and where it stops. Keep `STATUS.md` current: done, next, blocked. Suggest a private backup if the work exists on one computer only, and scan for credentials before every push.
