#include "perf_probe.h"

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#ifndef PERF_HOST
#include "esp_heap_caps.h"
#include "esp_timer.h"
static int64_t default_now(void) {
    return esp_timer_get_time();
}
static void default_heap(uint32_t* f, uint32_t* m, uint32_t* pf, uint32_t* pm) {
    *f = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
    *m = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL);
    *pf = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
    *pm = heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM);
}
static void default_log(const char* line) {
    printf("%s\n", line);
}
#else
static int64_t default_now(void) { return 0; }
static void default_heap(uint32_t* f, uint32_t* m, uint32_t* pf, uint32_t* pm) { *f = *m = *pf = *pm = 0; }
static void default_log(const char* line) { puts(line); }
#endif

static PerfPlatform plat = {default_now, default_heap, default_log};

static int64_t win_start_us;
static uint32_t win_frames;
static uint32_t fps_x10;

static bool menu_armed, seen_first_frame;
static int64_t pending_input_us; // 0 = none
static uint32_t lat_last, lat_max, lat_count;
static uint64_t lat_sum;

void perf_init(const PerfPlatform* p) {
    if(p) {
        if(p->now_us) plat.now_us = p->now_us;
        if(p->heap_stats) plat.heap_stats = p->heap_stats;
        if(p->log_line) plat.log_line = p->log_line;
    }
    win_start_us = plat.now_us();
    win_frames = 0;
    fps_x10 = 0;
    pending_input_us = 0;
    menu_armed = seen_first_frame = false;
    lat_last = lat_max = lat_count = 0;
    lat_sum = 0;
}

void perf_mark(const char* name) {
    char line[96];
    snprintf(line, sizeof(line), "[PERF] t=%lld mark=%s", (long long)plat.now_us(), name);
    plat.log_line(line);
}

void perf_input_event(void) {
    // keep the oldest unanswered event: latency is measured from the first one
    if(pending_input_us == 0) {
        int64_t t = plat.now_us();
        pending_input_us = t ? t : 1;
    }
}

void perf_arm_menu_mark(void) {
    menu_armed = true;
}

void perf_frame_done(void) {
    int64_t now = plat.now_us();
    if(!seen_first_frame) {
        seen_first_frame = true;
        perf_mark("first_frame");
    }
    if(menu_armed) {
        menu_armed = false;
        perf_mark("menu_first_frame");
    }
    if(pending_input_us) {
        lat_last = (uint32_t)(now - pending_input_us);
        if(lat_last > lat_max) lat_max = lat_last;
        lat_sum += lat_last;
        lat_count++;
        pending_input_us = 0;
    }
    win_frames++;
    int64_t dt = now - win_start_us;
    if(dt >= 1000000) {
        fps_x10 = (uint32_t)((uint64_t)win_frames * 10000000ULL / (uint64_t)dt);
        win_frames = 0;
        win_start_us = now;
    }
}

void perf_snapshot(PerfSnapshot* o) {
    memset(o, 0, sizeof(*o));
    o->fps_x10 = fps_x10;
    plat.heap_stats(&o->heap_free, &o->heap_min_free, &o->psram_free, &o->psram_min_free);
    o->lat_last_us = lat_last;
    o->lat_max_us = lat_max;
    o->lat_count = lat_count;
    o->lat_avg_us = lat_count ? (uint32_t)(lat_sum / lat_count) : 0;
}

size_t perf_overlay_text(char* buf, size_t cap) {
    PerfSnapshot s;
    perf_snapshot(&s);
    int n = snprintf(
        buf, cap, "%u.%ufps %uk/%uk lat %ums",
        (unsigned)(s.fps_x10 / 10), (unsigned)(s.fps_x10 % 10),
        (unsigned)(s.heap_free / 1024), (unsigned)(s.psram_free / 1024),
        (unsigned)(s.lat_last_us / 1000));
    return n < 0 ? 0 : (size_t)n;
}

void perf_log_snapshot(void) {
    PerfSnapshot s;
    char line[192];
    perf_snapshot(&s);
    snprintf(
        line, sizeof(line),
        "[PERF] t=%lld fps=%u.%u heap=%u heap_min=%u psram=%u psram_min=%u lat_us=%u lat_max_us=%u lat_avg_us=%u lat_n=%u",
        (long long)plat.now_us(), (unsigned)(s.fps_x10 / 10), (unsigned)(s.fps_x10 % 10),
        (unsigned)s.heap_free, (unsigned)s.heap_min_free, (unsigned)s.psram_free,
        (unsigned)s.psram_min_free, (unsigned)s.lat_last_us, (unsigned)s.lat_max_us,
        (unsigned)s.lat_avg_us, (unsigned)s.lat_count);
    plat.log_line(line);
}

#ifndef PERF_HOST
static void periodic_cb(void* arg) {
    (void)arg;
    perf_log_snapshot();
}

void perf_start_periodic_log(void) {
    static esp_timer_handle_t timer;
    if(timer) return;
    const esp_timer_create_args_t args = {.callback = periodic_cb, .name = "perf_log"};
    if(esp_timer_create(&args, &timer) == ESP_OK) esp_timer_start_periodic(timer, 1000000);
}
#else
void perf_start_periodic_log(void) {}
#endif
