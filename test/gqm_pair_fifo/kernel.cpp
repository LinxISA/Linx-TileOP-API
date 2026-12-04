#include <common/pto_gqm.hpp>

#ifndef __linx_gqm_pair
#error "Compile this guest with the paired HL.Q target feature"
#endif

namespace q = pto::gqm;
namespace {
constexpr unsigned Producers = 4, Consumers = 4, Items = 6, Capacity = 4;
constexpr uint64_t Stop = UINT64_C(0xfedcba98765432ff);
constexpr uint64_t End = UINT64_C(0x47514d444f4e4500);
constexpr uint64_t Tag = UINT64_C(0xa500000000000000);
// Test-platform storage. The queue address is 64B aligned; slots follow
// the descriptor in the gfrun/Sail fixture. No software reads queue internals.
template <unsigned N> struct alignas(64) Storage {
  uint64_t header[8];
  q::Entry slots[N];
  uint64_t guard = UINT64_C(0x94ac87364bfa529e);
};
struct Worker {
  uint64_t id, sp, n, code, free, empty_low, empty_high, exits;
};
uint64_t high_word(uint64_t low) {
  return (low << 23 | low >> 41) ^ UINT64_C(0xdebc753ba9812347);
}
} // namespace
extern "C" {
Storage<Capacity> qp_queue;
Storage<8> qp_ack;
Storage<4> qp_start;
Storage<3> qp_proceed;
volatile Worker qp_report[8];
volatile q::Entry qp_consumed[Consumers][Items * Producers];
alignas(64) volatile uint64_t qp_done[8];
}
namespace {
void push(uintptr_t queue, uint64_t low, uint64_t high) {
  for (;;) {
    const auto s = q::try_push(queue, low, high);
    if (s.code() == 0)
      return;
    if (s.code() != 1)
      __builtin_trap();
  }
}
q::Entry pop(uintptr_t queue) {
  for (;;) {
    const auto p = q::try_pop(queue);
    if (p.status.code() == 0)
      return p.entry;
    if (p.status.code() != 1 || p.entry.low || p.entry.high)
      __builtin_trap();
  }
}
void collect(uintptr_t queue, unsigned first) {
  unsigned mask = 0;
  while (mask != 15) {
    const auto e = pop(queue);
    if (e.low < first || e.low >= first + 4 || e.high != high_word(e.low))
      __builtin_trap();
    const unsigned bit = 1u << (e.low - first);
    if (mask & bit)
      __builtin_trap();
    mask |= bit;
  }
}
} // namespace
extern "C" [[noreturn]] void _start() {
  uint64_t id, sp;
  asm volatile("C.BSTART.SYS FALL\nSSRGET 0x21, ->%0\nC.BSTART.STD FALL"
               : "=r"(id)::"memory");
  asm volatile("C.BSTART.STD FALL\naddi sp, 0, ->%0" : "=r"(sp));
  if (id >= 8)
    __builtin_trap();
  auto &r = qp_report[id];
  r.id = id;
  r.sp = sp;
  const uintptr_t data = reinterpret_cast<uintptr_t>(&qp_queue);
  const uintptr_t ack = reinterpret_cast<uintptr_t>(&qp_ack);
  const uintptr_t start = reinterpret_cast<uintptr_t>(&qp_start);
  const uintptr_t proceed = reinterpret_cast<uintptr_t>(&qp_proceed);
  if (id == 0) {
    if (q::initialize(proceed, 3).raw != 3 * 16 ||
        q::initialize(ack, 8).raw != 8 * 16 ||
        q::initialize(start, 4).raw != 4 * 16 ||
        q::initialize(data, Capacity).raw != Capacity * 16)
      __builtin_trap();
  } else {
    for (;;) {
      auto s = q::remaining(data);
      if (!s.status.code())
        break;
      if (s.status.code() != 2)
        __builtin_trap();
    }
  }
  if (id < Producers) {
    // Exactly four prefill entries, to force a FULL result before consumers
    // run.
    const uint64_t first = Tag | (id << 32);
    push(data, first, high_word(first));
    r.n = 1;
    push(ack, id, high_word(id));
    if (id == 0) {
      collect(ack, 0);
      auto full = q::try_push(data, Stop, high_word(Stop));
      r.code = full.code();
      if (r.code != 1)
        __builtin_trap();
      for (unsigned c = 0; c < 4; ++c)
        push(start, 1, 2);
      for (unsigned p = 1; p < 4; ++p)
        push(proceed, 3, 4);
    } else {
      const auto gate = pop(proceed);
      if (gate.low != 3 || gate.high != 4)
        __builtin_trap();
    }
    for (unsigned i = 1; i < Items; ++i) {
      const uint64_t low = first | i;
      push(data, low, high_word(low));
      r.n = i + 1;
    }
    push(ack, id + 8, high_word(id + 8));
    if (id == 0) {
      collect(ack, 8);
      for (unsigned c = 0; c < 4; ++c)
        push(data, Stop, high_word(Stop));
      collect(ack, 4);
      auto free = q::remaining(data);
      auto empty = q::try_pop(data);
      r.free = free.count;
      r.empty_low = empty.entry.low;
      r.empty_high = empty.entry.high;
      if (free.status.raw != Capacity || free.count != Capacity ||
          empty.status.code() != 1 || r.empty_low || r.empty_high)
        __builtin_trap();
    }
  } else {
    const auto go = pop(start);
    if (go.low != 1 || go.high != 2)
      __builtin_trap();
    unsigned n = 0;
    for (;;) {
      auto e = pop(data);
      if (e.high != high_word(e.low))
        __builtin_trap();
      if (e.low == Stop)
        break;
      if (n >= Producers * Items)
        __builtin_trap();
      qp_consumed[id - 4][n].low = e.low;
      qp_consumed[id - 4][n].high = e.high;
      ++n;
    }
    r.n = n;
    push(ack, id, high_word(id));
  }
  r.exits = 1;
  qp_done[id] = End | id;
  for (;;)
    asm volatile("" ::: "memory");
}
