#!/usr/bin/env python3
"""Parse a serial log with [PERF] lines into a metrics JSON.

Usage: perf_report.py serial.log [-o metrics.json] [--bin firmware.bin]
Metrics (all numbers): boot_to_menu_ms, fps_avg, fps_min, heap_min_b, psram_min_b,
input_lat_max_ms, input_lat_avg_ms, sd_write_kBps, sd_read_kBps, bin_size_b.
"""
import argparse
import json
import os
import re
import sys

KV = re.compile(r"(\w+)=([^\s]+)")


def parse(text):
    marks, fps, lat_max, lat_avg = {}, [], [], []
    heap_min, psram_min, sd = [], [], {}
    for line in text.splitlines():
        if "[PERF]" not in line:
            continue
        kv = dict(KV.findall(line))
        if "mark" in kv and "t" in kv:
            marks.setdefault(kv["mark"], int(kv["t"]))
        if "fps" in kv:
            f = float(kv["fps"])
            if f > 0:
                fps.append(f)
            if "heap_min" in kv:
                heap_min.append(int(kv["heap_min"]))
            if "psram_min" in kv:
                psram_min.append(int(kv["psram_min"]))
            if int(kv.get("lat_n", 0)) > 0:
                lat_max.append(int(kv["lat_max_us"]))
                lat_avg.append(int(kv["lat_avg_us"]))
        if "sd_write_kBps" in kv and kv.get("sd_ok") == "1":
            sd = {"sd_write_kBps": int(kv["sd_write_kBps"]), "sd_read_kBps": int(kv["sd_read_kBps"])}
    m = {}
    if "menu_first_frame" in marks:
        m["boot_to_menu_ms"] = round(marks["menu_first_frame"] / 1000, 1)
    if fps:
        m["fps_avg"] = round(sum(fps) / len(fps), 1)
        m["fps_min"] = min(fps)
    if heap_min:
        m["heap_min_b"] = min(heap_min)
    if psram_min:
        m["psram_min_b"] = min(psram_min)
    if lat_max:
        m["input_lat_max_ms"] = round(max(lat_max) / 1000, 2)
        m["input_lat_avg_ms"] = round(sum(lat_avg) / len(lat_avg) / 1000, 2)
    m.update(sd)
    return m, marks


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("-o", "--out")
    ap.add_argument("--bin", help="firmware .bin to record its size")
    a = ap.parse_args(argv)
    with open(a.log, errors="replace") as f:
        m, marks = parse(f.read())
    if a.bin:
        m["bin_size_b"] = os.path.getsize(a.bin)
    out = json.dumps(m, indent=2, sort_keys=True)
    if a.out:
        with open(a.out, "w") as f:
            f.write(out + "\n")
    print(out)
    if marks:
        print("timeline (ms from app start):", file=sys.stderr)
        for k, v in sorted(marks.items(), key=lambda kv: kv[1]):
            print(f"  {v/1000:9.1f}  {k}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
