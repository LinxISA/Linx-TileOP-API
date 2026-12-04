#include <common/pto_tileop.hpp>

using namespace pto;

using M32Input = CubeTileM32<__bf16, 32, 32>;
using M32Wide = CubeTileM32<__bf16, 32, 128>;
using M32Fragment = CubeTileM32<__fp4_e2m1x2, 32, 32>;
using M32Parent = CubeTileM32<__fp4_e2m1x2, 32, 128>;
using Scale = Tile<Location::Scaling, __fp8_e8m0, 32, 4, BLayout::CubeM32>;
using Right = CubeTileN8<__bf16, 128, 8>;
using Result = CubeAccumulatorM32<float, 32, 8>;
using Output = global_tensor<float, RowMajor<32, 8>>;

__attribute__((always_inline)) inline void
consume_mx(M32Parent &parent, Scale &scale, Right &right, Output &out0,
           Output &out1) {
  Result first, second;
  TMATMUL_MX(first, parent, scale, right);
  TMATMUL_MX(second, parent, scale, right);
  TSTORE_CUBE(out0, first);
  TSTORE_CUBE(out1, second);
}

extern "C" void m32_direct(M32Input &src, Scale &scale, Right &right,
                           Output &out0, Output &out1) {
  TileArray<M32Fragment, 1, 4> parts;
  TCVT(parts[0][0], src);
  TCVT(parts[0][1], src);
  TCVT(parts[0][2], src);
  TCVT(parts[0][3], src);
  M32Parent parent = TASSEMBLY<M32Parent>(std::move(parts));
  consume_mx(parent, scale, right, out0, out1);
}

extern "C" void m32_subview(M32Wide &src, Scale &scale, Right &right,
                            Output &out0, Output &out1) {
  auto views = TPARTVIEW<M32Input, 1, 4>(src);
  TileArray<M32Fragment, 1, 4> parts;
  auto a = views[0][0];
  auto b = views[0][1];
  auto c = views[0][2];
  auto d = views[0][3];
  TCVT(parts[0][0], a);
  TCVT(parts[0][1], b);
  TCVT(parts[0][2], c);
  TCVT(parts[0][3], d);
  M32Parent parent = TASSEMBLY<M32Parent>(std::move(parts));
  consume_mx(parent, scale, right, out0, out1);
}

using M16Input = VecTileM16<__bf16, 16, 16>;
using M16Fragment = VecTileM16<float, 16, 16>;
using M16Parent = VecTileM16<float, 16, 64>;
using M16Output = global_tensor<float, RowMajor<16, 64>>;

extern "C" void m16_direct(M16Input &src, M16Output &out0, M16Output &out1) {
  TileArray<M16Fragment, 1, 4> parts;
  TCVT(parts[0][0], src);
  TCVT(parts[0][1], src);
  TCVT(parts[0][2], src);
  TCVT(parts[0][3], src);
  M16Parent parent = TASSEMBLY<M16Parent>(std::move(parts));
  TSTORE(out0, parent);
  TSTORE(out1, parent);
}

using RowInput = Tile<Location::Vec, int32_t, 1, 32, BLayout::RowMajor>;
using RowFragment = Tile<Location::Vec, float, 1, 32, BLayout::RowMajor>;
using RowParent = Tile<Location::Vec, float, 4, 32, BLayout::RowMajor>;
using RowOutput = global_tensor<float, RowMajor<4, 32>>;

extern "C" void row_direct(RowInput &src, RowOutput &out0, RowOutput &out1) {
  TileArray<RowFragment, 4, 1> parts;
  TCVT(parts[0][0], src);
  TCVT(parts[1][0], src);
  TCVT(parts[2][0], src);
  TCVT(parts[3][0], src);
  RowParent parent = TASSEMBLY<RowParent>(std::move(parts));
  TSTORE(out0, parent);
  TSTORE(out1, parent);
}

// The opaque call makes the compiler save and reload the finished packed
// parent. The TSTORE after the call must read the reloaded CUBE carrier.
extern "C" __attribute__((linx_scalar_shareability("intra")))
void opaque_call();
using PackedOutput = global_tensor<__fp4_e2m1x2, RowMajor<32, 128>>;

extern "C" void m32_cross_call(M32Input &src, PackedOutput &out0,
                               PackedOutput &out1) {
  TileArray<M32Fragment, 1, 4> parts;
  TCVT(parts[0][0], src);
  TCVT(parts[0][1], src);
  TCVT(parts[0][2], src);
  TCVT(parts[0][3], src);
  M32Parent parent = TASSEMBLY<M32Parent>(std::move(parts));
  TSTORE_CUBE(out0, parent);
  opaque_call();
  TSTORE_CUBE(out1, parent);
}
