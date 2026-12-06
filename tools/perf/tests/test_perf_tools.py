import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import perf_report, perf_budget

LOG = """boot junk
[PERF] t=412000 mark=app_main
[PERF] t=1650000 mark=menu_first_frame
[PERF] t=2000000 fps=58.0 heap=150000 heap_min=120000 psram=7000000 psram_min=6900000 lat_us=9000 lat_max_us=11000 lat_avg_us=8000 lat_n=4
[PERF] t=3000000 fps=60.0 heap=149000 heap_min=118000 psram=7000000 psram_min=6900000 lat_us=9000 lat_max_us=12000 lat_avg_us=9000 lat_n=9
[PERF] sd_bytes=1048576 sd_chunk=4096 sd_write_kBps=900 sd_read_kBps=2000 sd_write_ms=1100 sd_read_ms=500 sd_ok=1
"""

def test_parse():
    m, marks = perf_report.parse(LOG)
    assert m["boot_to_menu_ms"] == 1650.0
    assert m["fps_min"] == 58.0 and m["fps_avg"] == 59.0
    assert m["heap_min_b"] == 118000
    assert m["input_lat_max_ms"] == 12.0
    assert m["sd_read_kBps"] == 2000

def test_budget_warns_over_10pct_only():
    base = {"boot_to_menu_ms": 1000, "fps_avg": 60, "bin_size_b": 1000}
    cur = {"boot_to_menu_ms": 1099, "fps_avg": 50, "bin_size_b": 1101}
    rows, warns = perf_budget.compare(cur, base)
    names = " ".join(warns)
    assert "fps_avg" in names and "bin_size_b" in names and "boot_to_menu_ms" not in names

def test_cli_exit_zero(tmp_path):
    c = tmp_path / "c.json"; b = tmp_path / "b.json"
    c.write_text(json.dumps({"fps_avg": 10})); b.write_text(json.dumps({"fps_avg": 60}))
    script = os.path.join(os.path.dirname(HERE), "perf_budget.py")
    r = subprocess.run([sys.executable, script, str(c), str(b)], capture_output=True, text=True)
    assert r.returncode == 0 and "::warning" in r.stdout
    r = subprocess.run([sys.executable, script, str(c), str(b), "--strict"], capture_output=True, text=True)
    assert r.returncode == 1
