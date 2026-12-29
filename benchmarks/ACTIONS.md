# GitHub Actions checkout comparison

[v0.2.0 benchmark](https://github.com/ashleyrudland/TachyonGit/actions/runs/52492424282) · [Verified pairs](actions-results.json) · [Reproduce](../GUIDE.md#github-actions)

**40 of 40 pairs verified** across 20 of 20 projects on `ubuntu-24.04` x64.

## Measured checkout time

Each pair compares `actions/checkout` v7.0.1 with the TachyonGit action from the v0.2.0 tag on one fresh hosted runner. Both request the same pinned commit at depth 1, in a fresh directory, with credential persistence disabled. Full history transfer is outside this CI checkout benchmark.

| Across verified pairs | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Sum of checkout times | 766.378 s | 399.534 s |
| Median checkout | 6.656 s | 3.582 s |

TachyonGit took **366.84 seconds less** across these trials (**47.9% less time**, 1.92× overall). The median paired speedup was **1.57×** and the geometric mean was **1.47×**.

**32 faster · 8 slower · 0 tied.** All 40 TachyonGit checkouts used the native fetch. Stock ran first in 20 pairs.

Chromium, LLVM and Linux accounted for **267.57 seconds** of the saving (73%). CPython had the highest ratio of median times at **2.43×**. On three small checkouts, Vue, nginx and Homebrew, TachyonGit took 0.31–0.46 seconds longer at the median.

## Comparison with the previous run

| Release | Faster pairs | Median paired speedup | Checkout v7 total | TachyonGit total | Time saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| [v0.1.0](https://github.com/ashleyrudland/TachyonGit/blob/48520349893e9c2b8cefe9445646427488a0d953/benchmarks/ACTIONS.md) | 29/40 | 1.64× | 758.31s | 582.75s | 23.2% |
| [v0.2.0](https://github.com/ashleyrudland/TachyonGit/actions/runs/52492424282) | 32/40 | 1.57× | 766.38s | 399.53s | 47.9% |

The median paired speedup fell slightly. The total time saved rose because large checkouts carry more weight in the sum. LLVM took 30.21s and 226.99s with v0.1.0, then 30.76s and 36.61s with v0.2.0. The two runs used different runners, and 12 of the 20 upstream commits changed between releases. These runs cannot isolate the effect of changing versions.

## How the comparison works

Both actions produced clean shallow checkouts at the requested commit, with identical tree IDs, index digests and file counts. All 80 passed `git fsck --full`. Each timer spans adjacent steps around the checkout action, including runtime setup, the TachyonGit binary download and runner step transitions. Offline verification, directory removal and post-job hooks are excluded. The sums measure checkout time across jobs that can run concurrently.

The workflow resolved each repository’s HEAD once and reversed the checkout order for the second sample. Both clients used the same commit in all four checkouts per project. The [published Action test](https://github.com/ashleyrudland/TachyonGit/actions/runs/52492420106) also checked the public tag, credential handling and full-history fallback.

## Results by repository

Times are medians. The ratio column divides the stock median by the TachyonGit median. Values below 1 indicate a slowdown.

| Repository | Pairs | Stock | TachyonGit | Ratio | Native / fallback | Slower pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [`Homebrew/brew`](https://github.com/Homebrew/brew) | 2 | 1.906 s | 2.220 s | 0.859× | 2 / 0 | 2 |
| [`chromium/chromium`](https://github.com/chromium/chromium) | 2 | 149.411 s | 73.886 s | 2.022× | 2 / 0 | 0 |
| [`curl/curl`](https://github.com/curl/curl) | 2 | 2.014 s | 1.897 s | 1.062× | 2 / 0 | 0 |
| [`denoland/deno`](https://github.com/denoland/deno) | 2 | 3.601 s | 3.382 s | 1.065× | 2 / 0 | 1 |
| [`git/git`](https://github.com/git/git) | 2 | 4.111 s | 2.711 s | 1.517× | 2 / 0 | 0 |
| [`golang/go`](https://github.com/golang/go) | 2 | 6.708 s | 4.190 s | 1.601× | 2 / 0 | 0 |
| [`kubernetes/kubernetes`](https://github.com/kubernetes/kubernetes) | 2 | 12.290 s | 5.521 s | 2.226× | 2 / 0 | 0 |
| [`llvm/llvm-project`](https://github.com/llvm/llvm-project) | 2 | 74.274 s | 33.684 s | 2.205× | 2 / 0 | 0 |
| [`microsoft/TypeScript`](https://github.com/microsoft/TypeScript) | 2 | 6.523 s | 6.058 s | 1.077× | 2 / 0 | 0 |
| [`microsoft/vscode`](https://github.com/microsoft/vscode) | 2 | 9.265 s | 4.904 s | 1.889× | 2 / 0 | 0 |
| [`nginx/nginx`](https://github.com/nginx/nginx) | 2 | 1.251 s | 1.644 s | 0.761× | 2 / 0 | 2 |
| [`nodejs/node`](https://github.com/nodejs/node) | 2 | 20.524 s | 8.583 s | 2.391× | 2 / 0 | 0 |
| [`oven-sh/bun`](https://github.com/oven-sh/bun) | 2 | 20.392 s | 11.372 s | 1.793× | 2 / 0 | 0 |
| [`python/cpython`](https://github.com/python/cpython) | 2 | 8.353 s | 3.439 s | 2.429× | 2 / 0 | 0 |
| [`react/react`](https://github.com/react/react) | 2 | 2.981 s | 2.135 s | 1.396× | 2 / 0 | 0 |
| [`redis/redis`](https://github.com/redis/redis) | 2 | 2.070 s | 1.909 s | 1.085× | 2 / 0 | 1 |
| [`ruby/ruby`](https://github.com/ruby/ruby) | 2 | 4.749 s | 2.945 s | 1.612× | 2 / 0 | 0 |
| [`rust-lang/rust`](https://github.com/rust-lang/rust) | 2 | 13.648 s | 7.385 s | 1.848× | 2 / 0 | 0 |
| [`torvalds/linux`](https://github.com/torvalds/linux) | 2 | 37.993 s | 20.320 s | 1.870× | 2 / 0 | 0 |
| [`vuejs/core`](https://github.com/vuejs/core) | 2 | 1.124 s | 1.584 s | 0.710× | 2 / 0 | 2 |

### Slower trials

- `Homebrew/brew` sample 1 (native) took 0.001 s longer (0.999×).
- `Homebrew/brew` sample 2 (native) took 0.626 s longer (0.762×).
- `denoland/deno` sample 1 (native) took 0.236 s longer (0.932×).
- `nginx/nginx` sample 1 (native) took 0.338 s longer (0.776×).
- `nginx/nginx` sample 2 (native) took 0.448 s longer (0.748×).
- `redis/redis` sample 2 (native) took 0.198 s longer (0.905×).
- `vuejs/core` sample 1 (native) took 0.554 s longer (0.667×).
- `vuejs/core` sample 2 (native) took 0.366 s longer (0.757×).

## Runner cost

**Public runner charge and savings are both $0.** [Standard public runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) are free for public repositories. This covers runner compute only.

### Private-runner scenario applied to the observed times

Assume one checkout per job, 120 seconds of other work and no remaining [included compute usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions). [GitHub pricing](https://docs.github.com/en/billing/reference/actions-runner-pricing) lists $0.006 per standard Linux x64 minute and rounds each job up to a whole minute. Rates checked 2026-12-29.

Each column models 40 alternative jobs. Incremental minutes subtract the two minutes of other work from each rounded job. The model reuses public four-core timings on a hypothetical private two-core runner. Actual private timings and charges can differ.

| Modeled amount | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Total job time | 5566.378 s | 5199.534 s |
| Whole job minutes | 126 | 122 |
| Minutes added by checkout | 46 | 42 |
| Total job cost | $0.756 | $0.732 |
| Cost added by checkout | $0.276 | $0.252 |
| Checkout cost per 1,000 jobs at this mix | $6.90 | $6.30 |

Modeled TachyonGit charges are **$0.024 lower** (4 minutes), or **$0.60 lower per 1,000 jobs** with the same mix of observations.
