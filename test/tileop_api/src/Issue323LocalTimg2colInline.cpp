// Compile/assembly fixtures for #323; model execution is a separate check.
// Each entry owns its Tile so no partially defined Tile crosses its ABI.
#include <common/pto_tileop.hpp>

using namespace pto;

// NHWC [1,16,8,3], 1x1, no padding, unit dilation and stride.
constexpr TIMG2COLParams imageParams{
    16ULL | (8ULL << 16) | (3ULL << 32) | (1ULL << 48) | (1ULL << 56),
    (1ULL << 32) | (1ULL << 37) | (1ULL << 42) | (1ULL << 48), 0};
constexpr auto image = decode_timg2col_params(imageParams);
static_assert(is_timg2col_params_base_legal(imageParams));
static_assert(image.input_h * image.input_w == 128 && image.cin == 3 &&
              image.kernel_h == 1 && image.kernel_w == 1 &&
              image.dilation_h == 1 && image.dilation_w == 1 &&
              image.conv_stride_h == 1 && image.conv_stride_w == 1);
using Image = global_tensor<float, RowMajor<128, 3>>;

template <int M, int ValidRows>
using LocalTile = std::conditional_t<M == 16,
    CubeTileM16<float, 16, 8, ValidRows, 8>,
    CubeTileM32<float, 32, 8, ValidRows, 8>>;

template <int M, bool UseParams>
__attribute__((always_inline)) inline
void basic_case(float *input, float *output) {
  static_assert(M == 16 || M == 32);
  Image src(input);
  global_tensor<float, RowMajor<M, 8>> out(output);
  LocalTile<M, M> tile;
  if constexpr (UseParams)
    TIMG2COL(tile, src, imageParams);
  else
    TIMG2COL(tile, src, imageParams.param0, imageParams.param1,
             imageParams.param2);
  if (get_thread_idx() == 0)
    TSTORE(out, tile);
}

extern "C" void m16_params_empty(float *input, float *output) {
  basic_case<16, true>(input, output);
}
extern "C" void m16_words_empty(float *input, float *output) {
  basic_case<16, false>(input, output);
}
extern "C" void m32_params_empty(float *input, float *output) {
  basic_case<32, true>(input, output);
}
extern "C" void m32_words_empty(float *input, float *output) {
  basic_case<32, false>(input, output);
}

template <int M>
__attribute__((always_inline)) inline
void group_case(float *input, float *output, size_t groupRows) {
  static_assert(M == 16 || M == 32);
  Image src(input);
  const size_t start = static_cast<size_t>(get_thread_idx()) * M;
  const size_t remaining = groupRows > start ? groupRows - start : 0;
  const size_t rows = remaining < M ? remaining : M;
  LocalTile<M, DYNAMIC> tile(rows);
  // Producer participation is unconditional, including on empty-shard PEs.
  TIMG2COL(tile, src, imageParams.param0, imageParams.param1,
           imageParams.param2, groupRows);
  if (rows != 0) {
    global_tensor<float, RowMajor<DYNAMIC, 8>> out(output + start * 8, rows);
    TSTORE(out, tile);
  }
}

template <int M, size_t GroupRows>
__attribute__((always_inline)) inline
void group_case(float *input, float *output) {
  static_assert(M == 16 || M == 32);
  static_assert(GroupRows >= 1 && GroupRows <= 4 * M);
  group_case<M>(input, output, GroupRows);
}

extern "C" void m16_group_empty(float *input, float *output) {
  group_case<16, 16>(input, output);
}
extern "C" void m16_group_full(float *input, float *output) {
  group_case<16, 64>(input, output);
}
extern "C" void m16_group_tail(float *input, float *output) {
  group_case<16, 17>(input, output);
}
extern "C" void m32_group_empty(float *input, float *output) {
  group_case<32, 32>(input, output);
}
extern "C" void m32_group_full(float *input, float *output) {
  group_case<32, 128>(input, output);
}
extern "C" void m32_group_tail(float *input, float *output) {
  group_case<32, 33>(input, output);
}
extern "C" void m32_group_runtime(float *input, float *output, size_t groupRows) {
  group_case<32>(input, output, groupRows);
}
