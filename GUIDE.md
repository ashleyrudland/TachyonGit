# TachyonGit

TachyonGit is an experimental C++23 client for public GitHub repositories. Its default `git clone` waits for all history and a usable checkout. The optional `fast/git` launcher returns as soon as the current files are ready, then finishes history in the background. Both use an empty destination, with no repository mirror, shared object store or previous checkout.

[Packet engine timings](benchmarks/PACKETS.md) · **[v0.2.0 on 20 repositories](benchmarks/ACTIONS.md)** · [Mac clone measurements](benchmarks/desktop-v0.2.0.json) · [Git compatibility results](benchmarks/COMPATIBILITY.md) · [Earlier desktop trials](benchmarks/LARGE.md) · [Weekly project activity](benchmarks/POPULARITY.md)

## Install a release

The [installer](install.sh) supports macOS 14+ and Linux on arm64 and x86-64. It needs Git, curl, tar and either `sha256sum` or `shasum`. The Linux executables are statically linked and use `/usr/bin/curl` for HTTPS. Both architectures were tested on Ubuntu 24.04. The Mac package is ad-hoc signed and has no Apple notarization.

```sh
curl -fsSL https://raw.githubusercontent.com/ashleyrudland/TachyonGit/v0.3.0/install.sh -o install-tgit.sh
less install-tgit.sh
sh install-tgit.sh --git
export PATH="$HOME/.local/bin:$PATH"
command -v git
tgit --version
```

The script verifies the archive against its release checksum, tests the binaries and installs into a versioned directory under `~/.local/lib/tachyongit`. It leaves shell profiles and system Git alone. Omit `--git` to install just the `tgit` command. Use `--prefix /absolute/path` to choose another prefix. The default backing executable is `/usr/bin/git`. To use another installation, export `TACHYON_GIT` with its absolute path before changing PATH.

To bypass the client, use `TACHYON_DISABLE=1 git ...` or invoke your backing Git directly. To remove the optional shim, check that `readlink "$HOME/.local/bin/git"` prints `tgit`, then unlink that symlink. Remove the `tgit` symlink and its versioned directory when no background download is running.

## GitHub Actions

```yaml
permissions:
  contents: read
steps:
  - uses: ashleyrudland/TachyonGit@v0.3.0
    id: checkout
    with:
      persist-credentials: false
  - run: echo "Fetch mode was ${{ steps.checkout.outputs.mode }}"
```

