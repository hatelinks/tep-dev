// SD speed test: writes then reads back a file (default 1 MB) and reports kB/s.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    int ok;                 // 1 = both passes completed and data verified
    uint32_t bytes;
    uint32_t write_kBps;
    uint32_t read_kBps;
    uint32_t write_ms;
    uint32_t read_ms;
} SdBenchResult;

// dir: mounted SD directory (e.g. "/sdcard"). Creates and removes "<dir>/perf_bench.tmp".
// chunk: block size (4096 recommended; also try 512 and 16384).
// Prints "[PERF] sd_write_kBps=.. sd_read_kBps=.. ..." through printf.
SdBenchResult sd_bench_run(const char* dir, uint32_t total_bytes, uint32_t chunk);

#ifdef __cplusplus
}
#endif
