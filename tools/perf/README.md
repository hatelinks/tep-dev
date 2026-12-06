# tools/perf

Measurement and budget tooling for the firmware.

Targets: boot to menu <= 2 s, input-to-frame latency <= 16 ms, 60 fps in menus, JS script start <= 300 ms (10 KB script). Budgets are warnings only: a regression above 10% against the baseline raises a warning, it does not fail the build.

| File | Purpose |
|---|---|
| `firmware/perf_probe.{h,c}` | FPS, input-to-frame latency, heap/PSRAM, boot marks, overlay text. No allocations |
| `firmware/sd_bench.{h,c}` | SD test: write and read 1 MB with data verification, kB/s |
| `perf_report.py` | Serial log with `[PERF]` lines to `metrics.json` |
| `perf_budget.py` | Compare with `baseline.json`, `::warning::` above 10% |
| `size_report.py` | `.bin` size and delta against the baseline |
| `ci/perf-budget.yml` | Workflow template for the firmware repository |
| `docs/baseline-instruction.md` | Baseline measurement procedure |

## Wiring into the firmware (Furi, ESP-IDF)

1. Add `perf_probe.c` and `sd_bench.c` to a component; call `perf_init(NULL)` at the start of `app_main`.
2. Marks: `perf_mark("app_main")`, `"services_ready"`; call `perf_arm_menu_mark()` so the next frame emits `menu_first_frame`.
3. Input: `perf_input_event()` where the input driver detects a wheel turn or click. Frame: `perf_frame_done()` right after a frame is pushed to the display.
4. Overlay: draw the string from `perf_overlay_text()` in the canvas commit path. Periodic log: `perf_start_periodic_log()`.
5. SD bench: call `sd_bench_run("/sdcard", 1 << 20, 4096)` from a small app and show the result.

Limitations: timestamps count from `esp_timer` start, so about 0.2-0.4 s of ROM and bootloader time is not included. Input latency starts when the driver sees the event, so the wheel polling period is not included.

## Tests

```
gcc -DPERF_HOST -o /tmp/perf_t tests/test_perf_probe.c firmware/perf_probe.c firmware/sd_bench.c && /tmp/perf_t
python3 -m pytest tests
```

`baseline.json` is filled from measurements on the device.
