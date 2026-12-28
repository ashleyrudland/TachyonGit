# How soon can you edit a fresh GitHub clone?

Apple M2 Pro · 32 GiB · macOS 27.0.1 · Apple Git 2.54.0 · Updated 2026-12-28 22:17:05 UTC

Editable files were verified for **20 of 20** projects. **8 of 20** projects have matched, verified timings. The median ratio of stock full-clone time to files-ready time was **22.51×**. The largest ratio was **87.13×** for redis/redis. **0** reached 100×.

[Interactive comparison](large.html) · [Weekly activity and package downloads](POPULARITY.md) · [Trial data](large-results.json)

## Current files versus full history

The stock column times a complete Git clone. The files column ends when the entire default checkout and index are usable. It defers earlier history. Both use `git clone URL repo` in fresh directories. Ratios compare those two different milestones. A dash means no verified measurement for that cell.

| Project | Weekly stars | Tracked paths | Stock full clone | Files ready | Earlier access | Check |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| [torvalds/linux](https://github.com/torvalds/linux) | 1,033 | 98,444 | ≥ 1,080.38 s | 2m 04s | — | STOPPED · lower bound |
| [rust-lang/rust](https://github.com/rust-lang/rust) | 674 | 65,761 | — | 19.39 s | — | Stock not run |
| [microsoft/vscode](https://github.com/microsoft/vscode) | 453 | 21,772 | — | 24.98 s | — | Stock not run |
| [golang/go](https://github.com/golang/go) | 443 | 16,825 | 2m 05s | 11.03 s | 11.34× | Verified · earlier series |
| [react/react](https://github.com/react/react) | 424 | 7,353 | — | 17.63 s | — | Stock not run |
| [nodejs/node](https://github.com/nodejs/node) | 336 | 58,413 | — | 33.36 s | — | Stock not run |
| [python/cpython](https://github.com/python/cpython) | 310 | 5,779 | — | 8.37 s | — | Stock not run |
| [vuejs/core](https://github.com/vuejs/core) | 308 | 710 | 9.86 s | 1.97 s | 5.00× | Verified |
| [oven-sh/bun](https://github.com/oven-sh/bun) | 293 | 105,290 | — | 36.90 s | — | Stock not run |
| [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes) | 291 | 32,133 | — | 15.99 s | — | Stock not run |
| [redis/redis](https://github.com/redis/redis) | 255 | 1,963 | 2m 50s | 1.96 s | 87.13× | Verified |
| [microsoft/TypeScript](https://github.com/microsoft/TypeScript) | 208 | 70,189 | — | 23.38 s | — | Stock not run |
| [git/git](https://github.com/git/git) | 190 | 4,882 | 1m 26s | 3.50 s | 24.49× | Verified · earlier series |
| [nginx/nginx](https://github.com/nginx/nginx) | 165 | 544 | 45.74 s | 1.59 s | 28.73× | Verified |
| [llvm/llvm-project](https://github.com/llvm/llvm-project) | 131 | 196,237 | — | 1m 14s | — | Stock not run |
| [denoland/deno](https://github.com/denoland/deno) | 123 | 15,003 | 2m 57s | 8.64 s | 20.53× | Verified |
| [chromium/chromium](https://github.com/chromium/chromium) | 76 | 526,662 | ≥ 976.96 s | 5m 22s | — | STOPPED · lower bound |
| [curl/curl](https://github.com/curl/curl) | 70 | 4,900 | 30.87 s | 2.76 s | 11.17× | Verified · earlier series |
| [Homebrew/brew](https://github.com/Homebrew/brew) | 61 | 3,959 | 1m 21s | 3.08 s | 26.21× | Verified |
| [ruby/ruby](https://github.com/ruby/ruby) | 56 | 12,134 | 413.686 s (unverified) | 5.17 s | — | Stock fsck interrupted |

Linux and Chromium stopped before the stock clone finished. Their last observed elapsed times are lower bounds. Ruby’s stock clone returned successfully, but the independent `git fsck` was interrupted. None of these three observations enters a ratio or the median. The other missing stock trials were not run.

## Background completion

Git, Go and curl use the same background-worker trials shown above. The other projects use separate worker trials. The full time includes the initial checkout. A ratio below 1 means the worker took longer to finish than ordinary Git. No worker time was inferred from the other trials.

| Project | Stock full | Worker files ready | Worker full | Full speedup |
| --- | ---: | ---: | ---: | ---: |
| golang/go | 2m 05s | 11.03 s | 1m 27s | 1.44× |
| vuejs/core | 9.86 s | 4.71 s | 25.04 s | 0.39× |
| redis/redis | 2m 50s | 6.70 s | 1m 13s | 2.33× |
| git/git | 1m 26s | 3.50 s | 45.97 s | 1.87× |
| nginx/nginx | 45.74 s | 1.86 s | 17.48 s | 2.62× |
| denoland/deno | 2m 57s | 19.25 s | 3m 02s | 0.98× |
| curl/curl | 30.87 s | 2.76 s | 26.48 s | 1.17× |
| Homebrew/brew | 1m 21s | 3.64 s | 41.00 s | 1.97× |

## How to read the timings

- This is a selected set of 20 recognizable projects, ordered by public weekly stars for 2026-12-21 to 2026-12-27. GitHub restricts [clone traffic](https://docs.github.com/en/rest/metrics/traffic#get-repository-clones) to authorized accounts. The [five npm counts](POPULARITY.md) measure package downloads. Neither measure counts clones.
- The 17 new trials used a temporary case-sensitive APFS volume, so case-distinct filenames can coexist. The files-only trial used the eight-connection limit and delayed history on demand. Git, Go and curl use our [earlier trials](FULL.md) on standard APFS, where the prompt returned with a background worker already running.
- Each cell represents one live trial. Queues overlapped on the same Mac and shared bandwidth. Server load, network conditions, validation and local builds varied. These exploratory timings have no confidence intervals. A large ratio is a reason to repeat an isolated pair before making a general performance claim.
- Every result is a fresh clone without a local mirror or shared Git object store. Independent Git verification disables lazy fetching and network protocols. It checks a clean worktree, index, HEAD tree and full object integrity within the requested history. A shallow snapshot has one reachable commit. A full clone must have neither a shallow boundary nor promisor packs or alternates.
- Ratios require matching commit, tree, index digest, tracked count, origin, local branch and upstream. A moving default branch can invalidate a pair. Completed worker runs also match all reachable object IDs and refs. Validation and cleanup are outside clone timing. The worker total includes status and the first history command.
- Tracked paths include gitlinks. A plain clone does not recursively download submodules, third-party dependency trees or build products. Pack sizes in the data are on-disk bytes, not GitHub storage estimates or HTTP traffic.

[Reproduction instructions](../GUIDE.md#large-repository-comparison) · [Earlier full-clone timings and raw data](FULL.md)
