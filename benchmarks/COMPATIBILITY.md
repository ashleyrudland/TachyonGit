# How closely did TachyonGit match Git 2.54.0?

**Five of 33,753 shell-test outcomes differed in the concurrent run. All five matched on repeat.** Both binaries still had unexpected failures. The results support compatibility for the exercised commands. They do not establish full 1:1 behavior or a standalone replacement for Git.

[Per-case outcomes and retries](upstream-comparison.json) · [Reproduce the tests](../tests/upstream/README.md) · [Clone benchmarks](LARGE.md)

## Main Linux run

Both binaries ran all 1,042 numbered shell scripts from [Git v2.54.0](https://github.com/git/git/tree/v2.54.0/t) on 28 December 2026. Each script produced a complete test plan. The comparison checked case numbers, names, outcomes, plans, exit status and whole-suite skip reasons. Git's own test counters agreed with the saved TAP output for every script.

| Outcome | TachyonGit | Stock Git |
| --- | ---: | ---: |
| Passed | 32,981 | 32,986 |
| Unexpected failures | 14 | 9 |
| Known upstream breakages | 381 | 381 |
| Skipped individual cases | 377 | 377 |
| Total numbered cases | 33,753 | 33,753 |
| Whole scripts skipped before numbering | 48 | 48 |

Of the 33,753 case outcomes, 33,748 matched. This includes matching skips, known breakages and shared failures. The original run took 821 seconds for TachyonGit and 637 seconds for stock Git. They ran concurrently and one timed-out request stalled, so these durations cannot measure clone speed.

**Clone and related scripts** in the t5600–t5621 group matched across all 450 cases. There were 444 passes, five skips, one known detached-HEAD breakage and zero unexpected failures per binary. The 2 GiB bare and working-tree clones both passed.

## What failed, and what changed on repeat?

| Upstream case | Concurrent run | Follow-up |
| --- | --- | --- |
| t4205 #122 and #124, large commit setup and error handling | Failed only on TachyonGit | Passed on both when run serially on Linux and macOS. |
| t5551 #42 and #44, HTTP trace and authentication | Failed only on TachyonGit | Apache timed out servicing the local fixture. Both passed in a fresh run with one script per binary. |
| t5559 #42, HTTP/2 trace | Failed only on TachyonGit | After Apache timed out, the local request remained blocked for over four minutes. We terminated its stuck server and client processes so the script could continue. Both passed on repeat. |
| t4205 #123, formatting a 2 GiB message | Failed on both | Still failed on both in the 8 GiB Linux VM. Each isolated run recorded one out-of-memory kill. Both passed on the 32 GiB Mac. |
| t1517 #142 and #143, GUI help | Failed on both | Both reproduced the Tk error when started without a display. |
| t5540 #18 and t5550 #15, #16 and #20, HTTP authentication | Failed on both | Repeated on both. Ubuntu libcurl removed credentials from the effective URL. A loopback server returned HTTP 200 with zero redirects, yet stock Git reported a redirect when the URL included a username. |
| t5551 and t5559 #56, tag following | Failed on both | The optional 100,000-tag fixture leaves a file called `tags`. The later `git init tags` needs a directory at the same path. Both passed with Git's default long-test setting. |

All six affected scripts were repeated with one job per binary. The three GUI and HTTP authentication scripts matched across 453 cases, the two smart HTTP scripts across 114, and the oversized-message script across 125. These repeats retained the expensive test settings and matched on all **692** outcomes, with nine shared failures. A separate run of those six scripts without the optional expensive cases matched across 690 outcomes, with six shared failures. The latter image omitted the contrib subtree executable, which also removes two dynamic help checks. Retries never replace a first-run result.

## Further coverage

| Test group | Result |
| --- | --- |
| Upstream Git C unit tests | 234 of 234 passed across 26 registered suites on Linux and macOS. A separate Linux build registered the additional `u-reftable-record.c` suite omitted from the default Makefile. All 13 passed. |
| [Historical Git interoperability](interop-results.json) | 12 of 12 passed on each side. Nine use the selected current client. Three use historical binaries alone. |
| [Root worktree and repository ownership](root-results.json) | Both passed all 92 checks in disposable Linux containers. These two scripts had skipped in the ordinary unprivileged run. |
| Contributed subtree and diff-highlight scripts | Both passed 85 cases with two known breakages. Git's test lint, chainlint and Meson script inventory checks passed. |
| [Mac clone comparison](mac-upstream-verification.json) and supplemental scripts | The first 17 scripts matched on 387 cases. Five additional t56xx scripts exercised alternates, backfill and the 2 GiB clone. Across both groups each binary had 434 passes, two skips, one known breakage and zero unexpected failures. The Mac helper build omitted HTTP, covered separately on Linux. |
| Additional Mac checks | Both passed 28 Unicode-name cases, two case-insensitive merge cases and 66 file-monitor cases. One Unicode issue is a known breakage and two monitor cases require Windows. The file monitor required access to macOS events and short socket paths. |
| TachyonGit's own offline tests | Passed on Apple silicon and Linux ARM64, and on Linux x86-64 under emulation. The suite includes 75 CLI comparisons, 31 pack regressions, 18 graph tests, end-to-end clone and checkout fixtures, interrupted operations, local edits and background history completion. |

The 48 whole-script skips in the main run include 37 Perforce scripts, three Windows-only scripts, two permission-sensitive scripts, three filesystem or monitor scripts, and one each for JGit, Rust-enabled Git and a different Subversion version. The two permission-sensitive scripts and three filesystem or monitor scripts were run separately where their prerequisites were available. The JSON records the complete skip list. The test matrix does not cover every build option, platform, external service or optional dependency.

### Release verification on macOS

We reran all 22 clone scripts in the t5600–t5621 group against the [published v0.1.0 installer](https://github.com/ashleyrudland/TachyonGit/releases/tag/v0.1.0) and Apple Git 2.54.0. Both had 434 passes, two individual skips, one known breakage and no unexpected failures. The HTTP-only script skipped on both. The two 2 GiB clone cases passed. This repeat covers the clone group. The full Linux shell and unit results above are from the earlier development build.

## What was actually tested?

The Linux test image used Ubuntu 24.04.5 ARM64, libcurl 8.5.0-2ubuntu10.18 and the same upstream Git 2.54.0 build for the control and backing executable. Each binary had its own container with loopback networking only. Six scripts per container ran concurrently. HTTP, git-daemon, svnserve, long tests and the optional 2 GiB clone were enabled. The original image exposed a second Git version when Apache cleared the environment. We aligned both paths to 2.54.0 in the containers and restarted the entire comparison. The host Git installation was untouched.

The runner checked which executable handled `git` and routed nested invocations through an executable overlay. Git's dashed helpers and C library unit tests still use upstream Git code. Local URLs, custom test settings and unsupported commands frequently cause TachyonGit to delegate. The upstream tests do not exercise the optimized public-GitHub transport or the optional early return in the same way as real GitHub clones. The [project fixtures](../tests/integration.py), [history checks](../tests/history.py) and [verified network trials](LARGE.md) cover those paths separately. An early-return checkout is shallow until history completes. A different installed Git can also change behavior.
