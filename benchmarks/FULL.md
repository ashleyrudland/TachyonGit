# Time to working files and complete Git history

28 December 2026 · Apple M2 Pro · 32 GiB · macOS 27.0.1 · Apple Git 2.54.0 · FTLC 0.5.2 and Apple Clang 21

**The fastest way to start editing was to fetch the current snapshot first.** On Git’s repository this returned the prompt in 3.50 seconds. The fastest complete clone used the synchronous client, which downloaded history immediately and checked out the files once. No trial reached 100×.

## How long did the user wait?

Each row compares the same public GitHub URL and plain `git clone URL repo` arguments. Ratios divide stock Git’s wall time by the indicated time. The last two columns are two milestones in **one** run. The rightmost time includes the initial checkout.

| Repository | Stock Git, complete | TachyonGit, synchronous | Background, files ready | Background, complete |
| --- | ---: | ---: | ---: | ---: |
| git/git | 85.79 s | 35.09 s (2.44×) | 3.50 s (24.49×) | 45.97 s (1.87×) |
| curl/curl | 30.87 s | 17.25 s (1.79×) | 2.76 s (11.17×) | 26.48 s (1.17×) |
| golang/go | 125.02 s | 68.75 s (1.82×) | 11.03 s (11.34×) | 86.98 s (1.44×) |

![Elapsed seconds until files and history are available](ready-times.png)

The optional [fast launcher](../GUIDE.md#start-working-before-history-finishes) fetches the tip commit and trees, then requests batches of unique file objects in parallel. The verified checkout has a real index and can accept a commit immediately. The worker downloads independent history ranges into temporary storage and imports remote branches and tags while leaving HEAD, the index and local edits alone. Until then, other Git clients see a shallow repository. A history command such as `git log` through TachyonGit waits for the worker.

## What took the time?

Git’s Trace2 events put the stock checkout region at **0.44 seconds out of 85.79** on git/git. The first pack bytes were visible at 2.59 seconds and the pack first reached its final size at 85.33 seconds. Receiving, inflating and indexing overlap. The evidence points to the pack pipeline as the main opportunity. Eliminating all checkout time would save only about half a percent here.

| Repository | Files | Reachable objects | Stock checkout | Stock MiB | Synchronous MiB | Ready MiB | Background final MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| git/git | 4,882 | 427,041 | 0.44 s | 316.8 | 259.9 | 13.5 | 273.8 |
| curl/curl | 4,900 | 304,861 | 0.36 s | 132.1 | 123.4 | 5.6 | 128.5 |
| golang/go | 16,825 | 740,436 | 1.69 s | 473.4 | 469.3 | 39.9 | 509.6 |

MiB values measure pack files on disk. Samples can include temporary data, buffering, replay and a background download already in progress. They do not measure exact network traffic. Checkout is Git’s `unpack_trees` region. The stock and synchronous clones included all branches and tags at exit without a prior repository, shared object store or postponed fetch.

![On-disk pack growth during four complete git/git clones](full-progress.png)

For **100×** on git/git, the full command would have to finish in 0.858 seconds. Sending just the synchronous run’s 259.9 MiB of pack data that quickly would require about 303 MiB/s, even with zero setup and validation costs. The first nonempty pack sample in that run was at 2.32 seconds. A different transfer format or server-side work could change that budget.

## Which experiments helped?

- **Split history at release boundaries.** An earlier eight-connection build took 40.68 seconds on git/git. A queue of 16 independent ranges across up to eight connections plus connectivity checks during indexing took 35.09 seconds. These changes were tested together. Go still needed a separate connectivity walk. Repositories without useful release boundaries may use one pack.
- **Allow thin packs across ranges.** This git/git trial took 59.90 seconds, with 320.5 MiB of HTTP response data and 390.6 MiB of final packs after repairing external delta bases. Independent packs performed better here.
- **Reuse identical files within a new checkout on APFS.** For 192 copies of one 2 MiB blob, median checkout time over five rotated trials was 267.3 ms for Git, 184.7 ms for native writes and 21.0 ms for APFS copies (12.73× versus Git). The first APFS trial took 250.3 ms versus 246.9 ms for Git. This synthetic local test reused packed input, with no disk cache flush. It measures checkout alone.

### Why use a parallel history worker?

The first implementation ran a single `git fetch --unshallow --atomic --tags` in the background. It gave a quick prompt but took longer than a stock full clone on every repository. The parallel worker improved total time on all three at the cost of transferring some tip data twice and requiring temporary disk space. For the fastest complete history, use the synchronous client.

| Repository | Single fetch, files ready | Single fetch, complete | Parallel worker, complete |
| --- | ---: | ---: | ---: |
| git/git | 4.55 s | 135.01 s | 45.97 s |
| curl/curl | 2.70 s | 52.31 s | 26.48 s |
| golang/go | 11.61 s | 172.15 s | 86.98 s |

## How much did parallel file downloads help?

These additional runs use the same `git clone --depth=1 URL repo` arguments in all three columns. They isolate the snapshot phase. No background job runs here. The one-connection client requests a single pack. The parallel client first requests the commit and trees, then distributes the file objects across four connections. This comparison measures the whole change in request strategy, including the extra round trip.

| Repository | Stock Git | One connection | Four connections | One / four | Stock / four |
| --- | ---: | ---: | ---: | ---: | ---: |
| git/git | 7.12 s | 6.84 s | 4.38 s | 1.56× | 1.63× |
| curl/curl | 3.08 s | 2.52 s | 2.27 s | 1.11× | 1.36× |
| golang/go | 11.77 s | 15.60 s | 10.42 s | 1.50× | 1.13× |

These are medians of three trials per cell with rotating order. Each of the [27 fresh snapshots](snapshot-results.json) passed offline checks for a depth-one boundary, clean files, matching index and tree, and a full object check. During the second round the helper was rebuilt with a change confined to deferred history fetches. That code path was disabled throughout this experiment. The raw data records both builds.

## Checks and limits

The full-clone and background comparisons are **single trials** of each method on fresh directories, grouped by development build. GitHub load, network conditions and concurrent local work varied. The JSON includes timestamps, build hashes for TachyonGit and the exact commands. Results describe these runs, with no estimate of variance for full clones. The [earlier benchmark series](RESULTS.md) has repeated trials for other builds and workloads, including large shallow and sparse trees.

Stock and synchronous times end at process exit. Background totals run from clone launch through a clean `status` and a `log -1` that waits for completion if necessary. Independent validation ran outside those timers. With protocols and lazy fetching disabled, Apple Git ran `fsck --full`, checked clean status, and matched the SHA-256 digests of sorted reachable object IDs, refs and index entries. HEAD, tree, branch, upstream, origin and refspec also matched. All completed full-history trials were free of shallow boundaries, promisor packs and alternates.

The [offline worker tests](../tests/history.py) also exercise edits, commits while the worker is running, concurrent waiters, changed fetch settings and retries. Unsupported Git operations still use installed Git. These custom network trials complement Git’s [performance suite](https://github.com/git/git/tree/master/t/perf). See [protocol v2](https://git-scm.com/docs/gitprotocol-v2) for fetch negotiation and [Git’s fetch documentation](https://git-scm.com/docs/git-fetch) for shallow history.

[Full trials](full-results.json) · [Parallel worker](parallel-results.json) · [Single fetch](background-results.json) · [APFS trials](apfs-results.json) · [Run new measurements](../README.md#live-github-trials)

To verify these datasets and regenerate the report and charts, install Pillow and run the following commands from the project root.

```sh
python3 benchmarks/full_report.py
python3 benchmarks/full_chart.py
python3 benchmarks/ready_chart.py
```
