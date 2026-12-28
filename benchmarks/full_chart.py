#!/usr/bin/env python3
"""Plot raw pack-size samples from verified git/git runs in full.py. Needs Pillow."""
import argparse
from functools import lru_cache
import json
from math import ceil, floor, isfinite, log10
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
MIB = 2 ** 20
# Series retain their order, color and marker even when an experiment is absent.
SERIES = {
    "stock": ("Stock Git", "#415D7C", "circle"),
    "eight": ("Eight connections", "#007A6D", "square"),
    "ranges": ("History ranges", "#BC5A13", "diamond"),
    "thin": ("Thin packs", "#7550A6", "triangle"),
}
INK, MUTED, GRID, AXIS = "#142A3B", "#485F70", "#DCE5EB", "#8CA1B0"
SCALE = 3


@lru_cache(None)
def font(size, bold):
    possible = [
        Path("/System/Library/Fonts/Supplemental") / ("Arial Bold.ttf" if bold else "Arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu") / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
    ]
    path = next((p for p in possible if p.exists()), None)
    if not path:
        raise SystemExit("Install Arial or DejaVu Sans to render the chart")
    return ImageFont.truetype(str(path), size * SCALE)


def select(data):
    rows = {}
    for row in data["runs"]:
        label, state = row["label"], row.get("state", {})
        if (row["repo"] != "git/git" or label not in SERIES or label in rows or "error" in row
                or (label != "stock" and not row.get("native_complete"))
                or state.get("fsck_full") != "ok" or not state.get("clean")
                or not state.get("reachable_sha256")
                or any(state.get(k) is not False for k in ("shallow", "promisor", "alternates"))):
            continue
        points = row.get("pack_samples", [])
        if (not points or any(not isfinite(t) or t < 0 or n < 0 for t, n in points)
                or any(a[0] > b[0] for a, b in zip(points, points[1:]))
                or points[-1][1] != row["pack_bytes"] or abs(points[-1][0] - row["seconds"]) > 0.001):
            raise ValueError("invalid pack samples for " + label)
        rows[label] = row
    if "stock" not in rows:
        raise ValueError("no verified git/git stock run")
    for label, row in rows.items():
        if row["state"] != rows["stock"]["state"] or row["command"][1:] != rows["stock"]["command"][1:]:
            raise ValueError("clone arguments or verified state differ for " + label)
    return {key: rows[key] for key in SERIES if key in rows}


def ticks(limit, target):
    base = 10 ** floor(log10(limit / target))
    step = min(k * base for k in (1, 2, 2.5, 5, 10) if k * base >= limit / target)
    return [i * step for i in range(ceil(limit / step) + 1)]


def draw(data):
    rows = select(data)
    state = rows["stock"]["state"]
    cols = 1160
    image = Image.new("RGB", (cols * SCALE, 740 * SCALE), "white")
    pen = ImageDraw.Draw(image)

    def text(x, y, value, size=15, bold=False, color=INK, anchor="lm"):
        pen.text((x * SCALE, y * SCALE), value, font=font(size, bold),
                 fill=color, anchor=anchor)

    def line(points, color, weight=1):
        pen.line([(round(x * SCALE), round(y * SCALE)) for x, y in points],
                 fill=color, width=max(1, round(weight * SCALE)), joint="curve")

    def marker(x, y, label):
        _, color, shape = SERIES[label]
        for radius, fill in ((7, "white"), (5, color)):
            a, b, r = round(x * SCALE), round(y * SCALE), radius * SCALE
            box = (a-r, b-r, a+r, b+r)
            if shape == "circle":
                pen.ellipse(box, fill=fill)
            elif shape == "square":
                pen.rectangle(box, fill=fill)
            elif shape == "diamond":
                r = round(r * 1.2)
                pen.polygon([(a, b-r), (a+r, b), (a, b+r), (a-r, b)], fill=fill)
            elif shape == "triangle":
                r = round(r * 1.2)
                pen.polygon([(a, b-r), (a+r, b+r), (a-r, b+r)], fill=fill)

    cpu = data["machine"].get("machdep.cpu.brand_string") or data["machine"]["arch"]
    text(42, 33, "TACHYONGIT    /    " + cpu.upper(), 13, True, "#007A6D")
    text(1118, 33, "git/git    ·    " + state["head"][:12], 14, True, MUTED, "rm")
    text(40, 76, "Pack data on disk during a full clone", 35, True)
    text(42, 118, "Each line follows one fresh GitHub clone of git/git from launch through checkout and process exit.",
         17, color=MUTED)

    left, right, top, bottom = 87, 794, 192, 564
    xs = ticks(1.035 * max(r["seconds"] for r in rows.values()), 9)
    ys = ticks(1.03 * max(n for row in rows.values() for _, n in row["pack_samples"]) / MIB, 7)

    def pos(t, n):
        return left + t / xs[-1] * (right-left), bottom - n / MIB / ys[-1] * (bottom-top)

    text(left, 161, "Pack size (MiB)", 15, True)
    for t in xs:
        x, _ = pos(t, 0)
        line([(x, top), (x, bottom)], "#EBF0F3", 0.85)
        text(x, bottom+21, f"{t:g}", 14, color=MUTED, anchor="mm")
    for n in ys:
        _, y = pos(0, n * MIB)
        line([(left, y), (right, y)], GRID)
        text(left-13, y, f"{n:g}", 14, color=MUTED, anchor="rm")
    line([(left, top), (left, bottom), (right, bottom)], AXIS, 1.1)
    text((left + right)/2, 619, "Elapsed time (seconds)", 15, True, anchor="mm")

    # Connect only recorded observations. Never interpolate between trials or
    # enforce monotonicity, since on-disk temporary files can disappear.
    for key, row in rows.items():
        points = [pos(t, n) for t, n in row["pack_samples"]]
        line(points, SERIES[key][1], 2.8)
    for key, row in rows.items():
        marker(*pos(*row["pack_samples"][-1]), key)

    # A separate endpoint key avoids collisions when multiple trials finish
    # at similar times and sizes, without shifting or smoothing their samples.
    text(842, 161, "At process exit", 15, True)
    span = min(113, 368 / len(rows))
    for i, (key, row) in enumerate(rows.items()):
        name, color, _ = SERIES[key]
        if key in ("eight", "ranges"):
            match = re.search(r"fetching (\d+) batches over \d+ lanes", row.get("stderr", ""))
            if match:
                name = match[1] + " history ranges"
        y = top + i * span
        line([(842, y), (1118, y)], GRID)
        line([(843, y+24), (869, y+24)], color, 2.8)
        marker(869, y+24, key)
        text(886, y+24, name, 16, True)
        text(842, y+58, f'{row["seconds"]:.2f} s', 23, True, color)
        text(1118, y+58, f'{row["pack_bytes"]/MIB:.1f} MiB', 16, color=MUTED, anchor="rm")

    line([(42, 650), (1118, 650)], GRID)
    text(42, 679, f'First verified trial per variant. All {state["reachable_objects"]:,} reachable objects and '
         f'{state["tracked"]:,} tracked paths matched stock Git.', 15, color=MUTED)
    text(42, 707, "Samples every 0.25 s and at exit include temporary pack files. Buffering and pack replay can affect their size.",
         15, color=MUTED)
    return image.resize((cols * 2, 1480), Image.Resampling.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=HERE / "full-results.json")
    parser.add_argument("--output", type=Path, default=HERE / "full-progress.png")
    args = parser.parse_args()
    draw(json.loads(args.input.read_text())).save(args.output, optimize=True)


if __name__ == "__main__":
    main()
