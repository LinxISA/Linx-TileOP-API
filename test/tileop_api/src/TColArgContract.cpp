#include <common/pto_tileop.hpp>

using namespace pto;

// Both layouts use the same input. Equal extrema in distinct rows and
// columns make the lowest-index rule observable after the U32 store.
alignas(32) constinit static __half input[32][2] = {
    {0, 0}, {0, -9}, {9, 0}, {0, -9},
    {-9, 0}, {9, 9}, {-9, 0}, {0, 9},
};

extern "C" {
alignas(32) uint32_t tcolarg_result[8] = {};
}

template <BLayout Layout, int Rows>
void check_column_arg(uint32_t *out) {
  using Source = Tile<Location::Vec, __half, Rows, 4, Layout, Rows, 2>;
  using Result = Tile<Location::Vec, uint32_t, 1, 2, Layout, DYNAMIC, DYNAMIC>;
  global_tensor<__half, RowMajor<Rows, 2>> src_gm(&input[0][0]);
  global_tensor<uint32_t, RowMajor<1, 2>> max_gm(out), min_gm(out + 2);
  Source src;
  Result result;
  TLOAD(src, src_gm);
  TCOLARGMAX(result, src);
  TSTORE(max_gm, result);
  TCOLARGMIN(result, src);
  TSTORE(min_gm, result);
}

// The standalone gfrun fixture ends via the model test finisher. The runner
// checks the raw GM contents against the expected indices.
extern "C" [[noreturn]] void _start() {
  check_column_arg<BLayout::CubeM16, 16>(tcolarg_result);
  check_column_arg<BLayout::CubeM32, 32>(tcolarg_result + 4);
  *reinterpret_cast<volatile uint32_t *>(0x10009000) = 0x5555;
  __builtin_unreachable();
}
