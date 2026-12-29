#!/usr/bin/env python3
"""Render a complete ftlc_report.py run as a self-contained README chart."""
import argparse
from html import escape
import json
import math
from pathlib import Path

from actions_report import require
from large import REPOS


def chart(data):
    projects, total = data["projects"], data["observed"]
    samples = data["samples_per_project"]
    pairs = len(REPOS) * samples
    require(set(projects) == set(REPOS) and samples in (1, 2, 3) and not data["exclusions"]
            and data["runner"] == "ubuntu-24.04" and data["valid_pairs"] == total["pairs"] == pairs
            and all(p and p["pairs"] == samples and p["fsck_checks"] == 2 * samples
                    for p in projects.values()), "expected complete verified GitHub Actions results")
    rows = sorted(projects.items(), key=lambda row: (-row[1]["aggregate_speedup"], row[0]))
    stock, tgit = total["stock_seconds"], total["tgit_seconds"]
    speed = stock / tgit
    row_height, top = 33, 222
    bottom = top + len(rows) * row_height
    height = bottom + 76
    bright, soft, green, coral = "#f3f6ff", "#b6c2d9", "#58ebcc", "#ff997e"
    out = [f'''<svg xmlns="http://www.w3.org/2000/svg" width="820" height="{height}" viewBox="0 0 820 {height}" role="img" aria-labelledby="title desc">
<title id="title">GitHub Actions checkout at depth one · FTLC experiment</title>
<desc id="desc">TachyonGit won {total["faster"]} of {pairs} paired trials. Total time went from {stock:.2f} to {tgit:.2f} seconds. Each row compares mean times at the same commit. Bars left of 1× show slower checkouts. The comparison excludes full history and client build time.</desc>
<style>text{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;font-variant-numeric:tabular-nums}}</style>
<defs>
<linearGradient id="header" x2="1" y2=".4"><stop stop-color="#1b1b3b"/><stop offset="1" stop-color="#112938"/></linearGradient>
<linearGradient id="gain"><stop stop-color="#18b5b3"/><stop offset="1" stop-color="#54efc3"/></linearGradient>
</defs>
<rect width="820" height="{height}" rx="18" fill="#0e1422"/>
<path d="M0 18Q0 0 18 0H802Q820 0 820 18V179H0Z" fill="url(#header)"/>''']

    def label(x, y, text, size=15, color=bright, weight=500, anchor="start"):
        out.append(f'<text x="{x:g}" y="{y}" font-size="{size}" fill="{color}" '
                   f'font-weight="{weight}" text-anchor="{anchor}">{escape(text)}</text>')

    def bar(x, y, width, h, color):
        out.append(f'<rect x="{x:.2f}" y="{y}" width="{width:.2f}" height="{h}" rx="3" fill="{color}"/>')

    def line(x, y, end_x, end_y, color="#273045"):
        out.append(f'<path d="M{x:g} {y}L{end_x:g} {end_y}" stroke="{color}"/>')

    label(25, 37, "TachyonGit on GitHub Actions", 27, bright, 700)
    label(794, 35, "Depth 1   ·   FTLC experiment   ·   Linux x64", 15, soft, 600, "end")
    label(24, 101, f"{speed:.2f}×", 53, green if speed > 1 else coral, 700)
    label(27, 124, "Overall speedup", 15, soft)
    for name, seconds, y, color in [("actions/checkout v7", stock, 76, "#aa91ff"),
                                    ("TachyonGit", tgit, 116, "url(#gain)")]:
        label(229, y, name, weight=600)
        bar(392, y - 11, 302 * seconds / max(stock, tgit), 12, color)
        label(794, y, f"{seconds:.2f}s", 17, bright, 600, "end")
    label(26, 161, f"{len(rows)} repositories   ·   {pairs} paired trials   ·   TachyonGit won {total['faster']} of {pairs}",
          15, soft)
    change = 100 * (tgit / stock - 1)
    label(794, 161, f"{abs(change):.1f}% {'less' if change < 0 else 'more'} total time",
          16, green if change < 0 else coral, 650, "end")

    label(26, 207, "Repository", 14, soft, 600)
    label(309, 207, "Checkout v7", 14, soft, 600, "end")
    label(422, 207, "TachyonGit", 14, soft, 600, "end")
    label(794, 207, "Speedup", 14, soft, 600, "end")
    # A shared linear scale keeps the same 1× reference for every repository.
    largest = rows[0][1]["aggregate_speedup"]
    step = max(1, math.ceil((largest - 1) / 4))
    last = 1 + step * max(1, math.ceil((largest - 1) / step))
    low = min(0.5, rows[-1][1]["aggregate_speedup"])
    unit = 256 / (last - low)
    origin = 448 + (1 - low) * unit
    for tick in range(1, last + 1, step):
        x = origin + (tick - 1) * unit
        label(x, 207, f"{tick}×", 13, soft, 600, "middle")
        line(x, top, x, bottom, "#727e9b" if tick == 1 else "#232e42")
    for i, (repo, result) in enumerate(rows):
        y = top + i * row_height
        line(25, y, 795, y, "#212b3e")
        label(26, y + 22, repo, 15, bright, 600)
        label(309, y + 22, f"{result['stock_seconds'] / samples:.2f}s", 15, "#d0c8f5", 500, "end")
        label(422, y + 22, f"{result['tgit_seconds'] / samples:.2f}s", 15, bright, 500, "end")
        ratio = result["aggregate_speedup"]
        dx = (ratio - 1) * unit
        bar(origin + min(dx, 0), y + 11, abs(dx), 11, "url(#gain)" if dx > 0 else coral)
        color = green if dx > 0 else coral if dx < 0 else soft
        shown = f"{ratio:.2f}×"
        if shown == "1.00×" and ratio != 1:
            shown = ">1×" if ratio > 1 else "<1×"
        label(794, y + 22, shown, 16, color, 700, "end")
    line(25, bottom, 795, bottom)
    label(26, bottom + 28, "Mean time per checkout   ·   Speedup = checkout v7 ÷ TachyonGit   ·   Below 1× is slower", 14, soft)
    setup_speed = stock / total["including_build"]
    label(26, bottom + 52, f"Times exclude building the client. Including setup and compilation, overall speedup was {setup_speed:.2f}×.",
          14, soft)
    return "\n".join(out) + "\n</svg>\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("report", type=Path)
    cli.add_argument("svg", type=Path)
    args = cli.parse_args()
    args.svg.write_text(chart(json.loads(args.report.read_bytes())), encoding="utf-8")
