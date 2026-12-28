#!/usr/bin/env python3
"""Compare foreground and complete clone timings using verified trials. Needs Pillow."""
import argparse
import json
from math import isclose, isfinite
from pathlib import Path

from PIL import Image, ImageDraw

from full_chart import AXIS, GRID, HERE, INK, MUTED, SCALE, font, ticks

STOCK = "#415D7C"
FULL = "#007A6D"
READY = "#684699"
REMAINING = "#DCD3ED"


def select(full, worktree):
    mode = worktree.get("mode")
    if (full.get("suite") != "full-v1" or worktree.get("suite") != "worktree-first-v1"
            or mode not in ("background", "parallel")):
        raise ValueError("expected full.py and background or parallel worktree.py results")
    for key in ("arch", "system", "git", "release"):
        if full["machine"][key] != worktree["machine"][key]:
            raise ValueError("measurements differ in " + key)

    # Choose the same stock sample recorded by worktree.py. The full-history
    # candidate is the first verified ranges run, never the fastest variant.
    runs = [r for r in full["runs"] if "error" not in r and r["returncode"] == 0]
    series = {}
    for trial in worktree["runs"]:
        repo = trial["repo"]
        if repo in series or "error" in trial or not trial.get("verified"):
            continue
        stock = next((r for r in runs if r["repo"] == repo and r["label"] == "stock"
                      and r["started"] == trial["stock_started"]), None)
        complete = next((r for r in runs if r["repo"] == repo and r["label"] == "ranges"
                         and r.get("native_complete")), None)
        if stock is None or complete is None:
            raise ValueError("missing matching stock or full TachyonGit run for " + repo)
        state = stock["state"]
        if (state != complete["state"] or state != trial["state"] or state != trial["stock_state"]
                or not state["clean"] or state["fsck_full"] != "ok"
                or any(state[k] is not False for k in ("shallow", "alternates", "promisor"))
                or not all(state[k] for k in ("head", "reachable_sha256", "refs_sha256", "index_sha256"))):
            raise ValueError("incomplete or inconsistent final repositories for " + repo)
        url = f"https://github.com/{repo}.git"
        command = ["clone", url, "repo"]
        commands = trial["commands"]
        if (state["origin"] != url or trial["mode"] != mode or stock["command"][1:] != command
                or complete["command"][1:] != command or commands["clone"][1:] != command
                or commands["status"][1:] != ["-C", "repo", "status", "--porcelain"]
                or ("log" in commands and commands["log"][1:] != ["-C", "repo", "log", "-1", "--format=%H"])
                or (trial["marker_after_status"] and "log" not in commands)):
            raise ValueError("inconsistent clone or history commands for " + repo)
        baseline, native = stock["seconds"], complete["seconds"]
        ready, total = trial["clone_seconds"], trial["total_seconds"]
        if (not all(isfinite(t) and t > 0 for t in (baseline, native, ready, total))
                or baseline != trial["stock_seconds"] or ready > total
                or not isclose(ready + trial["hydration_seconds"], total, abs_tol=1e-6)):
            raise ValueError("inconsistent timings for " + repo)
        series[repo] = (state["tracked"], baseline, native, ready, total)
    if not series:
        raise ValueError("no verified comparisons available")
    return series


def draw(full, worktree):
    rows = select(full, worktree)
    mode = worktree["mode"]
    width, gap = 1160, 156
    top = 216
    bottom = top + gap * len(rows)
    height = bottom + 119
    image = Image.new("RGB", (width * SCALE, height * SCALE), "white")
    pen = ImageDraw.Draw(image)

    def text(x, y, value, size=15, bold=False, color=INK, anchor="lm"):
        pen.text((x * SCALE, y * SCALE), value, font=font(size, bold),
                 fill=color, anchor=anchor)

    def line(x1, y1, x2, y2, color=GRID):
        pen.line([(x1 * SCALE, y1 * SCALE), (x2 * SCALE, y2 * SCALE)],
                 fill=color, width=SCALE)

    def bar(x, y, end, color, h=14):
        if end > x:
            pen.rectangle((round(x * SCALE), (y-h//2) * SCALE,
                           round(end * SCALE) - 1, (y+h//2) * SCALE - 1), fill=color)

    cpu = full["machine"].get("machdep.cpu.brand_string", full["machine"]["arch"])
    text(42, 32, "TACHYONGIT    /    " + cpu.upper(), 13, True, FULL)
    text(1118, 32, mode.upper() + " HISTORY", 13, True, MUTED, "rm")
    text(40, 74, "Time to files and full history", 35, True)
    text(42, 115, "One fresh GitHub clone per method and repository. Files are ready when the clone command returns.",
         17, color=MUTED)

    left, right = 239, 837
    axis = ticks(max(max(row[1:]) for row in rows.values()), 8)

    def x(seconds):
        return left + (right - left) * seconds / axis[-1]

    text(42, 156, "Elapsed seconds", 15, True)
    bar(left, 156, left + 23, READY, 12)
    text(left+32, 156, "Time to files", 14, True, READY)
    bar(left+159, 156, left+182, REMAINING, 12)
    text(left+191, 156, "Time remaining after files are ready", 14, color=MUTED)
    text(975, 192, "Files ready", 15, True, INK, "rm")
    text(1118, 192, "Full history", 15, True, INK, "rm")

    for tick in axis:
        text(x(tick), 192, f"{tick:g}", 14, color=MUTED, anchor="mm")
    for i, (repo, (count, baseline, native, ready, total)) in enumerate(rows.items()):
        y = top + i * gap
        line(42, y, 1118, y)
        text(42, y+23, repo, 17, True)
        text(left, y+23, f"{count:,} tracked paths", 14, color=MUTED)
        for tick in axis:
            line(x(tick), y+44, x(tick), y+141, AXIS if tick == 0 else "#E5ECF0")
        for j, (name, foreground, end, color) in enumerate([
                ("Stock Git", baseline, baseline, STOCK),
                ("TachyonGit full", native, native, FULL),
                ("Worktree first", ready, total, READY)]):
            cy = y + 59 + j * 34
            text(42, cy, name, 15, j == 2, color if j == 2 else INK)
            bar(left, cy, x(foreground), color)
            bar(x(foreground), cy, x(end), REMAINING)
            text(975, cy, f"{foreground:.2f} s", 16, j == 2, color if j == 2 else INK, "rm")
            text(1118, cy, f"{end:.2f} s", 16, False, INK, "rm")

    line(42, bottom, 1118, bottom)
    text(42, bottom+28, "Worktree-first clones keep downloading history after the files are ready.", 15, True, INK)
    text(42, bottom+55, "Their total includes the status check and any wait for history. Offline Git checks matched files, refs and objects.",
         15, color=MUTED)
    text(42, bottom+82, "The trials ran separately. Network and server conditions can change between runs.", 14, color=MUTED)
    return image.resize((width * 2, height * 2), Image.Resampling.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", type=Path, default=HERE / "full-results.json")
    parser.add_argument("--worktree", type=Path, default=HERE / "parallel-results.json")
    parser.add_argument("--output", type=Path, default=HERE / "ready-times.png")
    args = parser.parse_args()
    draw(json.loads(args.full.read_text()), json.loads(args.worktree.read_text())).save(args.output, optimize=True)


if __name__ == "__main__":
    main()
