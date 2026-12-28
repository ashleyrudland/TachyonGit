# Cold GitHub clones on Apple M2 Pro

This earlier benchmark series used the four-connection client. See the [new full-clone and background results](FULL.md) for the updated implementation.

**28 December 2026** · macOS 27.0.1 · Apple M2 Pro, 8 performance and 4 efficiency cores · 32 GiB · case-insensitive APFS · Apple Git 2.54.0 · FTLC 0.5.2 and Apple Clang 21

**No like-for-like clone reached 100×.** The biggest reduction in data came from asking for individual Git objects when a task needed one path. The full Git clone used independent history ranges and returned a complete offline repository.

## Before and after

![Cold GitHub clone time comparisons](clone-times.png)

Both columns show the median of three fresh GitHub clones using identical arguments. These timings include command startup, transfer, indexing, ref setup and the requested checkout through process exit. Speedup is stock time divided by final time. A negative saving means the final build took longer.

| Repository and mode | Paths at HEAD / checked out | Stock Git | Final build | Speedup | Time saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Git · full history | 4,882 | 102.12 s | 48.36 s | 2.11× | 52.6% |
| VS Code · depth one | 21,772 | 34.45 s | 23.21 s | 1.48× | 32.6% |
| Rust · depth one | 65,761 | 22.83 s | 15.54 s | 1.47× | 31.9% |
| Linux · depth one, no checkout | 98,444 / 0 | 97.99 s | 88.63 s | 1.11× | 9.5% |
| Git · sparse | 4,882 / 532 | 3.11 s | 1.65 s | 1.88× | 46.8% |
| VS Code · sparse | 21,772 / 30 | 2.32 s | 1.45 s | 1.60× | 37.6% |
| Linux · sparse | 98,444 / 18 | 25.08 s | 2.04 s | 12.31× | 91.9% |

A single path count means the entire worktree was requested. Ordinary depth-one runs include all files at the tip. Linux with no checkout still receives the entire tip's objects. The sparse rows use exactly `--sparse --depth=1 --filter=tree:0` on both sides. Sparse results describe a root-only worktree.

Linux had 13 case-colliding path pairs on this volume. Stock Git finished a depth-one worktree in 119.49 seconds with a collision warning and a dirty checkout. The harness excluded that result. No complete Linux worktree speedup is claimed.

## Repeatability

All times below are in seconds. The earlier four-connection build used platform SHA-1 for object hashes. The final build adds SHA1DC, stricter config handling, extra clone flags, interrupt cleanup and on-demand path support. Only the final build is included in the speedup column above. No attempt was made to control the remote server, CDN, Wi-Fi or other activity on the Mac.

| Repository and mode | Stock samples | Final samples | Earlier build samples |
| --- | ---: | ---: | ---: |
| Git · full history | 102.12, 118.49, 97.69 | 48.36, 67.72, 45.88 | 61.35, 56.80, 46.31 |
| VS Code · depth one | 40.94, 34.45, 30.98 | 23.21, 25.28, 17.73 | 25.10, 21.94, 24.00 |
| Rust · depth one | 23.36, 22.83, 17.59 | 17.90, 13.68, 15.54 | 19.33, 16.64, 13.74 |
| Linux · depth one, no checkout | 95.44, 97.99, 102.95 | 179.00, 88.63, 74.87 | 56.27, 66.82, 49.79 |
| Git · sparse | 3.39, 3.11, 2.93 | 1.95, 1.65, 1.33 | 1.94, 1.71, 1.67 |
| VS Code · sparse | 2.47, 2.27, 2.32 | 1.45, 1.38, 1.54 | 1.98, 1.25, 1.33 |
| Linux · sparse | 25.08, 25.42, 2.65 | 1.72, 2.04, 4.33 | 1.83, 1.93, 2.00 |

The Linux sparse stock times ranged from 2.65 to 25.42 seconds. Two slow stock runs drive that median. The first final-build Linux run without a checkout took 179 seconds, including 70.43 seconds waiting for the first refs. All these observations are retained. Trials were grouped by executable for the repeat runs. The first-file experiment below alternated clients. Treat the ratios as observations on one machine and connection.

## How much data changed?

Stored Git pack sizes in MiB exclude indexes, worktree files, TLS and HTTP overhead. History partitioning can change GitHub's delta choices. Independent blob batches can also use more bytes than one pack.

