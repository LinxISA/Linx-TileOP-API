#include <common/pto_tileop.hpp>

using namespace pto;
using PackedParent = CubeTileM32<__fp4_e2m1x2, 32, 128>;

// Call assignData directly: native TASSEMBLY forwards its register without it.
extern "C" void assign_packed(PackedParent &out,
                              const PackedParent::TileDType &carrier) {
  out.assignData(carrier);
}
