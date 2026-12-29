# Clone runtime on Apple silicon

The tuned FTLC build finished ahead of the v0.1.0 configuration in all 24 local clone comparisons. The same changes helped the Clang build by a similar amount.

| Workload | v0.1.0 | Original FTLC | Tuned FTLC | Tuned Clang | Time saved vs v0.1.0 |
|---|---:|---:|---:|---:|---:|
| Git source snapshot, 4,723 files | 536.5 ms | 532.9 ms | 426.7 ms | 430.7 ms | 20.5% |
| Depth one, 12,000 files | 948.1 ms | 945.2 ms | 799.8 ms | 813.1 ms | 15.6% |
| Full history, 64 commits | 278.6 ms | 277.9 ms | 215.2 ms | 212.3 ms | 22.7% |

These are medians of eight measured rounds per build on an M2 Pro with APFS. The order rotated after a warmup. Each run used a fresh destination and real Git protocol v2 over localhost. The client had to complete native indexing and checkout. Git verified the resulting objects, file contents, modes, index and history outside the timed interval. Public network latency, TLS and hosted runners were outside this test.

The first input was a single commit generated from Git v2.54.0 without attribute files. The second contained 12,000 generated paths and used four parallel blob batches. The third contained 64 binary files changed across 64 commits with 4,002 packed deltas. Full clones waited for all history.

All four builds used FTLC 0.5.2 for the CLI. The release configuration and tuned Clang control used Apple Clang 21 for the engine. Both FTLC configurations used FTLC for the entire client. A test-only adapter redirected the fixture URL to 127.0.0.1. All builds used `-O3`.

## What changed

The client checks which Git configuration keys are present before running URL-specific lookups. It can now write files in the private staging directory while Git updates refs and checks connectivity. Checkout creates sibling directories concurrently. The pack indexer starts large delta bases earlier and uses a smaller connectivity table for small packs.

Standalone indexing of the 12,000-file pack improved from 25.28 ms to 17.04 ms. The delta-heavy pack alone regressed from 40.18 ms to 41.94 ms, even as the full clone improved. These results measure this Mac only.

[Trial times in milliseconds](runtime-samples.json) · [Build options](../GUIDE.md#build-on-apple-silicon)
