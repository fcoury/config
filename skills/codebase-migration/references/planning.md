# Research and plan

## 1. Measure

Use scripts, not impressions, and write the results in `RESEARCH.md`:

- **Size:** lines per module without tests, the biggest files, functions and types.
- **Structure:** which modules import which, and the call graph across them. Look for cycles, and for basics that sit inside big files.
- **Tests:** how many there are, what they drive, and which code none of them reaches.
- **Contracts:** file formats, config, protocols, plugin interfaces, command lines, exit codes.
- **Dependencies:** for each one, whether the new side has an equivalent, what differs, and how much of it the program uses.
- **Hard patterns:** count what the new language lacks or does differently, such as async, shared ownership, trait objects, exceptions or reflection.
- **Speed of change:** commits and lines per month in the old repository, by area.
- **Target:** maturity, platforms, build time at the final size, open bugs that matter.

**Probe the risky parts.** Write a tiny program for each assumption that the plan rests on, such as calling C, crash behavior, waiting for several things at once, or the speed of a core structure. Keep the probes.

## 2. Ask

Only the user can answer these. Ask them together, with a recommendation for each:

- Why migrate, and what has to be better afterwards?
- What does the first release include, and what can wait or go?
- Which platforms?
- Does work on the old program go on meanwhile?
- May the design improve, or should it only be translated?
- Which behavior must never break, such as unsaved work, old files or plugins?
- Who does the work, which models, and what may it cost?
- Which sources are off limits?

## 3. Choose the shape

| | In place, piece by piece | A separate program |
|---|---|---|
| Fits when | Old and new can run in one build, and calls between them are cheap | Crossing between them is slow, awkward or needs much throwaway glue |
| Order | Leaves first, so the main branch always ships | Foundation from the bottom up, then features |
| Watch out for | Glue that stays forever | A long time without users. End every phase with something useful. |

**Modules** for the foundation, because their edges are clear and they can be checked alone. **Features** once everything meets in one place, such as an editor, a request handler or a main loop. **Functions** only as the size of a worker's task.

## 4. Design the new structure

- **Layers become packages,** if the language can enforce it. Each uses only the ones below it. Check the order against every real import.
- **Every old function gets one new home.** Make the map with a script and let the script prove that nothing is missing or listed twice. Small files keep their names. Split big ones by topic, and give each part its own types and boundaries.
- **Group big state** by topic, so that a function takes only what it needs.
- **Move basics down.** If early code needs a helper from a later phase, port the helper early. If it needs a feature, leave a loud placeholder and switch the feature off in one visible list.
- **Decide the patterns once.** For each hard pattern, choose the replacement, try it in a probe, and put it in `PORTING.md`.
- **Missing libraries** become packages of their own, with tests, a README and the licences of the code they come from. Port only what the program uses.
- **Crashes and data.** If the new runtime fails differently, plan how unsaved work survives. Recovery needs a way out when it fails itself. Clean-up must never delete something still in use.

### Improvements

If the user allows them, look for them now, area by area, and not while translating:

- For each one: what's complicated today (file and line), the new design, what must stay the same, what users could notice, its phase, and its own check.
- A senior worker writes its signatures before the area gets ported.
- If it fails its checks twice, port that part as it is.
- Leave the pilot without any, so that it shows how well plain translation works.
- List known bugs that a new design removes, with a script that shows them in the old program.

## 5. Write the plan

Start from [the template](../templates/PLAN.md). Check that:

- the phases' sizes add up to the total, and each phase has "done when", a speed limit and "if we stop here"
- the pilot is small, has a strong check, and touches little else
- the pin only moves at planned points, for everything at once
- every risk has something that detects it
- it says what approval allows and what still needs a question

Then let a fresh session review it with only the plan and the code. Ask for wrong numbers, contradictions with other project files, missing failure cases, and claims it can't confirm. Fix those before you ask for approval.
