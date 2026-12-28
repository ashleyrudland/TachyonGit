#!/usr/bin/env python3
"""Draw a comparison chart from the same validated trials as RESULTS.md. Needs Pillow."""
from functools import lru_cache
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw, ImageFont

from report import HERE, load, render


@lru_cache(None)
def font(size, bold=False):
    locations = [
        Path("/System/Library/Fonts/Supplemental") / ("Arial Bold.ttf" if bold else "Arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu") / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
    ]
    return ImageFont.truetype(str(next(p for p in locations if p.exists())), size * 2)


def draw(data):
    render(data)  # Enforce the same conditions on commands and repository state.
    image = Image.new("RGB", (2048, 1620), "#ffffff")
    canvas = ImageDraw.Draw(image)
    ink, muted, rule = "#142A3B", "#485F70", "#DAE4E9"
    stock, release = "#8397AC", "#007C70"

    def text(x, y, value, size=15, color=ink, bold=False, anchor="lm"):
        canvas.text((2*x, 2*y), value, font=font(size, bold), fill=color, anchor=anchor)

    def bar(x, y, width, color, height=9):
        canvas.rectangle((2*x, 2*y, 2*(x+width), 2*(y+height)), fill=color)

    def measure(case, variant):
        return median(r["seconds"] for r in data["runs"] if r["repo"] == case and
                      r["label"] == variant and "error" not in r and not r.get("delegated_clone"))

    text(40, 34, "TACHYONGIT    /    APPLE M2 PRO", 13, release, True)
    text(984, 34, "28 DEC 2026", 13, muted, True, "rm")
    text(39, 78, "Cold GitHub clone times", 36, ink, True)
    text(40, 119, "Elapsed seconds from launch to process exit. Lower is faster.", 17, muted)
    bar(40, 153, 21, stock, 11)
    text(72, 159, "Apple Git 2.54  ·  median of 3", 15, ink, True)
    bar(340, 153, 21, release, 11)
    text(372, 159, "TachyonGit  ·  median of 3", 15, ink, True)
    text(984, 159, "Stock time ÷ final time", 14, muted, False, "rm")

    def section(top, heading, scale, cases):
        bar(40, top, 944, rule, 0.7)
        text(40, top + 24, heading, 14, ink, True)
        text(984, top + 24, f"Scale  0–{scale} s", 13, muted, False, "rm")
        for i, (case, title, detail) in enumerate(cases):
            y = top + 68 + 65 * i
            a, b = measure(case, "stock"), measure(case, "release")
            text(40, y - 9, title, 17, ink, True)
            text(40, y + 12, detail, 14, muted)
            for t, dy, color in ((a, -15, stock), (b, 4, release)):
                width = 510 * t / scale
                bar(293, y + dy, width, color, 11)
                text(303 + width, y + dy + 6, f"{t:.2f} s", 14, ink, color == release)
            text(984, y, f"{a/b:.2f}×", 23, release if a >= b else ink, True, "rm")

    full_scale = max(120, 20 * (1 + int(max(measure(case, label)
                     for case in ("git", "linux-no-checkout", "vscode", "rust")
                     for label in ("stock", "release")) / 20)))
    section(187, "FULL HISTORY AND DEPTH-ONE SNAPSHOTS", full_scale, [
        ("git", "git/git", "Full history and worktree"),
        ("linux-no-checkout", "torvalds/linux", "Depth one, no checkout"),
        ("vscode", "microsoft/vscode", "Depth one, 21,772 paths"),
        ("rust", "rust-lang/rust", "Depth one, 65,761 paths"),
    ])
    section(493, "SPARSE CHECKOUTS AT DEPTH ONE", 30, [
        ("linux-tree", "torvalds/linux", "18 root paths"),
        ("git-tree", "git/git", "532 root paths"),
        ("vscode-tree", "microsoft/vscode", "30 root paths"),
    ])
    bar(40, 738, 944, rule, 0.7)
    text(40, 762, "Each pair uses the same arguments and commit. All checkouts passed independent Git validation.", 14, muted)
    text(40, 786, "Network variation was substantial. Stock Linux sparse runs ranged from 2.65 to 25.42 seconds.", 14, muted)
    return image


if __name__ == "__main__":
    draw(load("clone-results.json")).save(HERE / "clone-times.png", optimize=True)
