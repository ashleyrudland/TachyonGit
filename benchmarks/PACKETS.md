# Checkout during pack transfer

**2.84× faster overall across 20 repositories.** The experimental client won 40 of 40 pairs against `actions/checkout@v7.0.1`. Total time fell from **719.38s to 253.22s** (64.8% less). The median paired speedup was 2.23×. Including toolchain setup and compiling on each runner, the total was 297.25s, or 2.42×.

[Verified runner data](ftlc-linux/packets.json) · [Workflow run](https://github.com/ashleyrudland/TachyonGit/actions/runs/52510563756) · [Benchmarked revision](https://github.com/ashleyrudland/TachyonGit/commit/f077a84a77bef93c6f45234349001e270bbe487c)

![Checkout times and speedups on all 20 projects](packet-comparison.svg)

## Distance to 10×

The fastest project average was **3.99×** on Node.js. The best individual pair was **4.70×** on the Linux kernel. None of the 40 pairs reached 10×.

The total budget for 10× was **71.94s**. This version would need to cut a further **181.28s** (71.6%). Estimated elapsed time through the last response summed to **189.22s** and exceeded the individual budget in 40 of 40 trials. At those response times, even zero work after the last byte would cap the aggregate speedup around 3.80×.

Each job's estimate uses `fetch-and-index` minus `after_last_response`, based on the helper’s HTTP completion timestamps. This interval includes local work between requests. Concurrent requests overlap, so adding their individual durations would overcount.

| Measured across 40 candidate runs | Total |
| --- | ---: |
| Through last response, estimated | 189.22s |
| Remaining indexing, conversions and writes inside fetch | 36.78s |
| Remaining checkout and status | 19.75s |
| Initialization, refs, connectivity, publication and Action overhead | 7.46s |

The 30 multi-pack runs achieved 2.92× overall against stock. Across 448 packet indexes, the client processed **960,594 ordinary blob occurrences** before their readers were sealed. This counts completed callbacks, including repeated IDs, and can include a short interval after HTTP returns. It is not a count of distinct files. The 10 small single-pack runs achieved 1.26×. The project sets differ, so these figures cannot establish which strategy wins on the same project.

## All 20 projects

Times are means of two complete depth-one checkouts per client. Speedup divides the sum of stock times by the sum of TachyonGit times for that project. Each link points to the tested revision.

| Repository | Checkout v7 | TachyonGit | Speedup |
| --- | ---: | ---: | ---: |
| [nodejs/node](https://github.com/nodejs/node/tree/10b07523e8210e8f9c1d1616dbb953de45321284) | 19.37s | 4.85s | 3.99× |
| [llvm/llvm-project](https://github.com/llvm/llvm-project/tree/3e65eb793b19e7466b43489cb47d6fe67eaed7e5) | 69.31s | 19.55s | 3.54× |
| [python/cpython](https://github.com/python/cpython/tree/804bc649354ba0f329cfe0eaf5ce9fe8ac24fcd7) | 7.06s | 2.02s | 3.50× |
| [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes/tree/61b3841fb8dc311affbbc448a5a98760ee44a363) | 13.10s | 3.84s | 3.41× |
| [rust-lang/rust](https://github.com/rust-lang/rust/tree/4b4d4d6630cb999974c5479934ccf4a291f4831f) | 11.97s | 3.85s | 3.11× |
| [chromium/chromium](https://github.com/chromium/chromium/tree/9bff27d2d940e622c181f9c9c62cdff0d3118e18) | 142.11s | 48.76s | 2.91× |
| [oven-sh/bun](https://github.com/oven-sh/bun/tree/57894d8535dba76dec6ce1576c0c235f95ba8ed1) | 20.63s | 7.42s | 2.78× |
| [ruby/ruby](https://github.com/ruby/ruby/tree/921363968011f96d693a7ad9d883724a0465015e) | 5.75s | 2.08s | 2.77× |
| [torvalds/linux](https://github.com/torvalds/linux/tree/ec4bfec84a86f7dc056c3d44d7bf27e394e2c2d7) | 31.00s | 11.31s | 2.74× |
| [golang/go](https://github.com/golang/go/tree/d8a24c1c9c551029d7e96bede05c9824b3d5a9aa) | 6.91s | 2.80s | 2.47× |
| [react/react](https://github.com/react/react/tree/599f5cd016e136d27f191af4312be13d20284397) | 2.92s | 1.42s | 2.06× |
| [git/git](https://github.com/git/git/tree/b8df996a24bc06948c56486b388fbc1434fcb18b) | 4.11s | 2.04s | 2.02× |
| [microsoft/TypeScript](https://github.com/microsoft/TypeScript/tree/89f33179f4362995cc4a9d523e49493f52127b31) | 5.83s | 3.00s | 1.94× |
| [microsoft/vscode](https://github.com/microsoft/vscode/tree/ad79150669ec7bdb26575cddb46783b9c3595d87) | 8.88s | 5.57s | 1.59× |
| [denoland/deno](https://github.com/denoland/deno/tree/5dc81de6790f4e801eb44cc78f2a313ed11b31f7) | 3.19s | 2.11s | 1.51× |
| [vuejs/core](https://github.com/vuejs/core/tree/79fb253e7fc416c8d38f2473cec57aa9527a74df) | 0.84s | 0.58s | 1.43× |
| [nginx/nginx](https://github.com/nginx/nginx/tree/410864a114420b6bed8963cc57c7c237c224ea66) | 1.24s | 0.91s | 1.36× |
| [redis/redis](https://github.com/redis/redis/tree/3e14ddad960a2a723c627213a90282323c12d03a) | 1.79s | 1.46s | 1.23× |
| [Homebrew/brew](https://github.com/Homebrew/brew/tree/d6042f0e8dd1094cda2685bdfca8d202c6043e5a) | 1.82s | 1.49s | 1.22× |
| [curl/curl](https://github.com/curl/curl/tree/9f00bb2688d110a16cc801ea4619be9b826dbfe6) | 1.86s | 1.55s | 1.20× |

## Do warm HTTPS connections help?

A [separate Linux kernel transfer experiment](https://github.com/ashleyrudland/TachyonGit/actions/runs/52511083567) tested the same 16 Git protocol requests across eight lanes. Each lane either launched a new curl process for the next request or used `curl --next` in the same process. The latter halved new connections from 16 to 8. We reversed the order for the second pair.

| Transfer only | Separate curl processes | Reuse connections |
| --- | ---: | ---: |
| Pair 1 | 6.70s | 8.27s |
| Pair 2 | 26.95s | 15.49s |
| Mean | 16.82s | 11.88s |

The mean favored reuse by 1.42×, but the winner changed between pairs and the last run was much slower. This diagnostic also changes process startup costs. It measured response downloads only, then [independently indexed and checked](connection_trial.py) all 64 packs against the requested object IDs. These [measurements](ftlc-linux/connections.json) are excluded from the checkout chart. The tested static Linux client still launches curl per request.

To repeat the diagnostic, use `variant=connections`, `suite=all`, `samples=1` and `project=torvalds/linux` in the same workflow.

## What changed

The [C++23 packet reader](../src/fast_index.cpp) follows the private pack file while the network thread appends Git sideband data. A 128 KiB read window feeds a persistent inflater. The writer can place a complete ordinary blob at all matching paths as soon as its object ID checks out. Delta families are resolved after transfer. The raw pack doubles as the queue, so a slow filesystem does not require storing a second expanded copy of the repository in memory.

Up to eight requests run concurrently. A network slot becomes available when the response ends, even while another worker is still checking a pack trailer, resolving deltas or constructing its index. At most one additional wave can be in progress. A separate test below measures the effect of keeping actual HTTPS connections open.

For small projects we also tried skipping the metadata round trip. The experiment used the [prior run’s response sizes](ftlc-linux/stream.json) to pick one complete depth-one pack for projects at or below 8 MiB. That covered nginx, Vue, Redis, Homebrew and curl. The other 15 projects requested trees first and used the packet reader for blob packs. Only a size hint came from the prior measurement. No files, Git objects, credentials or prior checkouts were reused.

The [test fixture](../tests/fused.py) holds every blob response mid-transfer until it sees a byte-identical file in the private staging directory. The destination and index must still be absent. The test also interrupts a response and damages a pack trailer. The client joins the old reader before truncating a file for retry. Rejected native packs go back through Git's indexer and speculative checkout is discarded. Only verified results can reach the final destination.

## How to read the results

Each pair ran on a fresh GitHub-hosted Ubuntu 24.04 x64 runner against the same immutable commit. Each project ran twice, once in each order. Both clients produced a detached, complete depth-one checkout, with no deferred downloads or shared repository cache. This measures the public, pinned Action case. A full-history clone has a different workload.

The timer brackets the Action step, including step transitions, client startup, checks inside the client and publishing the worktree. This experimental Action uses a bundled client. The workflow built the C++23 CLI and I/O helper with FTLC before either timer started. The chart also shows the result charging bootstrap and compilation to TachyonGit. System curl handles HTTPS, and Git handles delegated operations and independent verification.

[Offline checks](actions_trial.py) compared HEAD, refs, shallow boundary, index, tracked paths, tree and origin, required clean status, rejected persisted credentials and alternate or partial object stores, and ran `git fsck --full` on both results. Those independent checks and runner provisioning are outside the timer. Two trials per repository show order effects and runner variability but do not establish a stable ranking. The timings compare whole implementations and cannot isolate a compiler or packet-reader speedup on their own.

## Reproduce

Use GitHub CLI authentication. The original run used the experiment branch at the revision linked above. The workflow resolves current public tips, so a later run may use different commits. Exact measured revisions are in the published JSON.

```sh
gh workflow run benchmark.yml --ref codex/linux-ftlc-checkout-lab -f suite=all -f variant=packets -f samples=2
# Set RUN to the completed run's ID.
gh run download "$RUN" --pattern 'pair-*' --dir "build/$RUN"
python3 -B benchmarks/ftlc_report.py "build/$RUN" --run-id "$RUN" --samples 2 --output build/packets.json
python3 -B benchmarks/packet_chart.py build/packets.json build/packet-comparison.svg
```

Starting with v0.3.0, eligible multi-lane checkouts use the packet reader by default. To trace it with an [installed client](../GUIDE.md#install-a-release), run the following command.

```sh
TACHYON_TRACE=1 tgit clone --depth=1 --no-tags https://github.com/git/git.git
```
