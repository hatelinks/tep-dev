#include "sd_bench.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef PERF_HOST
#include "esp_timer.h"
static int64_t now_us(void) { return esp_timer_get_time(); }
#else
#include <time.h>
static int64_t now_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000LL + ts.tv_nsec / 1000;
}
#endif

static uint32_t kBps(uint32_t bytes, int64_t us) {
    if(us <= 0) us = 1;
    return (uint32_t)((uint64_t)bytes * 1000000ULL / (uint64_t)us / 1024ULL);
}

SdBenchResult sd_bench_run(const char* dir, uint32_t total, uint32_t chunk) {
    SdBenchResult r = {0};
    r.bytes = total;
    if(chunk == 0) chunk = 4096;
    char path[160];
    snprintf(path, sizeof(path), "%s/perf_bench.tmp", dir);
    uint8_t* buf = malloc(chunk);
    if(!buf) return r;
    for(uint32_t i = 0; i < chunk; i++) buf[i] = (uint8_t)(i * 31u + 7u);

    FILE* f = fopen(path, "wb");
    if(!f) { free(buf); return r; }
    int64_t t0 = now_us();
    uint32_t done = 0;
    while(done < total) {
        uint32_t n = total - done < chunk ? total - done : chunk;
        if(fwrite(buf, 1, n, f) != n) break;
        done += n;
    }
    fflush(f);
    fclose(f); // close included: flushes to the card
    int64_t t1 = now_us();
    if(done != total) { remove(path); free(buf); return r; }

    f = fopen(path, "rb");
    if(!f) { remove(path); free(buf); return r; }
    uint8_t* rb = malloc(chunk);
    if(!rb) { fclose(f); remove(path); free(buf); return r; }
    int verify = 1;
    uint32_t rd = 0;
    int64_t t2 = now_us();
    while(rd < total) {
        uint32_t n = total - rd < chunk ? total - rd : chunk;
        if(fread(rb, 1, n, f) != n) break;
        if(memcmp(rb, buf, n) != 0) verify = 0;
        rd += n;
    }
    int64_t t3 = now_us();
    fclose(f);
    remove(path);
    free(rb);
    free(buf);

    r.ok = (rd == total) && verify;
    r.write_ms = (uint32_t)((t1 - t0) / 1000);
    r.read_ms = (uint32_t)((t3 - t2) / 1000);
    r.write_kBps = kBps(total, t1 - t0);
    r.read_kBps = kBps(total, t3 - t2);
    printf(
        "[PERF] sd_bytes=%u sd_chunk=%u sd_write_kBps=%u sd_read_kBps=%u sd_write_ms=%u sd_read_ms=%u sd_ok=%d\n",
        (unsigned)total, (unsigned)chunk, (unsigned)r.write_kBps, (unsigned)r.read_kBps,
        (unsigned)r.write_ms, (unsigned)r.read_ms, r.ok);
    return r;
}
