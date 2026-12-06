// perf_probe: FPS, input latency, heap and boot-timeline probes (ESP-IDF 5.x / Furi).
// Zero-allocation, safe to call from the GUI thread and input ISR-deferred code.
#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    uint32_t fps_x10;          // frames per second * 10, last full 1 s window
    uint32_t heap_free;        // internal heap, bytes
    uint32_t heap_min_free;    // internal heap low-water mark, bytes
    uint32_t psram_free;       // PSRAM, bytes
    uint32_t psram_min_free;   // PSRAM low-water mark, bytes
    uint32_t lat_last_us;      // last input->frame latency
    uint32_t lat_max_us;       // max since reset
    uint32_t lat_avg_us;       // average since reset
    uint32_t lat_count;        // samples
} PerfSnapshot;

// Platform hooks: defaults use esp_timer / heap_caps. Host tests override.
typedef struct {
    int64_t (*now_us)(void);
    void (*heap_stats)(uint32_t* free, uint32_t* min_free, uint32_t* psram_free, uint32_t* psram_min);
    void (*log_line)(const char* line);
} PerfPlatform;

void perf_init(const PerfPlatform* platform); // NULL = ESP-IDF defaults

// Boot timeline: prints "[PERF] t=<us> mark=<name>". Time is since esp_timer start
// (app start; ROM+bootloader time before it, ~0.2-0.4 s, is not included).
// Use marks: "app_main", "services_ready", "gui_ready", "menu_first_frame".
void perf_mark(const char* name);

// Call when an input event (wheel tick, click, back) is detected in the input driver.
void perf_input_event(void);
// Call once after each frame is fully pushed to the display (end of canvas commit/flush).
void perf_frame_done(void);

// Arm the "menu_first_frame" mark: emitted on the next perf_frame_done() after this call.
// A "first_frame" mark is always emitted on the very first frame.
void perf_arm_menu_mark(void);
// ESP-IDF only: start a 1 s esp_timer that calls perf_log_snapshot().
void perf_start_periodic_log(void);

void perf_snapshot(PerfSnapshot* out);
// One-line text for the overlay, e.g. "60.0fps 142k/6.9M lat 9ms". Returns length.
size_t perf_overlay_text(char* buf, size_t cap);
// Print "[PERF] fps=.. heap=.. ..." line; call every ~1 s from a timer.
void perf_log_snapshot(void);

#ifdef __cplusplus
}
#endif
