# Baseline measurements

Prerequisite: a full flash dump of the original firmware and a copy of the SD card exist. Only then flash the build under test.

1. Flash the build and insert the SD card. Battery above 50%.
2. Connect USB, open the serial port at 115200 and log it to `boot.log`.
3. Boot time: press RST and time from release to the first menu frame. With `[PERF]` marks in the build, the log gives the exact value.
4. Wheel response: turn the wheel in the main menu for 10 seconds and click 3 times. Note any visible lag. The overlay and the log give the exact latency.
5. FPS: scroll a long list for 10 seconds and note the fps shown in the overlay.
6. Memory: read the `[PERF] ... heap= psram=` lines after boot.
7. SD: run the SD speed test and note the read and write kB/s.
8. Size: take the `.bin` size from CI (`size_report.py`).
9. Build the metrics file: `perf_report.py boot.log -o baseline.json --bin firmware.bin`.

Take the baseline both with and without the overlay (`PERF_OVERLAY_DISABLED`), since the overlay adds a small cost.
