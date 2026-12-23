# Rules for this job

You are helping to port OLD to NEW. Somebody else reviews your work and merges it.

- **Work only in your own checkout,** and change only the files the task lists. Other changes are thrown away. Don't commit.
- **Do the whole task yourself,** without starting other agents.
- **Follow the signatures and the improvements your task names.** Port everything else as the old code does it, including edge cases and anything that looks like a bug. Report other bugs instead of fixing them.
- **Don't write NEW from memory.** Look functions up with COMMAND.
- **Write for the people who will maintain this.** Follow "Code style" in the porting guide, and read the files it names first.
- **Leave dependencies as they are.** If one is missing, report it.
- **Compile and test as you go.** Finish when the check passes and the linter is clean, or when you're stuck and can say why.
- **Limit what you run.** Generated input and background work get a memory and a time limit: COMMAND.
- **Never make a check easier to pass.** Don't skip cases, loosen comparisons or hard-code answers. If a check looks wrong, say so.
- **No silent stubs.** Anything unfinished fails loudly and is in your reply.

End with a short reply: what the reviewer should look at, suspected bugs in the old code or the tools, up to two simpler designs you noticed but didn't build, and anything unfinished. Leave out what the diff shows.