The composite action forwards the [checkout v7.0.1](https://github.com/actions/checkout/tree/v7.0.1) inputs. The official Action owns authentication, final branch selection and post-job cleanup. The usual `commit` and `ref` outputs are preserved. The `mode` output reports `native` or `fallback` for the fetch. The `worktree` output reports `native` when TachyonGit prepared the files and index, and `git` when Git populated them.

The fast path requires a fresh GitHub-hosted Linux x64 or ARM64 destination, HTTPS on github.com and a pinned depth-one commit. A normal push supplies the commit automatically. For another public repository, specify its full 40-character SHA as `ref`. Only the nested checkout step sees the adapter. It checks the Linux archive against a SHA-256 digest pinned in the Action. The client receives no workflow credentials. It requests public objects anonymously and prepares a private checkout with up to eight download lanes.

The adapter installs verified packs, files and index without replacing the runner's Git configuration or HEAD. With custom worktree settings or filter attributes, Git writes the files from the downloaded packs. If anonymous access fails, the official Action uses its authenticated Git fetch. A fallback after a failed transfer can add time. Set `TACHYON_DISABLE=1` on the Action step to use stock Git throughout.

Full history (`fetch-depth: 0`), named branches without a known commit, SSH, tags, LFS, filters, sparse checkout, submodules and other runner platforms use the official fetch. The action never postpones history beyond the requested depth. Performance on CI differs from a full desktop clone because the default checkout already limits history.

To benchmark the released Action using the [original paired method](benchmarks/ACTIONS.md), run the [benchmark workflow](.github/workflows/benchmark.yml) with suite `all` and two samples. It reverses the order for the second sample. Download the artifacts from that run and summarize them locally.

```sh
gh workflow run benchmark.yml --ref v0.3.0 -f suite=all -f samples=2
# Set RUN_ID to the numeric ID after /actions/runs/ in the completed run's URL.
gh run download "$RUN_ID" --pattern 'pair-*' -D "pairs-$RUN_ID"
PYTHONPATH=benchmarks python3 -B -c 'from large import REPOS; print("\n".join(REPOS))' > expected.txt
python3 -B benchmarks/actions_report.py "pairs-$RUN_ID" --samples 2 --expected-repos expected.txt \
  --release v0.3.0 --run-url "https://github.com/ashleyrudland/TachyonGit/actions/runs/$RUN_ID" \
  --json benchmarks/actions-results.json --output benchmarks/ACTIONS.md
python3 -B benchmarks/clone_comparison.py
```

## Build on Apple silicon

Install the Xcode command line tools, Make and Python 3. The build uses the macOS SDK for libcurl, zlib and CommonCrypto. With FTLC already in your path, skip the first command.

```sh
make bootstrap
make -j2
make test
```

The bootstrap script verifies the pinned [FTLC 0.5.2 release](https://github.com/rysana-os/ftlc/releases/tag/0.5.2) and places it under the build directory. The FTLC build for Apple silicon is experimental. `make FTLC=/absolute/path/to/ftlc` selects another installed compiler.

On Apple silicon the default source build uses FTLC for both executables and the bundled [SHA1DC verification library](third_party/README.md). The [Darwin bindings](src/ftlc-macos) import macOS libcurl, zlib and CommonCrypto at runtime. They depend on the arm64 calling convention and FTLC 0.5.2. Use `make ENGINE=system` to build the I/O engine with Apple Clang instead. Keep `tachyon` and `tachyon-io` together.

| Source build | Command line | Network, pack and checkout engine |
|---|---|---|
| Apple silicon | FTLC | FTLC |
| Intel Mac slice | Apple Clang | Apple Clang |
| Linux arm64 and x86-64 | FTLC | System C++ compiler |

The [v0.3.0 packages](https://github.com/ashleyrudland/TachyonGit/releases/tag/v0.3.0) use `ENGINE=ftlc` for both Linux architectures. The default Linux source build uses the system C++ compiler for the helper.

### Universal Mac archive

After bootstrap on Apple silicon, run `tools/package-macos.sh`. It builds and verifies both arm64 and x86-64 slices, packages the executables, the `git` symlink and the SHA1DC license, and writes a SHA-256 checksum. The archive targets macOS 14 or newer. It is ad-hoc signed and has no Apple notarization. Only the Apple silicon slice was run here.

```sh
(cd build && shasum -a 256 -c TachyonGit-macOS-universal.tar.gz.sha256)
tar -xzf build/TachyonGit-macOS-universal.tar.gz -C build
build/TachyonGit/git --version
```

## Try it

Run these commands from the checkout. No installation, global Git configuration change or shell alias is needed.

```sh
build/git clone https://github.com/git/git.git
build/git -C git status
build/git clone --depth=1 https://github.com/microsoft/vscode.git vscode
```

### Start working before history finishes

Use the optional launcher for a plain clone, then run the usual Git commands. To use the familiar `git` spelling, put just the launcher directory on your PATH for the current shell.

```sh
export PATH="$PWD/build/fast:$PATH"
git clone https://github.com/git/git.git example
cd example
git status
git rev-parse --is-shallow-repository
git log -1
```

The client obtains the default branch tip and its trees, downloads the unique file objects in parallel, then verifies and checks out the snapshot. When the prompt returns, the current files and index are local. The repository is shallow until the background worker finishes. Tags and other branches arrive with history. You can edit, build, run `status`, stage changes and make ordinary commits in the meantime. A commit already has the tip it needs as its parent.

TachyonGit waits for the same worker before `log`, `blame`, branch checkouts, `switch`, `merge`, `pull`, `fetch`, `push`, `rebase` and other common history operations. Restoring a file with `git checkout -- path` works immediately. A per-repository lock prevents competing downloads. `git log -1` through this client is a convenient way to wait. Re-run `git rev-parse --is-shallow-repository` to check for `false`. There is no permanent service.

| Set before cloning | When the command returns | How history arrives |
| --- | --- | --- |
| Default `build/git` | Full repository and worktree verified | Synchronous download |
| `TACHYON_WORKTREE_FIRST=parallel` or `build/fast/git` | All current files ready | Parallel history ranges in a private temporary directory, followed by local ref import |
| `TACHYON_WORKTREE_FIRST=background` | All current files ready | A single background Git unshallow fetch |
| `TACHYON_WORKTREE_FIRST=lazy` or `1` | All current files ready | A single Git unshallow fetch on the first recognized history command |

The opt-in applies to a default-branch public HTTPS clone into a new directory. Explicit depth, branch selection, filters, sparse requests, single-branch, no-tags and no-checkout clones keep their requested behavior. For the normal client, the variable only needs to be set for the initial clone. A marker in `.git/tachyon-history` enables future waits or retries. The worker logs to `.git/tachyon-history.log`. If a download fails, the next history command retries with installed Git. The worker uses a noninteractive fetch and leaves local branches, edits and the index alone. The remote can advance between the snapshot and fetch.

The parallel option can transfer some tip data twice and use extra disk space. It verifies a full graph, links its new immutable packs into the same repository, imports remote refs with Git's atomic fetch, and checks connectivity without the shallow boundary before removing it. If the tip moved or import fails, Git retries a conventional unshallow fetch. Ordinary background fetch can also take longer in total than a synchronous clone.

**Compatibility while history is pending.** Stock Git, IDEs and other tools see an ordinary shallow checkout. Automatic waiting requires TachyonGit. It recognizes common commands at the root, in subdirectories and via `-C`. Aliases, some revision expressions, custom repository environments and global options such as `-c` can bypass it. To bypass automatic waiting explicitly, set `GIT_NO_LAZY_FETCH=1`. If the worker has stopped, you can also complete the clone manually with `/usr/bin/git fetch --unshallow --tags origin`. Full clone mode remains the safest choice when other tooling needs the history immediately.

### Read individual files without a worktree

For a task that needs only a few files, ask for a treeless, depth-one clone and read paths on demand.

```sh
build/git clone --depth=1 --filter=tree:0 --no-checkout https://github.com/torvalds/linux.git linux
build/git -C linux show HEAD:README
build/git -C linux show HEAD:kernel/sched/core.c
```

In this mode there is no initial worktree. A file read fetches its ancestors and blob, leaving other subtrees remote. The first lookup needs connectivity. Repeated reads of the same path can use the repository's own objects. For a working tree with just root files, use `--sparse` in place of `--no-checkout`. Use standard `git sparse-checkout set <directory>` to expand it. A complete Linux checkout needs a case-sensitive volume to represent all paths.

To try the normal `git` spelling for one shell command, put the build directory at the front of that command's path.

```sh
PATH="$PWD/build:$PATH" git --version
```

`make install PREFIX="$HOME/.local"` installs `tgit`, `tachyon` and `tachyon-io`. It leaves the system Git executable alone. The version printed by `--version` is the backing Git's version.

## Compatibility

An installed Git is required. The client uses Git for configuration and URL policy, repository templates, reflogs, connectivity checks, sparse-index handling, and any checkout that needs Git's conversion rules. Unsupported commands run via `execv` with the original arguments, standard streams and exit status. This provides broad CLI compatibility while the native implementation covers a subset. The [upstream test report](benchmarks/COMPATIBILITY.md) lists the observed differences, skips and limits of the comparison.

| Operation | Native coverage |
| --- | --- |
| `clone` | Direct public `https://github.com/owner/name[.git]` URL, optional new destination, default SHA-1 branch or named branch, full or depth-one history |
| Clone options | `-q`, `--quiet`, `-n`, `--no-checkout`, `--no-progress`, `--no-local`, `-b`, `--branch`, `--single-branch`, `--no-tags`, `--depth=1`, `--depth 1`, `--sparse` |
| Partial clones | `--filter=tree:0` or `--filter=blob:none` with depth one and either sparse or no checkout |
| Local objects | Common `rev-parse HEAD`, `cat-file -t/-s/-p`, `ls-tree [-r] [--name-only]` invocations at a normal repository root. Loose objects and pack v2 indexes, including OFS and REF deltas |
| Path lookup | `git [-C directory] show HEAD:path` in a shallow treeless GitHub clone. Git formats the result. `GIT_NO_LAZY_FETCH` disables network projection |
| Pack indexing | `index-pack --no-rev-index -o NEW.idx INPUT.pack` for supported self-contained SHA-1 packs |
| Other cases | Installed Git handles SSH, authentication, URL rewrites, other hosts, custom hooks or filters, submodules, uncommon flags, global options and other commands such as add, commit, push and rebase |

Native mode has simpler progress output and stages in a private sibling directory. It publishes the completed directory with a no-replace rename. Catchable interrupts request cleanup. A kill or machine crash can leave a `.tachyon-*` sibling. A native failure may cause a fresh stock Git retry, so inspect the trace when diagnosing slow clones. Git's handling of partial-clone missing objects, template customizations and unusual local config can differ across versions.

## How the clone works

1. Resolve Git settings before contacting the server. Send a protocol v2 `ls-refs` POST directly to public GitHub. A pinned Action can skip discovery.
2. For a full repository with enough numeric release tags, divide the history into ranges. Each range asks for its own tips and excludes a set of boundaries requested by earlier ranges. Up to eight connections take work from a queue, starting with newer ranges. The release parser recognizes names such as `v2.54.0`, `curl-8_11_0` and `go1.24.1`. Every advertised branch and tag is covered. The server sends independent packs without external delta bases. Nonlinear releases can produce overlap.
3. For a depth-one snapshot, request the commit and trees with `blob:none`, enumerate unique blob IDs, and fetch batches on up to four connections by default. A sparse partial clone requests only root blobs. Eligible checkouts decode ordinary blobs and write private files as packets arrive. Another request can start while the previous pack finishes validation and delta resolution. A normal shallow clone receives all blobs before returning.
4. Index each pack using a memory mapping, independent zlib streams and parallel delta families. Verify the pack checksum, object counts, offsets and object IDs, then emit a sorted v2 index. If a format or memory bound is unsupported, feed the same received bytes to Git's indexer. The native indexer accepts OFS deltas, objects up to 64 MiB and packs below 2 GiB. Its total object and expansion budgets are also bounded.
5. Write refs, upstream tracking and shallow boundaries. For full clones, record typed object links while indexing and verify the graph across all packs. If the graph exceeds its 96 MiB table or cannot be checked, run Git's connectivity traversal. Shallow snapshots also use Git for connectivity. Build a worktree and index in parallel on the uncomplicated path. On the separate APFS checkout path, identical regular files with the same mode share blocks by copy-on-write while retaining independent inodes. For complex attributes, names or filesystem behavior, use Git's checkout with four workers. Publish only after the synchronous work finishes.

A treeless path lookup uses a different property of Git's object filters. A direct object request survives the `tree:0` traversal filter. Starting from the commit's tree ID, the client walks just the requested path. In a live repository, Git's promisor indexer handles concurrent object publication. No GitHub REST token or virtual filesystem driver is needed.

The idea of fetching data on open comes from [VFS for Git](https://github.com/microsoft/VFSForGit). TachyonGit applies it at the Git command boundary. A program using ordinary filesystem reads can see only checked-out files. Requesting an ordinary full clone still downloads the repository before the command finishes.

## Controls

| Variable | Effect |
| --- | --- |
| `TACHYON_TRACE=1` | Print timings, pack sizes, checkout choice and fallback diagnostics to stderr |
| `TACHYON_GIT=/absolute/path/to/git` | Select the backing executable. The default is `/usr/bin/git` |
| `TACHYON_DISABLE=1` | Bypass native operations |
| `TACHYON_LANES=1..8` | Limit concurrent requests. One uses the single-pack protocol for an ordinary full or depth-one clone |
| `TACHYON_RANGES=1..32` | Bound full-history ranges. Default is twice the number of connections when enough tags exist |
| `TACHYON_HISTORY=thin` | Experiment with cross-range delta bases. Git resolves them in dependency order |
| `TACHYON_GIT_VERIFY=1` | Force a separate connectivity traversal through Git |
| `TACHYON_NO_APFS=1` | Write each regular file separately on macOS |
| `TACHYON_GIT_INDEX=1` | Stream packs to installed Git for indexing |
| `TACHYON_GIT_CHECKOUT=1` | Use Git to populate the worktree |
| `TACHYON_FUSED=0` | Disable the default combined pack indexing and file writing for eligible multi-lane depth-one and worktree-first clones. [Local measurements](benchmarks/FUSED.md) |
| `TACHYON_PACKETS=0` | Wait for each pack to finish downloading before decoding. Keep combined indexing and file writing enabled. [Hosted measurements](benchmarks/PACKETS.md) |
| `TACHYON_PREFETCH=path/to/file` | Request one known file while cloning with `--depth=1 --filter=tree:0 --no-checkout`. This is optional |

## Other targets

On Linux arm64 and x86-64, build both programs with FTLC 0.5.2. The [Linux experiment](benchmarks/FTLC-LINUX.md) includes 20 hosted checkout comparisons per strategy. You need Make, Git, `/usr/bin/curl`, tar and sha256sum. The tests also use Python 3.

```sh
make ENGINE=ftlc bootstrap
make -j2 ENGINE=ftlc
make -j2 ENGINE=ftlc test test-http
ENGINE=ftlc tools/package-linux.sh
```

The bootstrap downloads the pinned compiler and zlib sources into the build directory and verifies both SHA-256 checksums. FTLC compiles the CLI, I/O engine, SHA1DC and the required zlib code into static Linux executables. The engine runs system curl for HTTPS and uses installed Git for delegated operations. This is the configuration used for the v0.3.0 Linux packages.

For that default build, install a C++23 compiler, Make, Git, Python 3, curl, zlib, OpenSSL and libcurl development packages. On an architecture without an FTLC build or an emulator missing required CPU instructions, `make BUILD=build-portable FTLC=c++` builds both C++ programs with the host compiler.

The offline suite ran on Apple silicon and GitHub-hosted Ubuntu arm64 and x86-64 with FTLC. The Intel Mac binaries were cross-compiled with Clang and checked for valid signatures, but have not been run on Intel hardware. See [the Linux test image](tests/linux/Dockerfile) and [hosted build workflow](.github/workflows/build.yml).

## Verify and benchmark

`make test-http` exercises the selected HTTP adapter with eight concurrent clients. It requires permission to listen on a temporary loopback port. The server and clients stay on the same machine.

`make test` uses a local Git upload-pack process in place of HTTP. It covers the real packet decoder, full and shallow history, tags and branches, path lookup, malformed inputs, interrupted clones, independent object/index checks, and command forwarding. Another 75 CLI comparisons run against the production executable, checking stdout, stderr and exit status. It requires no network access after the toolchain is installed.

### Upstream behavior tests

The [Git 2.54.0 comparison](benchmarks/COMPATIBILITY.md) covers all 1,042 upstream shell scripts on ARM64 Linux, the upstream C unit suite and supplemental runs. [Reproduction instructions](tests/upstream/README.md) include both executable paths, the extended test flags and the offline comparison tool. The upstream shell suite uses local transports and many commands delegate to the installed Git. See the project's own offline suite above for native GitHub protocol and background-worker coverage.

### Selected upstream clone tests on macOS

Use a separate checkout of [Git v2.54.0](https://github.com/git/git/tree/v2.54.0) to match Apple Git 2.54.0. These commands build Git's test helpers and templates. They do not install Git. The runner places the selected executable first on the test PATH with `GIT_TEST_INSTALLED` and runs 17 selected clone scripts. The local transports exercise the compatibility layer. The upstream HTTP server and 2 GiB tests are outside this offline run.

The [Mac suite results](benchmarks/upstream-results.json) matched the control run with Apple Git. Both passed 384 cases, skipped two, and recorded Git's expected failure for the detached-HEAD case in t5610. One HTTP-only suite was skipped in full. There were no unexpected failures. This is a compatibility check on selected commands, with local clones delegated to installed Git.

```sh
upstream=/path/to/git-v2.54.0
make -C "$upstream" -j3 NO_GETTEXT=YesPlease NO_TCLTK=YesPlease NO_PERL=YesPlease \
    NO_PYTHON=YesPlease NO_CURL=YesPlease NO_OPENSSL=YesPlease NO_EXPAT=YesPlease \
    GIT-BUILD-OPTIONS t/helper/test-tool t/helper/test-fake-ssh
make -C "$upstream/templates"
python3 tests/upstream.py "$upstream" build/git --output build/upstream.json
python3 tests/upstream.py "$upstream" /usr/bin/git --output build/upstream-stock.json
diff -u build/upstream-stock.json build/upstream.json
```

### Live GitHub trials

To profile plain clones and worktree-first behavior with exactly the same Git arguments, use a fresh directory for the run. Replace `parallel` with `background` or `lazy` and select a different JSON output to test the other policies.

```sh
python3 benchmarks/full.py --workdir /tmp/whole-run --binary build/git --git /usr/bin/git --label ranges --repo git/git
python3 benchmarks/worktree.py --baseline /tmp/whole-run/results.json --binary build/git --mode parallel --repo git/git --output /tmp/whole-run/parallel.json
python3 benchmarks/snapshot.py --baseline /tmp/whole-run/results.json --binary build/git --output /tmp/whole-run/snapshot.json
```

The harness checks a full `fsck`, every reachable object ID, refs, HEAD, the index and clean status using stock Git with network protocols disabled. See [the measurements](benchmarks/FULL.md) for the raw samples and chart commands.

### Large repository comparison

The [v0.2.0 Mac results](benchmarks/desktop-v0.2.0.json) record one fresh lazy snapshot per project. Run the first Python command below without the two `--repo` options to time all 20 projects. Point `--binary` at the installed `tgit` to measure the public release. On macOS, mount a case-sensitive APFS volume at `$root/volume` first.

The [earlier 20-project report](benchmarks/LARGE.md) and [interactive chart](benchmarks/large.html) rebuild offline with `python3 -B benchmarks/large_report.py`. Refresh the separate weekly star counts and package downloads with [the activity collector](benchmarks/POPULARITY.md).

Use a case-sensitive filesystem for Linux. A full matrix can transfer tens of gigabytes and take hours. The following subset uses a new directory on a case-sensitive volume. Use a canonical GitHub owner and repository name and add each further project as another `--repo` on both commands. The `--lanes` setting is a harness option. The underlying commands use plain `git clone URL repo` without depth, checkout or filter flags.

```sh
root=$(mktemp -d)
mkdir "$root/volume"
python3 -B benchmarks/large.py --binary build/git --lanes 8 --workdir "$root/volume/ready" --repo nginx/nginx --repo Homebrew/brew
python3 -B benchmarks/full.py --git /usr/bin/git --workdir "$root/volume/popular" --phase baseline --repo nginx/nginx --repo Homebrew/brew
TMPDIR="$root/volume" python3 -B benchmarks/worktree.py --binary build/git --baseline "$root/volume/popular/results.json" --mode parallel --output "$root/worker.json" --repo nginx/nginx --repo Homebrew/brew
```

The snapshot harness selects the on-demand mode before launch to hold the initial files still for offline verification. It refuses a silent full-clone retry. The independent worker test times the background mode through completion. Each harness verifies a fresh checkout, saves its measurements and removes the temporary repository. A moving upstream branch may prevent the two snapshots from matching. The collector can also read stock runs from `volume/giants` and `volume/chrome`. Running `python3 -B benchmarks/large_report.py --collect "$root"` replaces the published comparison in this checkout with the collected data plus the three linked earlier controls.

For local stress testing, `python3 tests/checkout.py build --large` includes 301,000 tracked paths and a 288 MiB repeated-file batch. It uses temporary directories and builds its test driver if needed.

### Earlier clone and indexing experiments

The live suite downloads substantial data. Choose a fresh work directory with at least 12 GiB free. Select individual workloads with repeatable `--repo` options. The harness records exact commands, HEADs, digests, failures, settings and timings. A repository moving between runs can invalidate a comparison.

```sh
python3 benchmarks/bench.py --workdir /tmp/tachyon-run --git /usr/bin/git --binary build/tachyon --runs 3
python3 benchmarks/bench.py --workdir /tmp/tachyon-run --phase report
python3 benchmarks/path.py --binary build/tachyon --on-demand --output /tmp/tachyon-path.json
python3 tests/pack.py build/tachyon-io /absolute/path/to/input.pack --trials 3 --git /usr/bin/git
```

The measurement design draws on Git's [performance suite](https://github.com/git/git/blob/master/t/perf/README), [protocol v2](https://git-scm.com/docs/protocol-v2), [object filters](https://git-scm.com/docs/git-rev-list), [parallel checkout](https://git-scm.com/docs/parallel-checkout) and [GitHub's clone study](https://github.blog/open-source/git/git-clone-a-data-driven-study-on-cloning-behaviors/). The live network trials are custom experiments. Each underlying observation is included in the results directory.

Use `python3 benchmarks/report.py` and `python3 benchmarks/chart.py` to verify the published dataset and rebuild its report and chart. The chart requires Pillow and either Arial on macOS or DejaVu Sans on Linux. For new measurements use the harness's `--phase report` command above, which accepts other run counts and labels.
