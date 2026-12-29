#!/usr/bin/env python3
"""Offline installer tests. Pass --release-dir to test final release assets."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = (ROOT / "install.sh").read_bytes()
GIT = "/usr/bin/git"


def run(args, env, *, script=None, success=True, cwd=ROOT):
    result = subprocess.run(args, env=env, cwd=cwd, input=script, capture_output=True, timeout=60)
    assert (result.returncode == 0) == success, (args, result.stdout, result.stderr)
    return result.stdout


def install(env, *args, success=True):
    return run(["sh", "-s", "--", *args], env, script=INSTALLER, success=success)


def test(root, build, release_dir, target):
    home = root / "home with spaces"
    home.mkdir()
    assets = root / "offline assets"
    assets.mkdir()
    env = dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=str(root), LC_ALL="C",
               TACHYON_RELEASE_DIR=str(assets), GIT_ALLOW_PROTOCOL="file")
    name = f"TachyonGit-{target}.tar.gz"
    archive = assets / name
    checksum = assets / (name + ".sha256")
    if release_dir:
        for file in (archive, checksum):
            shutil.copyfile(release_dir / file.name, file)
    else:
        assert (build / "tgit").samefile(build / "tachyon")
        run(["sh", "tools/package-release.sh", build, target, assets], env)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert checksum.read_text() == f"{digest}  {name}\n"
    with tarfile.open(archive) as package:
        assert all(m.uid == m.gid == 0 and m.uname in ("root", "") for m in package)
        for link in ("tgit", "git"):
            member = package.getmember("TachyonGit/" + link)
            assert member.issym() and member.linkname == "tachyon"
        for file in ("tachyon", "tachyon-io", "fast/git"):
            member = package.getmember("TachyonGit/" + file)
            assert member.isfile() and member.mode & 0o111 == 0o111

    # Exercise the public HTTPS route without issuing a network request.
    stub = root / "curl"
    stub.write_text("""#!/bin/sh
set -eu
test "$1" = -q
while test "$1" != --output; do shift; done
test "$#" = 3
printf '%s\\n' "$3" >> "$DOWNLOADS"
cp "$ASSETS/${3##*/}" "$2"
""")
    stub.chmod(0o755)
    downloads = root / "downloads"
    web = dict(env, PATH=f"{root}:{env['PATH']}", DOWNLOADS=str(downloads), ASSETS=str(assets))
    del web["TACHYON_RELEASE_DIR"]
    install(web)
    url = f"https://github.com/ashleyrudland/TachyonGit/releases/download/v0.3.0/{name}"
    assert sorted(downloads.read_text().splitlines()) == [url, url + ".sha256"]
    bin_dir = home / ".local/bin"
    tgit = bin_dir / "tgit"
    shim = bin_dir / "git"
    assert tgit.is_symlink() and not os.path.lexists(shim)
    client = tgit.resolve(strict=True)
    assert client.parent.name == f"v0.3.0-{digest}"
    helper = client.parent / "tachyon-io"
    assert helper.is_file()
    assert (client.parent / "SHA1DC-LICENSE.txt").read_bytes() == (ROOT / "third_party/sha1dc/LICENSE.txt").read_bytes()
    assert run([tgit, "--version"], env) == run([GIT, "--version"], env)
    install(env, "--git")
    # Model a previous install with both commands already on PATH. A failed
    # upgrade must leave both pointing at the old version. A successful one
    # must preserve that archive and the relative git -> tgit shim.
    prior = client.parent.parent / ("v0.2.0-" + "a" * 64)
    client.parent.rename(prior)
    tgit.unlink()
    tgit.symlink_to(prior / "tachyon")
    checksum.write_text(f"{'0' * 64}  {name}\n")
    install(env, "--git", success=False)
    assert tgit.samefile(prior / "tachyon") and shim.samefile(tgit)
    checksum.write_text(f"{digest}  {name}\n")
    install(env)
    assert (prior / "tachyon").is_file() and tgit.resolve(strict=True) == client
    assert os.readlink(shim) == "tgit" and shim.samefile(client)
    # A backup restore may preserve contents but lose both executable bits.
    # Defer repairs until every file in the release has been verified.
    client.chmod(0o644)
    helper.chmod(0o644)
    notes = client.parent / "START.txt"
    original = notes.read_bytes()
    notes.write_bytes(b"modified")
    install(env, "--git", success=False)
    assert not os.access(client, os.X_OK) and not os.access(helper, os.X_OK)
    notes.write_bytes(original)
    install(env, "--git")
    assert os.access(client, os.X_OK) and os.access(helper, os.X_OK)
    assert run([helper, "read", GIT, "--version"], env) == run([GIT, "--version"], env)
    assert shim.is_symlink() and shim.samefile(tgit) and tgit.resolve() == client
    path_env = dict(env, PATH=f"{bin_dir}:{env['PATH']}")
    repo = root / "repo"
    run(["git", "init", "-q", repo], path_env)
    run([GIT, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
         "commit", "--allow-empty", "-qm", "fixture"], env, cwd=repo)
    run(["tgit", "clone", "-q", repo, root / "copy"], path_env)
    assert run(["git", "rev-parse", "HEAD"], path_env, cwd=root / "copy") == run(
        [GIT, "rev-parse", "HEAD"], env, cwd=repo)

    # A foreign Git executable, existing tgit file and broken symlinks survive.
    prefix = root / "other prefix"
    other = prefix / "bin"
    other.mkdir(parents=True)
    foreign = other / "git"
    foreign.write_text("existing")
    install(env, "--prefix", prefix, "--git", success=False)
    assert foreign.read_text() == "existing" and not (other / "tgit").exists()
    foreign.unlink()
    foreign.symlink_to("missing")
    install(env, "--prefix", prefix, "--git", success=False)
    assert os.readlink(foreign) == "missing"
    (other / "tgit").write_text("existing")
    install(env, "--prefix", prefix, success=False)
    assert (other / "tgit").read_text() == "existing"

    # Reject the wrong asset, mixed checksums and data corrupted in transit.
    for bad in [f"{digest}  other.tar.gz\n", checksum.read_text() * 2]:
        checksum.write_text(bad)
        install(env, success=False)
    checksum.write_text(f"{digest}  {name}\n")
    with archive.open("ab") as stream:
        stream.write(b"corrupt")
    install(env, success=False)
    assert tgit.resolve() == client and shim.samefile(client)
    assert run([tgit, "--version"], env) == run([GIT, "--version"], env)
    assert not list(root.glob("tachyon-install.*"))
    assert not list(client.parent.parent.glob(".install.*"))
    print(f"{target} installer passed. Checked release URLs, checksums, upgrade, PATH, clone and conflict handling.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", nargs="?", type=Path, default=Path("build"))
    parser.add_argument("--release-dir", type=Path)
    args = parser.parse_args()
    os_name, cpu = platform.system(), platform.machine()
    if os_name not in ("Darwin", "Linux") or cpu not in ("arm64", "aarch64", "x86_64"):
        print("No binary release for this platform. Skipping installer tests.")
        return
    target = "macOS-universal" if os_name == "Darwin" else "Linux-" + (
        "x86_64" if cpu == "x86_64" else "arm64")
    with tempfile.TemporaryDirectory(prefix="tgit-installer-") as folder:
        test(Path(folder).resolve(), args.build.resolve(), args.release_dir, target)


if __name__ == "__main__":
    main()
