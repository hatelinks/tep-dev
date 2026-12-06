#!/usr/bin/env python3
"""Compare metrics with a baseline; warn (never fail by default) on >10% regression.

Usage: perf_budget.py current.json baseline.json [--threshold 10] [--strict]
Emits GitHub Actions ::warning:: lines and a Markdown table (stdout, and
$GITHUB_STEP_SUMMARY if set). Metrics missing in either file are skipped.
"""
import argparse
import json
import os
import sys

# name: (better, absolute target or None, unit)
METRICS = {
    "boot_to_menu_ms": ("lower", 2000, "ms"),
    "input_lat_max_ms": ("lower", 16, "ms"),
    "input_lat_avg_ms": ("lower", 16, "ms"),
    "fps_avg": ("higher", 60, "fps"),
    "fps_min": ("higher", None, "fps"),
    "heap_min_b": ("higher", None, "B"),
    "psram_min_b": ("higher", None, "B"),
    "sd_write_kBps": ("higher", None, "kB/s"),
    "sd_read_kBps": ("higher", None, "kB/s"),
    "bin_size_b": ("lower", None, "B"),
    "js_start_10kb_ms": ("lower", 300, "ms"),
}


def compare(cur, base, threshold=10.0):
    rows, warns = [], []
    for name, (better, target, unit) in METRICS.items():
        if name not in cur:
            continue
        c = cur[name]
        b = base.get(name)
        delta = None
        status = "new"
        if b:
            delta = (c - b) / b * 100.0
            worse = delta > threshold if better == "lower" else delta < -threshold
            status = "WARN" if worse else "ok"
            if worse:
                warns.append(f"{name}: {b} -> {c} {unit} ({delta:+.1f}%, budget {threshold:g}%)")
        tgt = ""
        if target is not None:
            met = c <= target if better == "lower" else c >= target
            tgt = f"{'<=' if better == 'lower' else '>='} {target} {'met' if met else 'NOT met'}"
        rows.append((name, b, c, delta, status, tgt, unit))
    return rows, warns


def markdown(rows):
    out = ["| metric | baseline | current | delta | status | target |", "|---|---|---|---|---|---|"]
    for n, b, c, d, s, t, u in rows:
        ds = "" if d is None else f"{d:+.1f}%"
        out.append(f"| {n} ({u}) | {'' if b is None else b} | {c} | {ds} | {s} | {t} |")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("current")
    ap.add_argument("baseline")
    ap.add_argument("--threshold", type=float, default=10.0)
    ap.add_argument("--strict", action="store_true", help="exit 1 on regression (off by default)")
    a = ap.parse_args(argv)
    cur = json.load(open(a.current))
    base = json.load(open(a.baseline)) if os.path.exists(a.baseline) else {}
    rows, warns = compare(cur, base, a.threshold)
    md = markdown(rows)
    print(md)
    for w in warns:
        print(f"::warning title=Perf budget::{w}")
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:
        with open(summ, "a") as f:
            f.write("## Perf budget\n\n" + md + "\n")
    return 1 if (warns and a.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
