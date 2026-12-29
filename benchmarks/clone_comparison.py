#!/usr/bin/env python3
"""Regenerate the README charts from verified clone and Actions reports."""
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
WIDTH, LEFT, TOP, ROW = 820, 178, 152, 70
TICK, TICK_WIDTH = 30, 84
SERIES = (
    ("stock_seconds", "Git full clone", "#9cacc7", "#d2dceb"),
    ("worker_ready", "tgit ready to edit", "#27dfbe", "#51f0ce"),
    ("worker_total", "tgit finish", "#9363ff", "#b89aff"),
)


def verified(data):
    rows = [r for r in data["rows"] if r["status"] == "Verified"
            and all(r.get(key) is not None for key, *_ in SERIES)]
    if len(rows) != 8 or len({r["repo"] for r in rows}) != len(rows):
        raise ValueError("Expected eight distinct verified projects with both worker timings")
    for r in rows:
        if not (all(0 < r[key] < math.inf for key, *_ in SERIES)
                and r["worker_ready"] <= r["worker_total"]
                and not r.get("stock_lower_bound_seconds") and not r.get("unverified_stock_seconds")):
            raise ValueError(f"Invalid trial for {r['repo']}")
    return sorted(rows, key=lambda r: -r["stock_seconds"])


def frame(bottom, title, description):
    height = bottom + 51
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img" aria-labelledby="title description">',
        f'<title id="title">{escape(title)}</title>',
        f'<desc id="description">{escape(description)}</desc>',
        '<style>text {font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; '
        'font-variant-numeric: tabular-nums} .value {paint-order:stroke;stroke:#101422;'
        'stroke-width:4;stroke-linejoin:round}</style>',
        '<defs>',
        '<linearGradient id="header" x2="1" y2="0">'
        '<stop stop-color="#171d30"/><stop offset="1" stop-color="#1f193a"/></linearGradient>',
        '</defs>',
        f'<rect width="{WIDTH}" height="{height}" rx="17" fill="#101422"/>',
        f'<path d="M0 17Q0 0 17 0H{WIDTH-17}Q{WIDTH} 0 {WIDTH} 17V113H0Z" fill="url(#header)"/>',
    ]

    def text(x, y, value, size, fill="#f6f8fc", weight=400, extra=""):
        svg.append(f'<text x="{x}" y="{y}" fill="{fill}" font-size="{size}" '
                   f'font-weight="{weight}"{extra}>{escape(value)}</text>')

    def line(x1, y1, x2, y2, color="#293046"):
        svg.append(f'<path d="M{x1} {y1}L{x2} {y2}" stroke="{color}" fill="none"/>')

    return svg, text, line


def chart(data):
    rows = verified(data)
    machine = data["settings"]["worker"]["machine"]["machdep.cpu.brand_string"]
    bottom = TOP + len(rows) * ROW
    svg, text, line = frame(bottom, "Time to edit and time to finish a GitHub clone",
                            "Eight verified GitHub clones, in seconds. Each group shows "
                            "Git full clone time, tgit time to editable files, and tgit time to full history. "
                            "Ratios divide Git full clone time by each tgit time. All bars start at zero.")
    text(25, 38, "Time to edit and time to finish a clone", 28, weight=700,
         extra=' letter-spacing="-0.8"')
    text(26, 63, "In parallel mode, tgit makes files editable while the rest of the history downloads.",
         15, "#c4cade")
    for x, (_, label, color, _) in zip((26, 171, 342), SERIES):
        svg.append(f'<rect x="{x}" y="87" width="17" height="10" rx="2" fill="{color}"/>')
        text(x + 24, 97, label, 14, weight=600)
    text(WIDTH-25, 97, "Speedup = Git full clone ÷ tgit time", 14, "#d5ceef", 500,
         ' text-anchor="end"')
    text(26, TOP-13, "Repository", 13, "#aebad2", 600)
    for i in range(7):
        x = LEFT + i * TICK_WIDTH
        line(x, TOP, x, bottom, "#505a70" if not i else "#242b3d")
        text(x, TOP-13, f"{TICK*i}s", 13, "#aebad2", 500, ' text-anchor="middle"')
    line(25, TOP, WIDTH-25, TOP)
    for i, r in enumerate(rows):
        y = TOP + i * ROW
        svg.append('<g>')
        text(26, y+32, r["repo"], 16, weight=600, extra=' letter-spacing="-0.25"')
        text(26, y+51, f'{r["files"]:,} paths', 13, "#a6b2c9")
        for j, (key, label, color, label_color) in enumerate(SERIES):
            seconds = r[key]
            length = seconds * TICK_WIDTH / TICK
            if LEFT + length > WIDTH - 122:
                raise ValueError("Adjust the shared scale for this dataset")
            cy = y + 17 + j * 18
            ratio = f'{r["stock_seconds"]/seconds:.2f}×' if j else ""
            description = f"{r['repo']} · {label} · {seconds:.2f}s {ratio}".strip()
            svg.append(f'<rect x="{LEFT}" y="{cy-5}" width="{length:.3f}" height="10" '
                       f'rx="2" fill="{color}"><title>{escape(description)}</title></rect>')
            tag = (f'<tspan dx="9" fill="{label_color}" font-weight="700">{ratio}</tspan>'
                   if ratio else "")
            svg.append(f'<text class="value" x="{LEFT+length+8:.3f}" y="{cy+4.8:.1f}" '
                       f'fill="{label_color}" font-size="14" font-weight="500">{seconds:.2f}s{tag}</text>')
        svg.append('</g>')
        line(25, y + ROW, WIDTH-25, y + ROW)
    text(26, bottom+30, f"{machine}   ·   Fresh GitHub clones   ·   One trial per project and mode   ·   Shared bandwidth",
         13, "#aebad2", 500)
    svg.append('</svg>')
    return "\n".join(svg) + "\n"


