# TachyonGit

*A tachyon is a hypothetical particle that travels faster than light.*

**Get to your first edit sooner.** `tgit` downloads Git objects in parallel and leaves you with an ordinary Git repository. On an Apple M2 Pro, cloning Git itself took **35.09s** with full history, down from **85.79s**. With background history, files were editable in **3.50s**.

[How it works](GUIDE.md) · [20 GitHub repositories](benchmarks/LARGE.md) · [Compatibility](benchmarks/COMPATIBILITY.md)

## Try the source build

```sh
make bootstrap && make -j2
build/tgit clone https://github.com/git/git.git
```

Requires installed Git. The native engine accelerates supported public GitHub clones. Other commands use your existing Git installation.
