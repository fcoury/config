# Checks

## Recordings

A recording is one scenario as data: the start (files, config, size, time, random seed), every input, and after each input everything a user or caller could observe. Both versions replay it.

- **Get scenarios from the old tests.** Find the few functions through which they drive the program, and record there. That can turn hundreds of tests into recordings at once.
- **Record a patched copy** of the old program, never the original repository.
- **Prove the recordings.** The old program replays each one twice with the same result. One made wrong on purpose has to fail. Drop or fix whatever isn't stable, such as times, temporary paths and generated names.
- **Keep private data out,** including paths with user names.
- **Label each one** with the features it uses, so every phase knows which must pass and which are still waiting.
- **Measure coverage.** Add scenarios for code that no recording reaches, before its area gets ported. Bugs of other migrations hid where the tests were thin.
- **Real use beats tests.** If real inputs or production traffic exist and may be used, compare on those too.

## Other comparisons

- **Libraries side by side:** the same generated inputs for the old and new one. For small domains, try every value. Each difference becomes a saved test.
- **An outside reference:** if the old program imitates another one, compare with that too.
- **The whole program:** run both the way a user does, and compare what they show, write and send.
- **Fault injection** where data can be lost: kill the program at random moments, fill the disk, cut the connection, damage a file. Also test a recovery that fails.
- **Old data:** files, sessions and settings of the old program open in the new one.

## Test the tests

- Break the new code on purpose in several ways and see whether the checks notice.
- Compare the number of tests that ran, not only the exit status.
- Read what the linter and test runner print. Some exit with 0 despite findings.
- Run them in debug and release builds.

## Speed

Measure the old program first, on the same machine. Put a number in the task, such as "at most 1.2 times the old time for a 2 MB file", along with how to measure it. Time old and new in turns, because other work on the computer changes the result. Measure core structures before anything depends on them.

## Limits

Generated input finds endless loops and runaway memory, also in the test tools themselves.

- Run each random case, or a small batch, in a process of its own with a time limit, so a bad one is named and dropped.
- Limit memory for the whole process tree, for example with a container, `systemd-run --scope -p MemoryMax=4G`, or a small wrapper that adds up the processes' memory. `ulimit -v` isn't reliable on macOS.
- A program that allocates very fast needs a limit inside as well, checked by its allocator.
- Try each limit on purpose before the first full run, and check that nothing keeps running afterwards.
