#!/usr/bin/env python3
"""Size report for CI: bin size, delta vs baseline, optional `idf.py size --format json` totals.

Usage: size_report.py firmware.bin [--baseline baseline.json] [--idf-size size.json] -o metrics.json
Writes metrics.json containing bin_size_b (merge with device metrics by perf_budget).
"""
import argparse
import json
import os
import sys


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("bin")
    ap.add_argument("--baseline")
    ap.add_argument("--idf-size", help="JSON from idf_size.py --format json (optional)")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args(argv)
    m = {"bin_size_b": os.path.getsize(a.bin)}
    lines = [f"bin: {m['bin_size_b']} B ({m['bin_size_b']/1024/1024:.2f} MiB)"]
    if a.idf_size and os.path.exists(a.idf_size):
        d = json.load(open(a.idf_size))
        for k in ("total_size", "used_flash", "used_dram", "used_iram"):
            if isinstance(d, dict) and k in d:
                lines.append(f"{k}: {d[k]}")
    if a.baseline and os.path.exists(a.baseline):
        b = json.load(open(a.baseline)).get("bin_size_b")
        if b:
            lines.append(f"vs baseline {b}: {(m['bin_size_b']-b)/b*100:+.2f}%")
    json.dump(m, open(a.out, "w"), indent=2)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
