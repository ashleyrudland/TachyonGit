<h1 align="center">⚡ TachyonGit</h1>

<p align="center"><em>A tachyon is a hypothetical particle that travels faster than light.</em></p>

<h3 align="center">Start editing 22.5× sooner than with <code>git clone</code>.</h3>

<p align="center">
  Median speedup across <a href="benchmarks/LARGE.md">eight public repositories on an Apple M2 Pro</a>,<br>
  with history fetched in the background or on demand.
</p>

With the setup below, `git clone` downloads the current files in parallel. You can edit, build and commit while history downloads in the background. On [Git’s own repository](#cloning-on-a-mac), that meant **5.06s to start editing** with TachyonGit versus **112.70s** with Git.

## Quick start

```sh
curl -fsSL https://raw.githubusercontent.com/ashleyrudland/TachyonGit/v0.3.0/install.sh | sh -s -- --git
export PATH="$HOME/.local/bin:$PATH"
export TACHYON_WORKTREE_FIRST=parallel
git clone https://github.com/git/git.git
```

Save both `export` lines in your shell profile to make this your default. Omit the second to wait for full history. While history downloads, other tools see a shallow repo and [commands like `git log` wait](GUIDE.md#start-working-before-history-finishes).

The [installer](GUIDE.md#install-a-release) adds `tgit` and a `git` link, leaving system Git in place. TachyonGit accelerates public GitHub HTTPS clones. Your installed Git handles private repos, SSH, other hosts and most commands. The C++23 client uses [FTLC](https://github.com/rysana-os/ftlc) on Apple silicon and Linux, and Apple Clang on Intel Macs.

## GitHub Actions

**Node.js checked out in 7.96s, down from 20.81s.** Across [six v0.3.0 trials](https://github.com/ashleyrudland/TachyonGit/releases/tag/v0.3.0), checkout took **34% less time overall** than `actions/checkout@v7`. Git and nginx were slower on average.

```yaml
- uses: ashleyrudland/TachyonGit@v0.3.0
```

No extra inputs. On fresh GitHub-hosted Linux x64 and ARM64 runners, TachyonGit prepares files and the index during eligible pinned, public depth-one fetches. The official `actions/checkout@v7` handles credentials, the final branch checkout, cleanup and [other configurations](GUIDE.md#github-actions).

**Packet engine benchmark · 2.84× faster overall · 40 wins in 40 pairs**

The [pre-release benchmark](benchmarks/PACKETS.md) used a bundled FTLC client on 20 public repositories. Total time fell from **719.4s to 253.2s**. The published Action downloads a verified archive and runs the official checkout wrapper, so its timings can differ.

![Bundled packet engine compared with GitHub Actions checkout at depth one](benchmarks/packet-comparison.svg)

[Timing details](benchmarks/PACKETS.md) · [Workflow run](https://github.com/ashleyrudland/TachyonGit/actions/runs/52510563756) · [Earlier experiments](benchmarks/FTLC-LINUX.md)

<details>
<summary><strong>v0.2.0 results · 1.57× median speedup · 32 of 40 wins</strong></summary>

![Released Action checkout times and speedups](benchmarks/actions-comparison.svg)

[Release timings, verification and costs](benchmarks/ACTIONS.md) · [Local comparison on Linux and macOS](benchmarks/FUSED.md)

</details>

## Cloning on a Mac

One fresh v0.2.0 clone per mode of `git/git` on an Apple M2 Pro. All three had identical refs, indexes and [427,041 reachable objects](benchmarks/desktop-v0.2.0.json).

| Mode | Files editable | Full history | Full clone speedup |
| --- | ---: | ---: | ---: |
| Git | 112.70s | 112.70s | 1.00× |
| tgit | 35.56s | 35.56s | 3.17× |
| tgit with background history | 5.06s | 50.20s | 2.25× |

<details>
<summary><strong>v0.2.0 · Time to editable files on all 20 repositories</strong></summary>

With `TACHYON_WORKTREE_FIRST=lazy`, the current files and index arrive first. History downloads on first use. Each row is one fresh Mac clone with up to eight connections. The timer stops when the command returns. Offline checks include the index, branch tracking and `git fsck --full`.

| Repository | Tracked paths | Files editable |
| --- | ---: | ---: |
| [chromium/chromium](https://github.com/chromium/chromium/tree/3cb8bae37b7d70ca008df380d38f2133e92bfcb4) | 526,704 | 334.65s |
| [llvm/llvm-project](https://github.com/llvm/llvm-project/tree/e9da9fd2f0e1e08a28daea7b5b916077580111a9) | 196,261 | 94.50s |
| [torvalds/linux](https://github.com/torvalds/linux/tree/ec4bfec84a86f7dc056c3d44d7bf27e394e2c2d7) | 98,444 | 70.15s |
| [oven-sh/bun](https://github.com/oven-sh/bun/tree/57894d8535dba76dec6ce1576c0c235f95ba8ed1) | 105,424 | 42.53s |
| [nodejs/node](https://github.com/nodejs/node/tree/8bafaca36e3776b82b2739a3509a8cfdc1f693d5) | 58,416 | 33.95s |
| [microsoft/TypeScript](https://github.com/microsoft/TypeScript/tree/89f33179f4362995cc4a9d523e49493f52127b31) | 70,189 | 30.05s |
| [rust-lang/rust](https://github.com/rust-lang/rust/tree/52425e399f63c24507127cb1b36ad4564c2708ef) | 65,770 | 26.71s |
| [microsoft/vscode](https://github.com/microsoft/vscode/tree/ad79150669ec7bdb26575cddb46783b9c3595d87) | 21,772 | 24.28s |
| [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes/tree/61b3841fb8dc311affbbc448a5a98760ee44a363) | 32,133 | 17.66s |
| [golang/go](https://github.com/golang/go/tree/d8a24c1c9c551029d7e96bede05c9824b3d5a9aa) | 16,825 | 11.19s |
| [denoland/deno](https://github.com/denoland/deno/tree/5dc81de6790f4e801eb44cc78f2a313ed11b31f7) | 15,003 | 8.55s |
| [ruby/ruby](https://github.com/ruby/ruby/tree/c0b5ef7a1319c190dc37f7d0f375c2fa34cf61eb) | 12,142 | 8.35s |
| [python/cpython](https://github.com/python/cpython/tree/804bc649354ba0f329cfe0eaf5ce9fe8ac24fcd7) | 5,783 | 7.64s |
| [git/git](https://github.com/git/git/tree/b8df996a24bc06948c56486b388fbc1434fcb18b) | 4,882 | 5.16s |
| [react/react](https://github.com/react/react/tree/599f5cd016e136d27f191af4312be13d20284397) | 7,353 | 5.03s |
| [redis/redis](https://github.com/redis/redis/tree/3e14ddad960a2a723c627213a90282323c12d03a) | 1,963 | 2.85s |
| [curl/curl](https://github.com/curl/curl/tree/9f00bb2688d110a16cc801ea4619be9b826dbfe6) | 4,907 | 2.55s |
| [Homebrew/brew](https://github.com/Homebrew/brew/tree/d7e4852e01d24d995f34d2d5751dd53abd7e8c92) | 3,961 | 2.08s |
| [vuejs/core](https://github.com/vuejs/core/tree/79fb253e7fc416c8d38f2473cec57aa9527a74df) | 710 | 1.67s |
| [nginx/nginx](https://github.com/nginx/nginx/tree/a6e4d98bcac55fce38eafd4d1541dd56be755a42) | 544 | 1.47s |

[Mac measurements and commits](benchmarks/desktop-v0.2.0.json) · [Reproduce](GUIDE.md#large-repository-comparison)

</details>

<details>
<summary><strong>Earlier Mac trials · background and full clone comparisons before v0.2.0</strong></summary>

![Eight earlier cold clones on Apple M2 Pro. Editing started earlier in all eight. Full history finished faster in six.](benchmarks/clone-comparison.svg)

Each speedup divides Git’s full-clone time by the time in that cell. **Edit** and **Finish** are milestones in one background run. **Full** downloads all history before returning. **Lazy** downloads the current files and defers history.

| Repository | Git full | tgit edit | tgit finish | tgit full | tgit lazy |
| --- | ---: | ---: | ---: | ---: | ---: |
| [denoland/deno](https://github.com/denoland/deno) | 177.36s | 19.25s · 9.22× | 181.61s · 0.98× | — | 8.64s · 20.53× |
| [redis/redis](https://github.com/redis/redis) | 170.42s | 6.70s · 25.43× | 73.06s · 2.33× | — | 1.96s · 87.13× |
| [golang/go](https://github.com/golang/go) | 125.02s | 11.03s · 11.34× | 86.98s · 1.44× | 68.75s · 1.82× | — |
| [git/git](https://github.com/git/git) | 85.79s | 3.50s · 24.49× | 45.97s · 1.87× | 35.09s · 2.44× | — |
| [Homebrew/brew](https://github.com/Homebrew/brew) | 80.71s | 3.64s · 22.15× | 41.00s · 1.97× | — | 3.08s · 26.21× |
| [nginx/nginx](https://github.com/nginx/nginx) | 45.74s | 1.86s · 24.62× | 17.48s · 2.62× | — | 1.59s · 28.73× |
| [curl/curl](https://github.com/curl/curl) | 30.87s | 2.76s · 11.17× | 26.48s · 1.17× | 17.25s · 1.79× | — |
| [vuejs/core](https://github.com/vuejs/core) | 9.86s | 4.71s · 2.10× | 25.04s · 0.39× | — | 1.97s · 5.00× |
| [chromium/chromium](https://github.com/chromium/chromium) | ≥976s † | — | — | — | 322.40s |
| [torvalds/linux](https://github.com/torvalds/linux) | ≥1080s † | — | — | — | 124.32s |
| [llvm/llvm-project](https://github.com/llvm/llvm-project) | — | — | — | — | 74.18s |
| [oven-sh/bun](https://github.com/oven-sh/bun) | — | — | — | — | 36.90s |
| [nodejs/node](https://github.com/nodejs/node) | — | — | — | — | 33.36s |
| [microsoft/vscode](https://github.com/microsoft/vscode) | — | — | — | — | 24.98s |
| [microsoft/TypeScript](https://github.com/microsoft/TypeScript) | — | — | — | — | 23.38s |
| [rust-lang/rust](https://github.com/rust-lang/rust) | — | — | — | — | 19.39s |
| [react/react](https://github.com/react/react) | — | — | — | — | 17.63s |
| [kubernetes/kubernetes](https://github.com/kubernetes/kubernetes) | — | — | — | — | 15.99s |
| [python/cpython](https://github.com/python/cpython) | — | — | — | — | 8.37s |
| [ruby/ruby](https://github.com/ruby/ruby) | 413.69s ‡ | — | — | — | 5.17s |

A dash means no measurement. † Stopped before completion. ‡ Ruby finished, but verification was interrupted. Neither counts toward speedups. These were fresh GitHub clones with no local mirror, one trial per mode on a shared connection.

[Measurements and verification](benchmarks/LARGE.md) · [Full clone experiments](benchmarks/FULL.md)

</details>

[How it works](GUIDE.md) · [Compatibility tests](benchmarks/COMPATIBILITY.md) · [Local runtime benchmarks](benchmarks/RUNTIME.md)