def actions_chart(data):
    projects = data["projects"]
    if not (data["runner"] == "ubuntu-24.04" and data["samples_per_project"] == 2
            and data["expected_repos"] == data["covered_repos"] == len(projects) == 20
            and data["expected_pairs"] == data["valid_pairs"] == 40):
        raise ValueError("Expected two verified Actions trials on each of 20 projects")
    for name, r in projects.items():
        if not (r and r["pairs"] == 2 and r["fsck_checks"] == 4 and all(
                0 < r[k] < math.inf for k in ("stock_median", "tgit_median", "ratio_of_medians"))):
            raise ValueError(f"Invalid Actions measurements for {name}")
    rows = sorted(projects.items(), key=lambda item: -item[1]["ratio_of_medians"])
    pitch, center = 32, 595
    bottom = TOP + pitch * len(rows)
    release = data.get("release")
    heading = "GitHub Actions checkout times" + (f" · {release}" if release else "")
    svg, text, line = frame(bottom, heading,
                            "Median times for two paired depth-one checkouts per repository. "
                            "Bars divide median checkout v7 time by median tgit time. "
                            "Values under one mean tgit took longer.")
    end = ' text-anchor="end"'
    text(25, 38, heading, 28, weight=700, extra=' letter-spacing="-0.8"')
    text(26, 63, "Depth 1   ·   Two paired trials per repository   ·   Median times in seconds", 15, "#c4cade")
    for x, label, color in ((26, "tgit slower", SERIES[2][2]), (162, "tgit faster", SERIES[1][2])):
        svg.append(f'<rect x="{x}" y="87" width="17" height="10" rx="2" fill="{color}"/>')
        text(x + 24, 97, label, 14, weight=600)
    text(WIDTH-25, 97, "Speedup = checkout v7 median ÷ tgit median", 14, "#d5ceef", 500, end)
    text(26, TOP-13, "Repository", 13, "#aebad2", 600)
    text(286, TOP-13, "Checkout v7", 13, "#aebad2", 600, end)
    text(372, TOP-13, "tgit", 13, "#aebad2", 600, end)
    # Reciprocal ratios such as 2x and 0.5x extend equally far from parity.
    extent = max(1, math.ceil(max(abs(math.log2(r["ratio_of_medians"])) for _, r in rows)))
    scale = 142 / extent
    for tick in (-extent, 0, extent):
        x = center + tick * scale
        line(x, TOP, x, bottom, "#65708a" if not tick else "#293046")
        text(x, TOP-13, f"{2**tick:g}×", 13, "#aebad2", 600, ' text-anchor="middle"')
    line(25, TOP, WIDTH-25, TOP)
    for i, (repo, r) in enumerate(rows):
        y = TOP + i * pitch + pitch // 2
        ratio = r["ratio_of_medians"]
        dx = math.log2(ratio) * scale
        _, _, bar, ink = SERIES[1 if dx > 0 else 2 if dx < 0 else 0]
        text(26, y+5, repo, 14.5, weight=600)
        for x, field in ((286, "stock_median"), (372, "tgit_median")):
            text(x, y+5, f"{r[field]:.2f}s", 14, "#d2dceb", 500, end)
        svg.append(f'<rect x="{center+min(0, dx):.3f}" y="{y-5}" width="{abs(dx):.3f}" '
                   f'height="10" rx="2" fill="{bar}"/>')
        label = f"{ratio:.3f}×" if 0 < abs(ratio - 1) < 0.005 else f"{ratio:.2f}×"
        text(round(center+dx, 3) + (-8 if dx < 0 else 8), y+5, label, 14, ink, 700,
             (end if dx < 0 else "") + ' class="value"')
        line(25, y + pitch//2, WIDTH-25, y + pitch//2)
    text(26, bottom+30, "Ubuntu 24.04 x64   ·   Log scale centered on 1×   ·   Below 1× means tgit took longer.",
         13, "#aebad2", 500)
    return "\n".join(svg + ["</svg>"]) + "\n"


if __name__ == "__main__":
    source = json.loads((HERE / "large-results.json").read_text(encoding="utf-8"))
    (HERE / "clone-comparison.svg").write_text(chart(source), encoding="utf-8")
    actions = HERE / "actions-results.json"
    if actions.exists():
        source = json.loads(actions.read_text(encoding="utf-8"))
        (HERE / "actions-comparison.svg").write_text(actions_chart(source), encoding="utf-8")
