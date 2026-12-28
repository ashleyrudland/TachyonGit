# Weekly activity across 20 GitHub projects

**2026-12-21 to 2026-12-27, inclusive** · Retrieved 2026-12-28 UTC

GitHub publishes [daily star counts](https://docs.github.com/en/rest/activity/starring) for all 20 projects. Weekly stars count stars created over the seven named days. They do not measure downloads, active developers or changes in total stars. [GitHub clone traffic](https://docs.github.com/en/rest/metrics/traffic#get-repository-clones) requires write access.

The table is sorted by weekly stars. The last column counts downloads of an associated npm package across all its versions. A dash means no package was selected.

| Project | Default branch | GitHub size (KiB) | Total stars | Weekly stars | npm downloads |
| --- | --- | ---: | ---: | ---: | ---: |
| [torvalds/linux](https://github.com/torvalds/linux) | `master` | 6,584,255 | 258,229 | 1,033 | — |
| [rust-lang/rust](https://github.com/rust-lang/rust) | `main` | 1,091,577 | 122,390 | 674 | — |
| [microsoft/vscode](https://github.com/microsoft/vscode) | `main` | 1,778,792 | 194,826 | 453 | — |
| [golang/go](https://github.com/golang/go) | `master` | 486,294 | 138,704 | 443 | — |
| [facebook/react](https://github.com/react/react) | `main` | 1,185,936 | 251,679 | 424 | [296,265,182](https://api.npmjs.org/downloads/point/2026-12-21:2026-12-27/react) |
| [nodejs/node](https://github.com/nodejs/node) | `main` | 1,731,758 | 122,783 | 336 | — |
| [python/cpython](https://github.com/python/cpython) | `main` | 915,597 | 77,017 | 310 | — |
| [vuejs/core](https://github.com/vuejs/core) | `main` | 53,030 | 55,577 | 308 | [26,942,834](https://api.npmjs.org/downloads/point/2026-12-21:2026-12-27/vue) |
| [oven-sh/bun](https://github.com/oven-sh/bun) | `main` | 2,137,802 | 97,624 | 293 | [6,993,695](https://api.npmjs.org/downloads/point/2026-12-21:2026-12-27/bun) |
| [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes) | `master` | 1,573,392 | 127,986 | 291 | — |
| [redis/redis](https://github.com/redis/redis) | `unstable` | 224,420 | 78,175 | 255 | — |
| [microsoft/TypeScript](https://github.com/microsoft/TypeScript) | `main` | 2,941,037 | 112,251 | 208 | [480,911,911](https://api.npmjs.org/downloads/point/2026-12-21:2026-12-27/typescript) |
| [git/git](https://github.com/git/git) | `master` | 330,248 | 65,002 | 190 | — |
| [nginx/nginx](https://github.com/nginx/nginx) | `master` | 77,182 | 34,728 | 165 | — |
| [llvm/llvm-project](https://github.com/llvm/llvm-project) | `main` | 4,688,677 | 42,022 | 131 | — |
| [denoland/deno](https://github.com/denoland/deno) | `main` | 260,411 | 109,134 | 123 | [1,007,791](https://api.npmjs.org/downloads/point/2026-12-21:2026-12-27/deno) |
| [chromium/chromium](https://github.com/chromium/chromium) | `main` | 69,807,040 | 25,690 | 76 | — |
| [curl/curl](https://github.com/curl/curl) | `master` | 156,232 | 43,915 | 70 | — |
| [Homebrew/brew](https://github.com/Homebrew/brew) | `main` | 140,756 | 50,659 | 61 | — |
| [ruby/ruby](https://github.com/ruby/ruby) | `master` | 435,463 | 23,957 | 56 | — |

GitHub’s [repository metadata](https://docs.github.com/en/graphql/reference/repos) reports storage on GitHub via `diskUsage`. Actual clone transfers and checkout sizes can differ. The requested name `facebook/react` resolves to `react/react`.

## npm package coverage

The [npm download API](https://github.com/npm/registry/blob/main/docs/download-counts.md) defines last week as its last seven available days. GitHub’s daily buckets can differ from UTC. The two sources cover the same named dates and may have slightly different cutoffs. Automation and repeat installations can contribute to downloads. Bun and Deno also have distribution channels outside npm.

Each npm registry record links to the corresponding project. The version and publication date below describe the registry search result at collection time. Weekly counts include other versions too.

| Package | Registry version | Published (UTC) | Weekly downloads |
| --- | --- | --- | ---: |
| [react](https://www.npmjs.com/package/react) | 19.3.1 | 2026-10-14 | 296,265,182 |
| [vue](https://www.npmjs.com/package/vue) | 3.5.48 | 2026-12-18 | 26,942,834 |
| [bun](https://www.npmjs.com/package/bun) | 1.5.0 | 2026-12-18 | 6,993,695 |
| [typescript](https://www.npmjs.com/package/typescript) | 7.1.2 | 2026-12-17 | 480,911,911 |
| [deno](https://www.npmjs.com/package/deno) | 2.9.10 | 2026-12-22 | 1,007,791 |

Run `python3 benchmarks/popularity.py` with an authenticated GitHub CLI and curl to refresh the [public data](popularity-results.json) and this report. The collector requests aggregates and performs no Git clones.
