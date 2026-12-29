# TachyonGit

*A tachyon is a hypothetical particle that travels faster than light.*

**Start editing while Git history downloads.** In an earlier Apple M2 Pro trial, Git cloned its own repo in **85.79s**. With background history, `tgit` made the files editable in **3.50s** (**24.49×** sooner) and finished in **45.97s** (**1.87×** faster).

`tgit` is a C++23 Git client built with [FTLC](https://github.com/rysana-os/ftlc). [v0.2.0](https://github.com/ashleyrudland/TachyonGit/releases/tag/v0.2.0) uses FTLC throughout on Apple silicon and pairs it with a system C++ compiler on Linux. It downloads objects in parallel for supported public GitHub HTTPS clones. Your installed Git handles GitLab, Bitbucket, SSH, private repos and most other commands.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/ashleyrudland/TachyonGit/v0.2.0/install.sh | sh -s -- --git
export PATH="$HOME/.local/bin:$PATH"
TACHYON_WORKTREE_FIRST=parallel git clone https://github.com/git/git.git
```

On [macOS and Linux](GUIDE.md#install-a-release), `--git` adds a `git` link alongside `tgit` without replacing system Git. Use `| sh` for `tgit` alone. Save the PATH line in your shell profile to keep it.

Plain `tgit clone` waits for full history. In parallel mode you can edit and commit right away. `tgit log` waits for the download. Other tools see a shallow repo until it finishes.

## How much faster?

![Eight cold clones on Apple M2 Pro. Editing started earlier in all eight. Full history finished faster in six.](benchmarks/clone-comparison.svg)

Across eight matched trials before v0.2.0, files were editable **16.74× sooner** at the median. Full history took longer on Vue and Deno. With `TACHYON_WORKTREE_FIRST=lazy`, Redis was editable in **1.96s** versus **170.42s** for a full Git clone (**87.13×**). Lazy mode fetches history on first use.

<details>
<summary><strong>All 20 repositories · times and speedups</strong></summary>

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

## GitHub Actions

```yaml
- uses: ashleyrudland/TachyonGit@v0.2.0
```

Keeps the inputs and outputs of `actions/checkout@v7`. On fresh GitHub-hosted Linux x64 runners, `tgit` can fetch a pinned public commit at depth one. Other configurations use the official checkout action.

The previous release (v0.1.0) achieved a **1.64× median speedup** across 40 paired checkouts on 20 repos. `tgit` won 29 pairs and cut total checkout time by **23.2%**. Chromium went from **140.2s to 67.2s**. LLVM was slower.

<details>
<summary><strong>Compare all 20 repos on GitHub Actions</strong></summary>

![Median checkout times and speedups for 20 projects, including slower results](benchmarks/actions-comparison.svg)

</details>

[Hosted runner timings and costs](benchmarks/ACTIONS.md) · [How it works](GUIDE.md) · [Compatibility tests](benchmarks/COMPATIBILITY.md)
