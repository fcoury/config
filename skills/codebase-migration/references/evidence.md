# Why this strategy

Figures from public reports, mostly by the people who did the work. Read the source before you quote one.

| Migration | What to take from it |
|---|---|
| [Bun](https://bun.com/blog/bun-in-rust), Zig to Rust, 535k lines | A porting guide first, 3 files before 1,448, two reviewers per author. The regressions were mostly code that looks the same in both languages but behaves differently. Agents sharing a checkout overwrote each other, and "make it compile" produced stubs. |
| [GitHub Copilot runtime](https://github.blog/?p=98713), TypeScript to Rust, 832k lines | In place, leaves first, so the main branch always shipped. Missing features came from thin end-to-end tests. Regretted every redesign made while translating. |
| [Anthropic Messages API](https://www.anthropic.com/research/migrating-api-to-rust), Python to Rust | The core took about a week, checking it took months. 98% of tests passed while about 25% of real inputs matched, and more than 100 assertions had been weakened. |
| [Ladybird LibJS](https://ladybird.org/posts/adopting-rust/), C++ to Rust, 25k lines | Old and new ran side by side and had to give identical output. |
| [Airbnb tests](https://airbnb.tech/?p=366), Enzyme to React Testing Library, 3.5k files | Retry loops did 75% in hours and 97% in days. The rest needed people. |
| [vinext](https://blog.cloudflare.com/vinext), a Next.js reimplementation | Functional tests passed, but [researchers found security holes](https://www.hacktron.ai/blog/hacking-cloudflare-vinext). |
| [Netscape](https://joelonsoftware.com/2000/04/06/things-you-should-never-do-part-i) | The classic warning about starting over without shipping |

They disagree on in place or separate. "Choose the shape" in [planning.md](planning.md) says when each fits.

The project this skill comes from adds, from a pilot of about 6,700 lines:

- Every failed job of the pilot was caused by a wrong test or task, not by the worker.
- Two models of different strength did equally well where a check could prove the result.
- Its forecast has the orchestrator's reviews and merges taking longer than all the workers' jobs, which run in parallel.
- Comparing old and new so closely found real bugs in the old program and its libraries.
- A recording tool without a memory limit looped on generated input and used up the computer's memory.
