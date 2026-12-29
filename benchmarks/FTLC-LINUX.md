# Linux FTLC checkout experiment

**20 public projects · 100 fresh checkout pairs · 200 full Git integrity checks.** Streaming cut total checkout time from **381.12s to 160.30s** in its 20-pair run. No pair reached 10×. The fastest individual result was 3.77× on CPython with adaptive requests.

Both TachyonGit executables build with FTLC 0.5.2 on [native Ubuntu x86-64 and arm64 runners](https://github.com/ashleyrudland/TachyonGit/actions/runs/52502097504). FTLC compiles the CLI, Git wire protocol, indexer, checkout engine, SHA1DC and the required zlib sources. Neither executable links a shared library. External programs still do work. System curl handles HTTPS, installed Git handles delegated operations, and Python and shell coordinate the benchmark. [Linux build instructions](../GUIDE.md#other-targets)

## The three experiments

* **Adaptive** sizes the request pool using the number of distinct blobs. It groups neighboring objects to retain opportunities for Git delta compression.
* **Subtrees** requests entire directories by object ID where this reduces the request list. Total HTTP requests dropped from 536 to 360 across 40 pairs. Fetch and indexing time rose from 156.47s to 178.07s. Fewer requests did not translate to faster delivery.
* **Streaming** prioritizes `.gitattributes` and sends ready paths to one `git checkout-index` process while later packs arrive. A [delayed-pack test](../tests/ftlc_stream.py) checks actual line endings and rollback. The destination appears only after transfer and verification finish.

Each row uses its own paired `actions/checkout@v7.0.1` baseline. Aggregate speedup divides total stock time by total candidate time. Median speedup uses the individual paired ratios.

| Hosted run | Wins | Stock | FTLC | Aggregate | Median | Total with build | Aggregate with build | Median with build |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Adaptive](https://github.com/ashleyrudland/TachyonGit/actions/runs/52500145556) | 38/40 | 735.50s | 341.87s | 2.15× | 1.93× | 383.65s | 1.92× | 1.28× |
| [Subtrees](https://github.com/ashleyrudland/TachyonGit/actions/runs/52500730501) | 36/40 | 750.27s | 358.32s | 2.09× | 2.14× | 400.11s | 1.88× | 1.51× |
| [Streaming](https://github.com/ashleyrudland/TachyonGit/actions/runs/52501469160) | 19/20 | 381.12s | 160.30s | 2.38× | 1.82× | 181.61s | 2.10× | 1.36× |

The experimental Action runs a bundled client for anonymous public checkouts at depth one. Each fresh runner bootstrapped and compiled the candidate before timing either client. The last three columns charge the candidate for both steps. The benchmark includes step transitions and Action setup, and excludes independent verification, cleanup and runner provisioning. Times are sums across jobs, so parallel workflow duration will differ.

## Where the time went

![Fetch and indexing alone exceed the 10× time budget in every experiment](ftlc-linux/phases.svg)

[The released v0.2.0 Action](https://github.com/ashleyrudland/TachyonGit/actions/runs/52492424282) took 399.53s against stock’s 766.38s over 40 pairs. [Runner log timestamps](ftlc-linux/profile-v020.json) put **204.45s** in fetch, including client download and indexing, **162.38s** in checkout and **32.71s** elsewhere. The prototype changes how the Action runs, how requests are grouped and which compiler builds the helper. The differences cannot be credited to the compiler alone.

| Candidate | Fetch and index | Checkout after fetch | Remaining time |
| --- | ---: | ---: | ---: |
| Adaptive | 156.47s | 178.16s | 7.25s |
| Subtrees | 178.07s | 173.05s | 7.20s |
| Streaming | 94.91s | 52.30s | 13.08s |

**The 10× budget was already gone before the final pack arrived.** Fetch and indexing took more than one tenth of stock checkout time in all 100 trials. The adaptive run alone spent 156.47s there against a 73.55s budget for the entire operation. Even fully hiding all file writes would leave that stage over budget at the measured rates.

Streaming started its writer before the final pack arrived in 19 of 20 trials. The overlap interval on Chromium was 27.42s. Its 526,704 entries were ready in 51.57s against 138.29s for stock. Overlap includes time the writer may have spent waiting. Only the remaining writer time appears in the checkout column. Streaming verification and publication count toward remaining time. On the other two paths the checkout phase includes a clean-status check.

The FTLC engine populated the worktree directly in 8 of 40 adaptive trials and 8 of 40 subtree trials. Other worktrees used Git’s checkout rules. All 100 trials used the native fetch path. A native fetch can still replay an unsupported pack through Git’s indexer. Streaming always used Git to write the worktree.

## Is disk the bottleneck?

A [separate offline diagnostic](checkout_storage.py) held the downloaded packs fixed, created a new worktree and index for each pass, and checked each with Git. Switching to RAM-backed storage helped both projects. It left considerable CPU work.

| Hosted diagnostic | Disk | RAM (tmpfs) | Speedup for this step | Expand objects to /dev/null |
| --- | ---: | ---: | ---: | ---: |
| [Linux](https://github.com/ashleyrudland/TachyonGit/actions/runs/52502359895) | 3.91s | 2.46s | 1.59× | 3.59s |
| [LLVM](https://github.com/ashleyrudland/TachyonGit/actions/runs/52502365303) | 10.50s | 6.44s | 1.63× | 6.96s |

The two storage columns average two `git read-tree --reset -u` passes each with four checkout workers. Linux ran disk, RAM, RAM, disk. LLVM reversed that order. The last column measures a separate `git cat-file --batch-all-objects --unordered --batch` pass. It uses a different order and level of parallelism. These [measurements](ftlc-linux/storage.json) are excluded from the fresh-checkout results. To repeat, dispatch the benchmark with `variant=profile`, `suite=all`, `samples=1` and `project=torvalds/linux` or `project=llvm/llvm-project`.

The [follow-up experiment](FUSED.md) writes eligible files from the indexer's scratch buffers and leaves conversions to Git. The local measurements isolate client work, so they are separate from these hosted timings.

## Every project

Seconds per checkout, with speedup against the stock time in the same column. Each cell reads **stock → candidate (ratio)**. The first two columns use mean times from two trials in opposite orders, with the ratio of their sums. The streaming column uses one trial per project and balances order across projects. Stock ran first on ten. Runner and network variation limit comparisons between columns. Ruby lost all five trials. Its public HEAD changed between the first and second runs.

| Repository | Adaptive | Subtrees | Streaming |
| --- | ---: | ---: | ---: |
| [chromium/chromium](https://github.com/chromium/chromium) | 148.18 → 75.92 (1.95×) | 146.49 → 77.47 (1.89×) | 138.29 → 51.57 (2.68×) |
| [llvm/llvm-project](https://github.com/llvm/llvm-project) | 71.50 → 27.34 (2.61×) | 76.25 → 30.48 (2.50×) | 85.26 → 30.29 (2.82×) |
| [torvalds/linux](https://github.com/torvalds/linux) | 35.47 → 14.43 (2.46×) | 37.23 → 16.65 (2.24×) | 35.78 → 14.93 (2.40×) |
| [nodejs/node](https://github.com/nodejs/node) | 21.03 → 6.54 (3.22×) | 19.71 → 7.78 (2.53×) | 22.19 → 10.17 (2.18×) |
| [oven-sh/bun](https://github.com/oven-sh/bun) | 19.95 → 9.07 (2.20×) | 20.97 → 9.57 (2.19×) | 20.90 → 11.43 (1.83×) |
| [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes) | 13.07 → 4.18 (3.13×) | 14.68 → 6.00 (2.45×) | 12.77 → 4.45 (2.87×) |
| [rust-lang/rust](https://github.com/rust-lang/rust) | 11.58 → 5.19 (2.23×) | 12.96 → 4.99 (2.59×) | 17.23 → 7.56 (2.28×) |
| [microsoft/vscode](https://github.com/microsoft/vscode) | 9.40 → 5.53 (1.70×) | 7.48 → 2.95 (2.53×) | 8.86 → 5.33 (1.66×) |
| [python/cpython](https://github.com/python/cpython) | 6.83 → 2.37 (2.87×) | 7.34 → 2.69 (2.73×) | 7.87 → 2.82 (2.79×) |
| [golang/go](https://github.com/golang/go) | 6.05 → 2.40 (2.52×) | 5.84 → 2.81 (2.08×) | 6.28 → 3.29 (1.91×) |
| [microsoft/TypeScript](https://github.com/microsoft/TypeScript) | 5.56 → 4.68 (1.19×) | 6.30 → 4.33 (1.46×) | 6.88 → 5.87 (1.17×) |
| [git/git](https://github.com/git/git) | 3.87 → 2.13 (1.82×) | 3.57 → 1.78 (2.01×) | 3.69 → 2.14 (1.72×) |
| [react/react](https://github.com/react/react) | 2.81 → 1.46 (1.92×) | 2.93 → 1.34 (2.18×) | 2.54 → 1.19 (2.13×) |
| [denoland/deno](https://github.com/denoland/deno) | 2.59 → 2.55 (1.02×) | 2.75 → 2.86 (0.96×) | 2.78 → 1.98 (1.40×) |
| [ruby/ruby](https://github.com/ruby/ruby) | 2.11 → 2.62 (0.80×) | 1.96 → 2.41 (0.81×) | 2.12 → 2.64 (0.80×) |
| [redis/redis](https://github.com/redis/redis) | 1.90 → 0.97 (1.96×) | 2.13 → 0.91 (2.33×) | 1.91 → 1.06 (1.79×) |
| [curl/curl](https://github.com/curl/curl) | 1.89 → 1.03 (1.82×) | 2.17 → 0.99 (2.19×) | 1.81 → 1.02 (1.78×) |
| [Homebrew/brew](https://github.com/Homebrew/brew) | 1.77 → 1.05 (1.69×) | 1.98 → 1.38 (1.44×) | 1.68 → 1.13 (1.48×) |
| [nginx/nginx](https://github.com/nginx/nginx) | 1.24 → 0.92 (1.35×) | 1.20 → 0.88 (1.37×) | 1.22 → 0.67 (1.81×) |
| [vuejs/core](https://github.com/vuejs/core) | 0.95 → 0.55 (1.73×) | 1.20 → 0.90 (1.34×) | 1.07 → 0.74 (1.44×) |

## Reproduce

The [benchmark workflow](../.github/workflows/benchmark.yml) defaults to the released Action. On the experiment branch, use `suite=all` with two samples for `adaptive` or `subtrees` and one for `stream`. The following commands reproduce the adaptive test.

```sh
gh workflow run benchmark.yml --ref codex/linux-ftlc-checkout-lab -f suite=all -f variant=adaptive -f samples=2
# After the run completes, set RUN to its numeric ID.
gh run download "$RUN" --pattern 'pair-*' --dir "build/$RUN"
python3 -B benchmarks/ftlc_report.py "build/$RUN" --run-id "$RUN" --samples 2 --output "build/$RUN.json"
```

Every pair used the same public commit on a fresh Ubuntu 24.04 x64 runner with a new checkout directory, no persisted credentials, no cache and no deferred object downloads. This measures a complete depth-one checkout. Full history, submodules, LFS, private repositories and compatibility with other Action inputs are outside the experiment.

[Independent checks](actions_trial.py) compared detached HEAD, shallow boundary, tree, index, refs, paths and origin. They rejected dirty worktrees, persisted credentials, alternates and partial stores, and ran offline `git fsck --full` on both results. The check covers index contents and Git status. It does not hash every working file against its counterpart.

[Adaptive data](ftlc-linux/adaptive.json) · [Subtree data](ftlc-linux/subtrees.json) · [Streaming data](ftlc-linux/stream.json) · [Release profiler](actions_profile.py)
