# Reusing the pack indexer’s output

**1.34× faster overall on local Linux arm64, with 38% less CPU time.** Writing files from the indexer's buffers helped most on the Linux kernel. The new version won 11 of 20 Linux pairs. It stayed opt-in because some repositories got slower.

The comparison is against the previous **TachyonGit** build. These are local, complete depth-one checkouts from identical replayed packs. For comparisons against `actions/checkout` over the network, see the [separate 20-project study](FTLC-LINUX.md). The ratios from the two experiments cannot be multiplied.

To try the [experimental client](https://github.com/ashleyrudland/TachyonGit/commit/ea335d89bf14b330679e78211d3bde2694b10bec) after [building from source](../GUIDE.md#other-targets), run the following command in the project root.

```sh
TACHYON_FUSED=1 TACHYON_TRACE=1 build/tgit clone --depth=1 --no-tags https://github.com/git/git.git
```

Look for `fused checkout` in the trace. The released installer and Action keep their current defaults.

## Linux arm64

The local Linux container had networking disabled. Each time is the mean of four runs. Speedup is total baseline time divided by total candidate time. Values below 1× indicate a slowdown. Negative CPU savings mean more CPU time was used. The five-project run preceded a change to the output limit for large attribute lists. None of these fixtures hit the old limit.

| Project | Paths | Before | Fused enabled | Speedup | Wins | CPU saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| nginx/nginx | 544 | 0.0547s | 0.0578s | 0.95× | 0/4 | 39.9% |
| Homebrew/brew | 3,962 | 0.1797s | 0.1429s | 1.26× | 4/4 | 33.5% |
| git/git | 4,882 | 0.3429s | 0.3482s | 0.98× | 1/4 | 24.6% |
| golang/go | 16,825 | 0.8507s | 0.7155s | 1.19× | 3/4 | 28.2% |
| torvalds/linux | 98,444 | 4.6910s | 3.3057s | 1.42× | 3/4 | 39.8% |

Across 20 pairs, wall time went from **24.48s to 18.28s** (1.34×). The median paired speedup was 1.22×. CPU time went from 131.06s to 81.01s. [Raw measurements](fused/linux-arm64.json)

The post-fetch checkout phase fell from 18.63s to 6.60s. File writes now happen inside fetch and indexing, which grew from 5.50s to 11.15s. Counting the reduction in the checkout phase alone would overstate the gain. Even after the file writes moved, the remaining clean-status check exceeded the 2.45s budget for a 10× improvement over the local baseline.

## Apple M2 Pro, macOS arm64

This APFS volume is case-insensitive. The kernel snapshot has case-conflicting paths, so it is omitted here. A four-writer limit applies to the Mac client while transfers can still use eight lanes.

| Project | Paths | Before | Fused enabled | Speedup | Wins | CPU saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| nginx/nginx | 544 | 0.3118s | 0.3136s | 0.99× | 2/4 | 34.2% |
| Homebrew/brew | 3,962 | 0.7352s | 0.6205s | 1.18× | 4/4 | 41.8% |
| git/git | 4,882 | 0.8503s | 0.8927s | 0.95× | 0/4 | 11.2% |
| golang/go | 16,825 | 1.8484s | 2.1527s | 0.86× | 1/4 | -5.7% |

Across 16 pairs, wall time went from **14.98s to 15.92s** (0.94×). The median paired speedup was 0.98×. CPU time went from 34.88s to 31.61s. [Raw measurements](fused/macos-arm64.json)

On Go, **both builds used Git’s checkout** in all four pairs. Its variation accounts for more than the entire net slowdown. We include it because a user enabling the feature would still see that fallback. The three projects which actually used the new writer went from 7.59s to 7.31s combined (1.04×). In the [earlier run with up to eight writers](fused/macos-eight-writers.json) those three projects went from 7.34s to 7.87s (0.93×). Homebrew was the only consistent Mac win in the final run.

## Synthetic Linux stress cases

Each fixture writes 128 files of 2.2 MB. One uses 128 paths for one blob. The other has 128 closely related blobs, allowing Git to delta-compress them. The same bytes and modes must appear at all paths. These cases are excluded from the real-project totals.

| Project | Paths | Before | Fused enabled | Speedup | Wins | CPU saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| synthetic/repeated | 128 | 1.1690s | 0.6173s | 1.89× | 4/4 | 56.3% |
| synthetic/versions | 128 | 2.5466s | 1.1986s | 2.12× | 4/4 | 60.7% |

Across 8 pairs, wall time went from **14.86s to 7.26s** (2.05×). The median paired speedup was 1.96×. CPU time went from 17.84s to 7.26s. [Raw measurements](fused/stress.json)

## What changed

The pack indexer already expands each ordinary object and reconstructs deltas to check object IDs. Normally the checkout step looks up the same blobs in the new packs and expands them again. With `TACHYON_FUSED=1`, the client maps the pinned tree to output paths first. The indexer hands the existing bytes to the file writer while the buffer is valid. A repeated blob can supply several files with different modes. Workers share no writable files.

Each active pack gets one scanner. Starting a second worker pool inside every pack competed for the same directories. The client opens files relative to the private checkout root, refuses symlink traversal, and records the metadata for Git’s index as it writes. Git resolves nested attribute rules and rewrites paths requiring conversions. We update only those stat records before publishing the index.

The destination stays private until all packs, refs, connectivity and the pinned clean-status check succeed. A rejected native pack discards the speculative worktree. Unsupported checkouts keep the existing fallback. There can still be extra inflation for delta bases, Git conversions or verification. Ordinary full-history clones, sparse checkouts, explicit filters and single-pack requests retain their existing behavior.

## Measurement

Both clients used C++23, FTLC 0.5.2 and `-O3`. The baseline is [the preceding lab commit](https://github.com/ashleyrudland/TachyonGit/commit/4ade67901702bc1ede91c6fac52b60c618dd5a0f) with the same replay adapter. Each client ran a pinned `clone -q --depth=1 --no-tags` with adaptive grouping and up to eight lanes. These are complete depth-one checkouts. No git objects are fetched after return.

[Preparation](replay_prepare.py) used Git to repack public snapshots at the revisions in the [hosted streaming run](ftlc-linux/stream.json). The [offline adapter](replay_http.cpp) validates each request and returns identical protocol-v2 pack bytes to both clients. The timings include initialization, reading packets, pack storage, validation, index construction, file writes, status and publication. They exclude server pack generation, network latency and the Action wrapper. No checkout or object database was reused. Operating-system file caches were warm.

[The harness](replay.py) used fresh directories for a verified warmup pair and four measured pairs per project, alternating which client went first. Outside the timer, it compared the index and refs, hashed every worktree path, file, mode and symlink target, and ran offline `git fsck --full` on every checkout. CPU time includes child processes. The small sample can show large differences between repeated runs, especially on the kernel.

## What would it take to reach 10×?

On the [earlier hosted streaming run](FTLC-LINUX.md), 20 stock checkouts took 381.12s. A 10× result allows **38.11s** in total. The sum of elapsed times through the last HTTP response was about **91.80s** across those jobs, calculated as `fetch-and-index` minus `after_last_response` per job. Every project exceeded its individual budget by then. Even with zero work after that point, that request schedule would top out around **4.15×**.

The next target is time to the last response. For small projects, try a single pinned pack to avoid waiting for tree metadata before requesting blobs. For large projects, start verifying and writing complete objects as packets arrive, and let the network workers start the next request while the previous pack is still being indexed. Keep speculative files private until the pack trailer validates. Measure the last response and final clean status separately. These ideas have no measured speedup here.

## Reproduce locally

Use this branch on a case-sensitive filesystem for the five-project run. Install the [build prerequisites](../GUIDE.md#other-targets). Use a fresh build directory. Preparing the fixtures downloads the pinned public snapshots once. The timed commands use a test-only replacement for the HTTP adapter. No network is required after preparation.

```sh
export ENGINE=ftlc
make bootstrap
export TOOLCHAIN="$PWD/build/toolchain" FTLC="$PWD/build/toolchain/ftlc"
mkdir -p build/ref/benchmarks
git archive 4ade679 src third_party | tar -x -C build/ref
cp Makefile build/ref/
cp benchmarks/replay_http.cpp build/ref/benchmarks/
make -C build/ref -j3 BUILD="$PWD/build/before" replay
make -j3 BUILD=build/after replay

python3 -B benchmarks/replay_prepare.py
python3 -B benchmarks/replay.py --base build/before/replay/tachyon \
  --candidate build/after/replay/tachyon --inputs build/fuse/inputs \
  --repo nginx --repo brew --repo git --repo go --repo linux \
  --rounds 4 --output build/results.json
```

Omit `--repo linux` on a case-insensitive Mac. For the synthetic cases run `python3 -B benchmarks/replay_prepare.py --stress` and repeat the timing command with `--repo repeated --repo versions` and a different output filename. Different Git versions may choose different deltas during preparation. Both clients in a comparison must use the same packs.
