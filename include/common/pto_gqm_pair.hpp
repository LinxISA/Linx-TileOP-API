#ifndef PTO_GQM_PAIR_HPP
#define PTO_GQM_PAIR_HPP

#include <stdint.h>

#ifndef __linx_gqm_pair
#error "This header requires the paired Linx HL.Q ABI"
#endif

namespace pto::gqm {

struct Entry {
  uint64_t low, high;
};
static_assert(sizeof(Entry) == 16);
struct Status {
  uint64_t raw;
  unsigned code() const { return static_cast<unsigned>(raw >> 62); }
  unsigned count() const { return raw & 0x1fffu; }
  bool ok() const { return code() == 0; }
};
struct PopResult {
  Status status;
  Entry entry;
};
struct CountResult {
  Status status;
  uint64_t count;
};

inline Status initialize(uintptr_t base, uint64_t config) {
  uint64_t status;
  asm volatile("C.BSTART.STD FALL\nhl.qinit.inter [%1], %2, ->%0"
               : "=r"(status)
               : "r"(base), "r"(config)
               : "memory");
  return {status};
}
inline CountResult remaining(uintptr_t base) {
  uint64_t status, count;
  asm volatile("C.BSTART.STD FALL\nhl.qrmncnt.inter [%2], ->%0, %1"
               : "=&r"(status), "=&r"(count)
               : "r"(base)
               : "memory");
  return {{status}, count};
}
inline Status try_push(uintptr_t base, uint64_t low, uint64_t high) {
  uint64_t status;
  asm volatile("C.BSTART.STD FALL\nhl.qpush.inter.rl [%1], %2, %3, ->%0"
               : "=r"(status)
               : "r"(base), "r"(low), "r"(high)
               : "memory");
  return {status};
}
inline PopResult try_pop(uintptr_t base) {
  uint64_t status, low, high;
  asm volatile("C.BSTART.STD FALL\nhl.qpop.inter.aq [%3], ->%0, %1, %2"
               : "=&r"(status), "=&r"(low), "=&r"(high)
               : "r"(base)
               : "memory");
  return {{status}, {low, high}};
}

} // namespace pto::gqm
#endif