| Repository and mode | HEAD | Stock MiB | Final MiB |
| --- | --- | ---: | ---: |
| Git · full history | `b8df996a24bc` | 316.80 | 254.27 |
| VS Code · depth one | `360f08fd4073` | 96.70 | 98.06 |
| Rust · depth one | `543beefebe9b` | 49.96 | 52.00 |
| Linux · depth one, no checkout | `ec4bfec84a86` | 292.85 | 304.05 |
| Git · sparse | `b8df996a24bc` | 2.37 | 2.37 |
| VS Code · sparse | `360f08fd4073` | 1.24 | 1.25 |
| Linux · sparse | `ec4bfec84a86` | 3.35 | 3.35 |

**What 100× would require for Git's full history.** The target is 1.02 seconds from launch to a usable checkout. At the observed 254.27 MiB of final pack data, even spending the entire budget on transfer requires 249 MiB/s of payload. That leaves no extra time for startup, server work, verification or checkout. This estimate applies to the measured pack representation. It explains why optimizing the local indexer alone cannot close the gap on this connection.

## Reading one file without a checkout

Three alternating pairs each ran the same two commands with an empty destination. This experiment used a separate build with on-demand lookup enabled. Neither client knew the path at clone time. Both returned the same 6,034-byte README. A separate offline read with stock Git verified the file after timing.

```sh
git clone --quiet --depth=1 --no-checkout --filter=tree:0 https://github.com/torvalds/linux.git linux
git -C linux show HEAD:README
```

| Median measurement | Stock Git | TachyonGit |
| --- | ---: | ---: |
| Clone alone | 0.718 s | 0.640 s |
| Clone through final README byte | 3.205 s | 1.383 s |
| Stored pack bytes after reading | 3,179,997 | 5,068 |

On-demand projection delivered the file **2.32× faster** and used **627× fewer pack bytes**. With the optional `TACHYON_PREFETCH=README` hint in a separate earlier experiment, the median through the first file was 1.36 s versus 4.38 s for stock. That experiment supplied the candidate with the path in advance.

**Where the 100× threshold changes.** The stock depth-one Linux clone without a checkout took 97.99 s to get all tip objects. Adding `--filter=tree:0` gave a 0.64 s TachyonGit startup, a 153× change in time to a commit-only repository. Stock Git also reached 0.72 s with that filter. This changes the data available locally and shifts work to subsequent reads. It does not demonstrate a 100× implementation speedup.

## Pack indexing in isolation

Three paired process runs per downloaded pack, alternating execution order. Each wrote a fresh index. All 12 candidate indexes matched stock Git byte for byte. The native indexer used SHA1DC for object IDs. OS page caching was allowed, and concurrent clone runs could affect timing. These measurements exclude downloads and worktree creation.

| Input | Objects | Git index-pack | Native indexer | Speedup |
| --- | ---: | ---: | ---: | ---: |
| vscode | 25,975 | 1.666 s | 0.224 s | 7.44× |
| git | 427,041 | 8.558 s | 2.800 s | 3.06× |
| linux | 104,167 | 6.110 s | 0.800 s | 7.63× |
| rust | 68,822 | 1.465 s | 0.178 s | 8.23× |

Four checkout workers gave the lowest median in a separate local Git read-tree test. On VS Code, 1 / 4 / 8 workers took 2.76 / 1.54 / 1.68 seconds. On Rust they took 6.44 / 3.36 / 3.65 seconds. These measurements informed the Git checkout fallback.

## How to audit the numbers

Each network trial started without a previous repository, alternates, or a local object cache. Git independently compared HEAD, branch, upstream, origin, refspec, refs and symbolic targets, shallow boundaries and a digest of all staged modes, paths and object IDs. Sparse trials also checked skip-worktree bits, tracked paths, patterns and promisor configuration. No-checkout trials required an empty worktree and absent index. Validation ran outside the timer with lazy fetching disabled. A connectivity check is lighter than a full byte-by-byte fsck. All final rows required a native completion trace. Some Git plumbing, including checkout for complex attributes, still runs on this path.

The workloads adapt ideas from Git's [p0006 checkout](https://github.com/git/git/blob/b8df996a24bc06948c56486b388fbc1434fcb18b/t/perf/p0006-read-tree-checkout.sh), [p5302 index-pack](https://github.com/git/git/blob/b8df996a24bc06948c56486b388fbc1434fcb18b/t/perf/p5302-pack-index.sh) and [p5600 partial clone](https://github.com/git/git/blob/b8df996a24bc06948c56486b388fbc1434fcb18b/t/perf/p5600-partial-clone.sh) tests. Those upstream tests run locally. This project's GitHub network harness uses its own commands and validation.

[Run instructions](../README.md#verify-and-benchmark) · [Clone samples](clone-results.json) · [On-demand reads](on-demand-results.json) · [Prefetch trials](path-results.json) · [Indexing trials](pack-results.json) · [Checkout diagnostics](checkout-results.json)
