# Reproducing the Git 2.54.0 behavior comparison

Use a local checkout of [git/git at v2.54.0](https://github.com/git/git/tree/v2.54.0) and Docker on ARM64. The published comparison used Ubuntu 24.04 on an Apple silicon Mac. Run the commands from the TachyonGit root. The image build downloads build dependencies and FTLC. All tests run offline, with loopback servers inside their containers. The project and the original Git checkout are never mounted into test containers.

```sh
upstream=/path/to/git
ctx=$(mktemp -d)
mkdir "$ctx/git-src" "$ctx/app"
git -C "$upstream" archive v2.54.0 | tar -xf - -C "$ctx/git-src"
cp -R Makefile src tools third_party "$ctx/app/"
cp tests/upstream/Dockerfile "$ctx/"
docker build --platform linux/arm64 -t tachyongit-upstream:v254-arm64 "$ctx"
sh tests/upstream/check.sh build/git-comparison
```

Choose an unused result directory. The extended run creates multi-gigabyte files and 100,000 tags. Allow tens of GiB of scratch space. The 8 GiB Docker VM used for the original concurrent run recorded memory kills. Prefer more memory and run the clients serially, as the script does. Set `JOBS=1` to serialize suites inside each container as well. Ubuntu packages come from its current repositories, so library revisions may change.

The harness uses the complete shell-script glob from Git's `t/Makefile` and every built C unit binary. It launches Git's unmodified test scripts through `/bin/sh` and preserves TAP, plans, exit status and Git's own counts. The setup verifies the selected executable with a trace probe. It supplies the same Git 2.54.0 helpers on both sides. Only inside the image, `/usr/bin/git` points to the same build for children such as Apache that clear the environment. The default Linux run enables long tests, the 2 GiB clone, HTTP, git-daemon and svnserve. Test lint, chainlint and the Meson test inventory run separately.

`compare.py` independently parses the saved TAP, reconciles each shell script with Git's success, failure, fixed, broken and total counters, and compares names, case numbers, outcomes, plans, skip reasons and suite status. A nonzero result signals incomplete output, a difference or any unexpected failure, including shared failures. Inspect `comparison.json` even after exit code 1. The original results are in the [compatibility report](../../benchmarks/COMPATIBILITY.md).

## Supplemental runs

```sh
python3 tests/upstream/interop.py "$upstream" --output build/interop.json
python3 tests/upstream/roots.py --output build/root-tests.json
```

The first command uses four historical tags already in the Git checkout. The second runs two opt-in tests in separate throwaway containers without host mounts. One needs a writable container root, the other needs sudo inside its own container. Each test runs under the unprivileged Ubuntu account. Do not run the embedded setup scripts on the host.

On macOS, first follow the [Mac helper build and 17-script comparison](../../GUIDE.md#selected-upstream-clone-tests-on-macos). Use a clean output directory for the rest of the clone group, the oversized commit, case handling, Unicode names and the native file monitor. The latter requires access to macOS file events.

```sh
sh tests/upstream/mac-extra.sh "$upstream" build/mac-extra
python3 -B tests/upstream/compare.py --stock build/git-comparison/stock \
  --client build/git-comparison/client --extra-unit build/git-comparison/extra-unit.tap \
  --mac build/mac-extra --output build/with-mac.json
```

To reproduce a particular retry, use `python3 /tmp/run.py client --run smart --jobs 1 --only t5551-http-fetch-smart.sh t5559-http-fetch-smart-http2.sh` in a prepared client container before cleanup. Repeat with `stock` in its container. Add `--standard` to omit the opt-in long and 2 GiB prerequisites. Export the matching named subdirectories with the same TAP, JSON and counts patterns as in `check.sh`. The comparator keeps the original and repeat outcomes separate. See the stored manifests for the executable digests, flags and concurrency.
