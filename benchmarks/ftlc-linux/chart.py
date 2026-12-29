"""Render measured wall times as a fraction of each experiment's paired baseline."""
import json
from pathlib import Path

root = Path(__file__).resolve().parent
svg = ['''<svg xmlns="http://www.w3.org/2000/svg" width="820" height="322" viewBox="0 0 820 322" role="img" aria-labelledby="title desc">
<title id="title">Where checkout time goes</title>
<desc id="desc">Total candidate time relative to each paired stock run. Fetch and indexing alone exceed the ten percent target for a tenfold speedup in every run. Source build time is excluded.</desc>
<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;font-variant-numeric:tabular-nums}</style>
<rect width="820" height="322" rx="16" fill="#101422"/>''']


def label(x, y, value, size=14, color="#f6f8fc", weight=500, anchor="start"):
    svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" '
               f'text-anchor="{anchor}">{value}</text>')


def bar(x, y, width, height, color):
    svg.append(f'<rect x="{x:.2f}" y="{y}" width="{width:.2f}" height="{height}" fill="{color}"/>')


label(26, 37, "Where checkout time goes", 26, weight=700)
label(26, 62, "Total time relative to each paired stock run  ·  Depth one  ·  Bundled client, build excluded", 15, "#bdc5da")
colors = ["#27dfbe", "#a18aff", "#afbdd3"]
for x, color, key in zip([26, 224, 445], colors, ["Fetch and index", "Checkout after fetch", "Other"]):
    bar(x, 84, 15, 10, color)
    label(x+23, 94, key)
label(793, 94, "Stock = 100%", color="#bdc5da", anchor="end")

start, width = 147, 554
for i, (key, title) in enumerate([("adaptive", "Adaptive"), ("subtrees", "Subtrees"), ("stream", "Streaming")]):
    totals = json.loads((root / (key + ".json")).read_text())["observed"]
    y, x = 146 + i * 51, start
    label(26, y+17, title, 16, weight=600)
    bar(x, y, width, 22, "#252c42")
    for field, color in zip(["fetch-and-index", "checkout", "other"], colors):
        n = width * totals[field] / totals["stock_seconds"]
        bar(x, y, n, 22, color)
        x += n
    label(793, y+17, f'{totals["aggregate_speedup"]:.2f}×', 17, weight=700, anchor="end")
target = start + 0.1 * width
bar(target-1, 136, 2, 144, "#ffce69")
label(target, 129, "10× target", 14, "#ffce69", 700, "middle")
for percentage in (0, 25, 50, 75, 100):
    label(start + width * percentage / 100, 301, f"{percentage}%", 13, "#bdc5da", anchor="middle")
svg.append("</svg>")
(root / "phases.svg").write_text("\n".join(svg) + "\n")
