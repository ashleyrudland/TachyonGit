# GitHub Actions checkout comparison

[Tagged v0.1.0 run](https://github.com/ashleyrudland/TachyonGit/actions/runs/52407121262) · [Sanitized trial data](actions-results.json) · [Reproduce](../GUIDE.md#github-actions)

**40 of 40 pairs verified** across 20 of 20 projects on `ubuntu-24.04` x64.

## Measured checkout time

Each pair compares `actions/checkout` v7.0.1 with the local TachyonGit action on one fresh hosted runner. Both request the same pinned commit at depth 1, in a fresh directory, with credential persistence disabled. Full history transfer is outside this CI checkout benchmark.

| Across verified pairs | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Sum of checkout times | 758.312 s | 582.751 s |
| Median checkout | 6.752 s | 3.717 s |

TachyonGit saved **175.56 seconds** of checkout time across these trials, a **23.2% reduction** (1.30× overall). The median of the 40 paired speedups was **1.64×** and their geometric mean was **1.43×**.

**29 faster · 11 slower · 0 tied.** All 40 TachyonGit checkouts used the native fetch. Stock ran first in 20 pairs.

Chromium saved the most time, averaging **73.0 seconds** per checkout. LLVM had the largest swing. TachyonGit finished in 30.21s in [one trial](https://github.com/ashleyrudland/TachyonGit/actions/runs/52407121262/job/162109879693) and 226.99s in [the other](https://github.com/ashleyrudland/TachyonGit/actions/runs/52407121262/job/162109884702). Both passed verification and both count. Two observations per project are too few to predict the next run.

The median and geometric mean give each pair equal weight. Longer checkouts contribute more to the ratio of sums. Both actions produced clean shallow checkouts at the requested commit, with identical tree IDs, index digests and file counts. Successful integrity checks were recorded for 80 of 80 checkouts. Each timer spans adjacent steps around the checkout action, including runtime setup, any TachyonGit binary download and runner step transitions. Offline verification, directory removal and post-job hooks are excluded. Timing sums do not represent pipeline wall time. Network conditions and run order can affect these observations.

### How the release differs from the candidate

The [candidate comparison](https://github.com/ashleyrudland/TachyonGit/blob/v0.1.0/benchmarks/ACTIONS.md) verified 40 pairs. Its checkout times totaled 725.74s for checkout v7 and 675.18s for TachyonGit. One Linux download failed after about 135s, then fell back to Git. The full 178.18s counted in that run.

For v0.1.0, we reduced the low-speed timeout on pinned requests from 120s to 30s and added one retry for a timeout, partial file or receive error. The figures on this page come from a fresh run of all 40 pairs at the release tag. Server load, runner placement and upstream commits can change between runs. The difference between runs cannot be attributed to the retry alone.

The benchmark uses the local action from the tag so that both sides share the same workspace setup. It includes the runtime package download. The runner's download of action source code during job preparation is outside the measured steps. A [separate test](https://github.com/ashleyrudland/TachyonGit/actions/runs/52407117738) uses the public action by tag and checks both the default checkout and full-history fallback.

## Results by repository

Times are medians. The ratio column divides the stock median by the TachyonGit median. Values below 1 indicate a slowdown.

| Repository | Pairs | Stock | TachyonGit | Ratio | Native / fallback | Slower pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [`Homebrew/brew`](https://github.com/Homebrew/brew) | 2 | 1.976 s | 2.082 s | 0.949× | 2 / 0 | 1 |
| [`chromium/chromium`](https://github.com/chromium/chromium) | 2 | 140.215 s | 67.224 s | 2.086× | 2 / 0 | 0 |
| [`curl/curl`](https://github.com/curl/curl) | 2 | 1.888 s | 2.159 s | 0.875× | 2 / 0 | 2 |
| [`denoland/deno`](https://github.com/denoland/deno) | 2 | 3.048 s | 3.099 s | 0.984× | 2 / 0 | 1 |
| [`git/git`](https://github.com/git/git) | 2 | 4.669 s | 2.325 s | 2.009× | 2 / 0 | 0 |
| [`golang/go`](https://github.com/golang/go) | 2 | 8.057 s | 4.365 s | 1.846× | 2 / 0 | 0 |
| [`kubernetes/kubernetes`](https://github.com/kubernetes/kubernetes) | 2 | 11.774 s | 4.937 s | 2.385× | 2 / 0 | 0 |
| [`llvm/llvm-project`](https://github.com/llvm/llvm-project) | 2 | 69.035 s | 128.600 s | 0.537× | 2 / 0 | 1 |
| [`microsoft/TypeScript`](https://github.com/microsoft/TypeScript) | 2 | 6.890 s | 6.716 s | 1.026× | 2 / 0 | 0 |
| [`microsoft/vscode`](https://github.com/microsoft/vscode) | 2 | 14.011 s | 5.403 s | 2.593× | 2 / 0 | 0 |
| [`nginx/nginx`](https://github.com/nginx/nginx) | 2 | 1.068 s | 1.487 s | 0.718× | 2 / 0 | 2 |
| [`nodejs/node`](https://github.com/nodejs/node) | 2 | 19.783 s | 9.080 s | 2.179× | 2 / 0 | 0 |
| [`oven-sh/bun`](https://github.com/oven-sh/bun) | 2 | 28.320 s | 11.972 s | 2.366× | 2 / 0 | 0 |
| [`python/cpython`](https://github.com/python/cpython) | 2 | 6.940 s | 3.189 s | 2.176× | 2 / 0 | 0 |
| [`react/react`](https://github.com/react/react) | 2 | 2.803 s | 2.085 s | 1.344× | 2 / 0 | 0 |
| [`redis/redis`](https://github.com/redis/redis) | 2 | 1.819 s | 1.915 s | 0.950× | 2 / 0 | 2 |
| [`ruby/ruby`](https://github.com/ruby/ruby) | 2 | 5.066 s | 2.743 s | 1.847× | 2 / 0 | 0 |
| [`rust-lang/rust`](https://github.com/rust-lang/rust) | 2 | 11.482 s | 6.474 s | 1.774× | 2 / 0 | 0 |
| [`torvalds/linux`](https://github.com/torvalds/linux) | 2 | 39.036 s | 23.700 s | 1.647× | 2 / 0 | 0 |
| [`vuejs/core`](https://github.com/vuejs/core) | 2 | 1.276 s | 1.821 s | 0.701× | 2 / 0 | 2 |

### Slower trials

- `Homebrew/brew` sample 1 (native) took 0.267 s longer (0.889×).
- `curl/curl` sample 1 (native) took 0.324 s longer (0.871×).
- `curl/curl` sample 2 (native) took 0.216 s longer (0.880×).
- `denoland/deno` sample 2 (native) took 0.133 s longer (0.958×).
- `llvm/llvm-project` sample 2 (native) took 157.344 s longer (0.307×).
- `nginx/nginx` sample 1 (native) took 0.617 s longer (0.632×).
- `nginx/nginx` sample 2 (native) took 0.221 s longer (0.830×).
- `redis/redis` sample 1 (native) took 0.029 s longer (0.985×).
- `redis/redis` sample 2 (native) took 0.163 s longer (0.916×).
- `vuejs/core` sample 1 (native) took 0.551 s longer (0.681×).
- `vuejs/core` sample 2 (native) took 0.539 s longer (0.719×).

## Runner cost

**Public runner charge and savings are both $0.** [Standard public runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) are free for public repositories. This covers runner compute only.

### Private-runner scenario applied to the observed times

Assume one checkout per job, 120 seconds of other work and no remaining [included compute usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions). [GitHub pricing](https://docs.github.com/en/billing/reference/actions-runner-pricing) lists $0.006 per standard Linux x64 minute and rounds each job up to a whole minute. Rates checked 2026-12-28.

Each column models 40 alternative jobs. Incremental minutes subtract the two minutes of other work from each rounded job. The model reuses public four-core timings on a hypothetical private two-core runner. Actual private timings and charges can differ.

| Modeled amount | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Total job time | 5558.312 s | 5382.751 s |
| Whole job minutes | 126 | 125 |
| Minutes added by checkout | 46 | 45 |
| Total job cost | $0.756 | $0.750 |
| Cost added by checkout | $0.276 | $0.270 |
| Checkout cost per 1,000 jobs at this mix | $6.90 | $6.75 |

Modeled TachyonGit charges are **$0.006 lower** (1 minute), or **$0.15 lower per 1,000 jobs** with the same mix of observations.
