# Slack PR review watcher

The watcher reviews requests in `#codex-pr-review` that directly tag `@felipe.coury`. It uses the Slack connection in the signed-in Codex CLI, GitHub access through `gh`, and the existing tmux installation.

The watcher checks the Slack request at intake and again before creating drafts. A checkmark from anyone closes the request. Eyes and thumbs-up let the review continue.

## Run and inspect

On this Mac the scripts directory is on the Fish path.

```fish
pr-review-watch preview
tmux -L pr-review-watch new-session -d -s pr-review-watch -n watcher pr-review-watch run
pr-review-watch status
tmux -L pr-review-watch attach -t pr-review-watch
```

Preview checks live eligibility without starting workers, commenting, or sending a DM. The first live poll covers the preceding 48 hours. Later polls resume from the last successful scan. Detach with the tmux prefix followed by `d`. The watcher runs while the Mac is awake. After a reboot, repeat the start command.

Stop the controller with `tmux -L pr-review-watch send-keys -t pr-review-watch:watcher C-c`. In-flight workers can finish independently. Starting the controller again resumes from SQLite and the saved worker results. Only one controller can use a state directory at a time.

## Results

Eligible PRs run one at a time. The two Codex workers inspect separate checkouts of the same commit. The watcher saves inline drafts in your pending GitHub review and verifies their pending state. It reuses your existing pending review at the same commit. Only you submit the review in **Files changed → Review changes**. Smoke failures with a verified diff line become inline drafts. The inbox shows reported smoke failures and setup blockers.

In Review Inbox, **Add all as inline drafts** saves local findings and smoke failures with a matching diff line to your pending GitHub review. You can edit and submit them later. The PR stays in Inbox with its review data. The Slack and cleanup checkboxes apply when you finish the review.

The watcher posts completed runs to its SQLite inbox on `oai`. Review Inbox on your Mac syncs over your existing SSH alias every 30 seconds and on wake. Closing the window leaves the menu bar app running. Click a notification to open its review. Use **Review Inbox → Send Test Notification** to check macOS delivery and **Open at Login** to start the app after signing in. The first sync imports the existing backlog quietly.

**Open in Codex** opens Terminal and attaches over SSH to a read-only Codex session in the reviewed checkout. Choose **Open restricted** if Codex asks about folder access. The session loads the findings, smoke reports and available sanitized evidence from that attempt. Opening the same attempt again attaches to the live session. **Remove review data** closes it and removes its local history along with the checkout and reports.

Use **Open PR by URL** to find an existing review or queue an on-demand review. The same workers run in the same queue. On-demand reviews have no Slack request or reaction.

**Processed** lists archived requests newest first. Filter by **Reviewed** or **Ignored**. **Mark as ignored** archives a finished request after removing its remote review data and sessions. It keeps the inbox summary and links. It leaves the PR and Slack request alone. **Move to Inbox** reopens the entry. **Mark reviewed** records a review, and **Notify on Slack** adds your ✅ once all PRs in a shared request have been reviewed. **Remove review data** shows the estimated size and asks before closing the run’s tmux sessions and removing its worktrees, logs, and evidence, even when a file is open. The inbox keeps the summary and links. **Delete review** also removes the inbox entry.

State defaults to `~/.local/state/pr-review-watch` or `$XDG_STATE_HOME/pr-review-watch`. On the watcher host, run `pr-review-inbox list` for JSON, `pr-review-inbox post JOB_ID` to deliver one finished job idempotently, or `pr-review-inbox sync` to import historical runs. To also send a Slack DM to yourself, start the watcher with `run --slack-alerts`.

Build the native app from `review-inbox/` with `./build.sh`. Copy `build/Review Inbox.app` into `~/Applications` and open it. The app uses `ssh oai` to run `~/code/config/scripts/pr-review-inbox`; verify that alias can log in noninteractively. Cached summaries live in `~/Library/Application Support/Review Inbox/inbox.json`.

Run the regression tests from the config repository with `/usr/bin/python3 -B -m unittest discover -s scripts -p 'test_pr_review*.py'`. They use fixtures and local processes.
