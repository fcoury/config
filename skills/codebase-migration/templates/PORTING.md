# Porting guide

Every worker gets this file, so keep it short and current.

## Code style

People will read, review and maintain this code. PILOT_FOLDER sets the standard.

- **One topic per file.** Its first comment says what it holds and which old file it comes from. Split it before 500 lines.
- **Small functions.** One job, about 40 lines. Split a longer old function into named steps, in the same order.
- **Clear names.** Keep the old names. New helpers get full words.
- **Top to bottom.** Types, then public functions, then the private helpers they use, as in FILE.
- **Clear boundaries.** Fields are private unless callers need them, and limits have a name and a comment, as in FILE.
- **Comments say why,** or state a rule that the code relies on, as in FILE. They don't narrate.
- **Plain over clever.** No dead code, commented-out code or unused options.
- **The language's own style.** Its formatter and linter have no complaints.

Splitting big files and functions is expected, as long as the behavior stays the same.

## How old patterns look in NEW

The examples compile with VERSION. Add a pattern when it comes up a second time.

**Code that isn't ported yet** stops the program and names its place in the old code:

## Look-alikes

These compile, but behave differently from the old code they resemble. Check at least: overflow, integer division, rounding, copying or sharing, order of maps, sorting equal items, text positions, Unicode versions, regular expressions, printing of values, time zones, clean-up after a crash, and evaluation order.

## Packages and tests
