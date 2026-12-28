# GitHub Actions checkout comparison

[Complete run](https://github.com/ashleyrudland/TachyonGit/actions/runs/52405466637) · [Sanitized trial data](actions-results.json) · [Reproduce](../GUIDE.md#github-actions)

**40 of 40 pairs verified** across 20 of 20 projects on `ubuntu-24.04` x64.

## Measured checkout time

Each pair compares `actions/checkout` v7.0.1 with the local TachyonGit action on one fresh hosted runner. Both request the same pinned commit at depth 1, in a fresh directory, with credential persistence disabled. Full history transfer is outside this CI checkout benchmark.

| Across verified pairs | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Sum of checkout times | 725.735 s | 675.183 s |
| Median checkout | 6.418 s | 3.986 s |

Stock time divided by TachyonGit time was **1.075×** across the sums. The paired ratios had a **1.540× median** and **1.251× geometric mean**. TachyonGit took 50.552 s less in total.

**29 faster · 11 slower · 0 tied.** TachyonGit used its native fetch in 39 pairs and the Git fallback in 1. Both modes count. Stock ran first in 20 pairs.

The median and geometric mean give each pair equal weight. Longer checkouts contribute more to the ratio of sums. Both actions produced clean shallow checkouts at the requested commit, with identical tree IDs, index digests and file counts. Successful integrity checks were recorded for 80 of 80 checkouts. Each timer spans adjacent steps around the checkout action, including runtime setup, any TachyonGit binary download and runner step transitions. Offline verification, directory removal and post-job hooks are excluded. Timing sums do not represent pipeline wall time. Network conditions and run order can affect these observations.

### What happened on Linux?

The [second Linux pair](https://github.com/ashleyrudland/TachyonGit/actions/runs/52405466637/job/162104266500) took 178.18s with TachyonGit and 36.30s with checkout v7. The native attempt failed after about 135s. The Git fallback finished successfully. The full delay counts toward every summary above. The log does not establish why that request failed.

These trials used the [benchmark candidate](https://github.com/ashleyrudland/TachyonGit/releases/tag/v0.1.0-rc.1). The release subsequently reduced the low-speed timeout for pinned requests from 120s to 30s and added a single retry for interrupted packs. No timings were substituted. The CLI’s ordinary clone timeout is unchanged.

An [earlier run](https://github.com/ashleyrudland/TachyonGit/actions/runs/52404996828) verified 38 pairs across 19 projects, totaling 615.44s for checkout v7 and 329.12s for TachyonGit. The original planner could not distinguish LLVM’s HEAD from another ref ending in HEAD. After fixing the planner we repeated the entire suite. The two runs are reported separately.

## Results by repository

Times are medians. The ratio column divides the stock median by the TachyonGit median. Values below 1 indicate a slowdown.

| Repository | Pairs | Stock | TachyonGit | Ratio | Native / fallback | Slower pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [`Homebrew/brew`](https://github.com/Homebrew/brew) | 2 | 1.948 s | 2.102 s | 0.927× | 2 / 0 | 2 |
| [`chromium/chromium`](https://github.com/chromium/chromium) | 2 | 138.802 s | 74.157 s | 1.872× | 2 / 0 | 0 |
| [`curl/curl`](https://github.com/curl/curl) | 2 | 2.780 s | 1.971 s | 1.410× | 2 / 0 | 0 |
| [`denoland/deno`](https://github.com/denoland/deno) | 2 | 2.242 s | 2.341 s | 0.958× | 2 / 0 | 2 |
| [`git/git`](https://github.com/git/git) | 2 | 3.965 s | 2.475 s | 1.602× | 2 / 0 | 0 |
| [`golang/go`](https://github.com/golang/go) | 2 | 6.013 s | 37.750 s | 0.159× | 2 / 0 | 1 |
| [`kubernetes/kubernetes`](https://github.com/kubernetes/kubernetes) | 2 | 12.080 s | 5.415 s | 2.231× | 2 / 0 | 0 |
| [`llvm/llvm-project`](https://github.com/llvm/llvm-project) | 2 | 70.452 s | 30.836 s | 2.285× | 2 / 0 | 0 |
| [`microsoft/TypeScript`](https://github.com/microsoft/TypeScript) | 2 | 6.735 s | 6.412 s | 1.050× | 2 / 0 | 0 |
| [`microsoft/vscode`](https://github.com/microsoft/vscode) | 2 | 14.342 s | 38.540 s | 0.372× | 2 / 0 | 1 |
| [`nginx/nginx`](https://github.com/nginx/nginx) | 2 | 1.223 s | 1.473 s | 0.830× | 2 / 0 | 2 |
| [`nodejs/node`](https://github.com/nodejs/node) | 2 | 19.006 s | 8.397 s | 2.264× | 2 / 0 | 0 |
| [`oven-sh/bun`](https://github.com/oven-sh/bun) | 2 | 19.152 s | 8.990 s | 2.130× | 2 / 0 | 0 |
| [`python/cpython`](https://github.com/python/cpython) | 2 | 7.745 s | 3.346 s | 2.315× | 2 / 0 | 0 |
| [`react/react`](https://github.com/react/react) | 2 | 2.679 s | 2.012 s | 1.331× | 2 / 0 | 0 |
| [`redis/redis`](https://github.com/redis/redis) | 2 | 1.746 s | 1.413 s | 1.236× | 2 / 0 | 0 |
| [`ruby/ruby`](https://github.com/ruby/ruby) | 2 | 4.255 s | 2.533 s | 1.680× | 2 / 0 | 0 |
| [`rust-lang/rust`](https://github.com/rust-lang/rust) | 2 | 12.152 s | 6.330 s | 1.920× | 2 / 0 | 0 |
| [`torvalds/linux`](https://github.com/torvalds/linux) | 2 | 34.309 s | 99.296 s | 0.346× | 1 / 1 | 1 |
| [`vuejs/core`](https://github.com/vuejs/core) | 2 | 1.241 s | 1.803 s | 0.688× | 2 / 0 | 2 |

### Slower trials

- `Homebrew/brew` sample 1 (native) took 0.277 s longer (0.882×).
- `Homebrew/brew` sample 2 (native) took 0.031 s longer (0.983×).
- `denoland/deno` sample 1 (native) took 0.061 s longer (0.973×).
- `denoland/deno` sample 2 (native) took 0.137 s longer (0.943×).
- `golang/go` sample 2 (native) took 65.421 s longer (0.079×).
- `microsoft/vscode` sample 2 (native) took 56.535 s longer (0.203×).
- `nginx/nginx` sample 1 (native) took 0.324 s longer (0.805×).
- `nginx/nginx` sample 2 (native) took 0.176 s longer (0.863×).
- `torvalds/linux` sample 2 (fallback) took 141.878 s longer (0.204×).
- `vuejs/core` sample 1 (native) took 0.663 s longer (0.645×).
- `vuejs/core` sample 2 (native) took 0.463 s longer (0.734×).

## Runner cost

**Public runner charge and savings are both $0.** [Standard public runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) are free for public repositories. This covers runner compute only.

### Private-runner scenario applied to the observed times

Assume one checkout per job, 120 seconds of other work and no remaining [included compute usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions). [GitHub pricing](https://docs.github.com/en/billing/reference/actions-runner-pricing) lists $0.006 per standard Linux x64 minute and rounds each job up to a whole minute. Rates checked 2026-12-28.

Each column models 40 alternative jobs. Incremental minutes subtract the two minutes of other work from each rounded job. The model reuses public four-core timings on a hypothetical private two-core runner. Actual private timings and charges can differ.

| Modeled amount | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Total job time | 5525.735 s | 5475.183 s |
| Whole job minutes | 126 | 126 |
| Minutes added by checkout | 46 | 46 |
| Total job cost | $0.756 | $0.756 |
| Cost added by checkout | $0.276 | $0.276 |
| Checkout cost per 1,000 jobs at this mix | $6.90 | $6.90 |

Both alternatives use the same number of rounded minutes. Modeled savings are $0.
