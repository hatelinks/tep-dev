#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../firmware/perf_probe.h"
#include "../firmware/sd_bench.h"

static int64_t t;
static char last[256];
static int64_t now(void) { return t; }
static void heap(uint32_t* f, uint32_t* m, uint32_t* pf, uint32_t* pm) { *f = 150000; *m = 120000; *pf = 7000000; *pm = 6900000; }
static void log_cb(const char* l) { snprintf(last, sizeof last, "%s", l); }

int main(void) {
    PerfPlatform p = {now, heap, log_cb};
    t = 1000;
    perf_init(&p);
    perf_arm_menu_mark();
    t += 1; perf_frame_done();
    assert(strstr(last, "mark=menu_first_frame"));
    // 60 fps for 2 s with one input event
    for(int i = 1; i <= 120; i++) {
        t = 1000 + (int64_t)i * 16667;
        if(i == 30) { perf_input_event(); t += 9000; }
        perf_frame_done();
    }
    PerfSnapshot s; perf_snapshot(&s);
    assert(s.fps_x10 >= 590 && s.fps_x10 <= 610);
    assert(s.lat_count == 1 && s.lat_last_us == 9000 && s.lat_max_us == 9000);
    assert(s.heap_free == 150000);
    char b[64]; perf_overlay_text(b, sizeof b);
    assert(strstr(b, "fps") && strstr(b, "lat 9ms"));
    perf_mark("menu_first_frame");
    assert(strstr(last, "mark=menu_first_frame"));
    perf_log_snapshot();
    assert(strstr(last, "heap_min=120000") && strstr(last, "lat_max_us=9000"));
    SdBenchResult r = sd_bench_run("/tmp", 1024 * 1024, 4096);
    assert(r.ok && r.bytes == 1048576);
    puts("c tests ok");
    return 0;
}
