#pragma once
#include <array>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <mutex>
#include <vector>
#include <cstdint>

namespace HostEvents {
struct Entry {uint64_t sequence=0;const char* type="";uint64_t job=0,item=0,detail=0;};
inline std::mutex guard;
inline std::array<Entry,512> ring{};
inline uint64_t sequence=0;
inline std::atomic<int64_t> observeUntil{0};
inline int64_t nowMs() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
inline void add(const char* type,uint64_t job=0,uint64_t item=0,uint64_t detail=0) {
    std::lock_guard<std::mutex> lock(guard);
    ++sequence;ring[(sequence-1)%ring.size()]={sequence,type,job,item,detail};
}
inline std::vector<Entry> since(uint64_t after) {
    observeUntil.store(nowMs()+30000);
    std::lock_guard<std::mutex> lock(guard);
    std::vector<Entry> rows;
    uint64_t oldest=sequence>ring.size()?sequence-ring.size():0;
    for(uint64_t i=(std::max)(after,oldest);i<sequence;i++)rows.push_back(ring[i%ring.size()]);
    return rows;
}
}
