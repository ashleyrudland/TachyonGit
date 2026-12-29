"""Time a bundled, static binary on the exact anonymous benchmark contract."""
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

env = os.environ
repo, sha = env["PROJECT"], env["PIN"]
if not (env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["RUNNER_OS"] == "Linux"
        and env["RUNNER_ARCH"] == "X64" and env["DEST"] == "trial" and env["DEPTH"] == "1"
        and env["PERSIST"] == env["PROGRESS"] == "false"
        and re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", repo)
        and re.fullmatch(r"[a-f0-9]{40}", sha) and not os.path.lexists("trial")
        and Path.cwd() == Path(env["GITHUB_WORKSPACE"]).resolve()):
    raise SystemExit("Unsupported checkout experiment")
url = "https://github.com/" + repo
binary = Path(__file__).resolve().parent / "tgit"
with tempfile.TemporaryDirectory(dir=env["RUNNER_TEMP"]) as home:
    # No workflow credentials, user configuration or inherited Git settings.
    child = dict(PATH="/usr/bin:/bin", HOME=home, GIT_CONFIG_NOSYSTEM="1",
                 GIT_TERMINAL_PROMPT="0", GIT_CEILING_DIRECTORIES=str(Path.cwd()),
                 TACHYON_ACTION_SHA=sha, TACHYON_LANES="8", TACHYON_TRACE="1",
                 TACHYON_ACTION_TUNE="1", TACHYON_ACTION_FRONTIER=env.get("TG_FRONTIER", "0"),
                 TACHYON_FUSED=env.get("TG_FUSED", "0"), TACHYON_PACKETS="0")
    packet_mode = env.get("TG_PACKETS") == "1"
    single_pack = False
    if packet_mode:
        # Before seeing any tree or the competing checkout, the caller can
        # provide a previous transfer size as a hint. No source data is reused.
        previous = Path(__file__).resolve().parents[1] / "ftlc-linux" / "stream.json"
        sizes = {row["repo"]: row["phases"]["bytes"] for row in json.loads(previous.read_text())["measurements"]}
        single_pack = sizes.get(repo, float("inf")) <= 8 * 1024 * 1024
        child.update(TACHYON_LANES="1" if single_pack else "8", TACHYON_FUSED="1", TACHYON_PACKETS="1")
    if env.get("TG_PIPELINE") == "1":
        stream = runpy.run_path(str(binary.with_name("stream.py")))["stream"]
        profile = stream(binary, url, sha, child)
    else:
        result = subprocess.run([binary, "clone", "-q", "--depth=1", "--no-tags", url + ".git", "trial"],
                                env=child, stderr=subprocess.PIPE, text=True)
        if result.returncode or "tachyon: clone complete" not in result.stderr:
            raise SystemExit("Native pinned checkout failed")
        # Match checkout v7's origin, future tag policy and detached FETCH_HEAD.
        db = Path("trial/.git")
        if (db/"HEAD").read_text().strip() != sha or (db/"shallow").read_text() != sha + "\n":
            raise SystemExit("Pinned HEAD or boundary changed")
        git = ["/usr/bin/git", "-C", "trial", "config"]
        subprocess.run([*git, "remote.origin.url", url], env=child, check=True)
        subprocess.run([*git, "--unset", "remote.origin.tagOpt"], env=child, check=True)
        with (db/"FETCH_HEAD").open("x") as dest:
            dest.write(f"{sha}\t\t'{sha}' of {url}\n")

        # Publish only numeric measures from the client. Timings include all HTTP
        # requests and retries. Concurrent transfer durations must not be summed.
        profile = {key: float(value) for key, value in re.findall(
            r"^tachyon: phase ([a-z-]+) ([0-9.]+)s elapsed ", result.stderr, re.M)}
        requests = [json.loads(s) for s in result.stderr.splitlines() if s.startswith('{"event":"tachyon_http"')]
        fused = "fused checkout" in result.stderr
        profile.update(requests=len(requests), bytes=sum(x["response_bytes"] for x in requests),
                       native_checkout=fused or "native checkout" in result.stderr,
                       fused=fused, conversions="applying Git worktree conversions" in result.stderr,
                       index_replays=result.stderr.count("replaying pack"),
                       retries=result.stderr.count("retrying interrupted pack"))
        frontier = re.search(r"frontier (\d+) wants for (\d+) blobs", result.stderr)
        if frontier:
            profile["tree_wants"], profile["blobs"] = map(int, frontier.groups())
        if packet_mode:
            early = re.findall(r"packet index (\d+) early blobs", result.stderr)
            profile.update(single_pack=single_pack, packet_indexes=len(early),
                           early_blobs=sum(map(int, early)),
                           connections=sum(x["new_connections"] for x in requests))
        if requests:
            end = max(x["elapsed_s"] for x in requests)
            profile["after_last_response"] = max(0, profile["fetch-and-index"] - end)
            profile["longest_http"] = max(x["total_s"] for x in requests)
print("FTLC phases", json.dumps(profile))
(Path(env["RUNNER_TEMP"])/"ftlc-phases.json").write_text(json.dumps(profile))
with open(env["GITHUB_OUTPUT"], "a") as output:
    output.write(f"commit={sha}\nmode=native\n")
