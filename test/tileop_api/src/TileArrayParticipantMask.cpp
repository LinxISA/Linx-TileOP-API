#include <common/pto_tileop.hpp>

using namespace pto;

using Leaf = ElementTile<uint32_t, 32>;
using Parent = ElementTile<uint32_t, 128>;

#ifndef PTO_TILEOP_API_HAS_TILE_ARRAY_PARTICIPANT_MASK
#error "TileArray participant-mask capability gate is required"
#endif

static_assert(TileArray<Leaf, 1, 4>::participant_mask == 15);
static_assert(TileArray<Leaf, 1, 4, 8>::participant_mask == 8);

// These helpers intentionally spell each mask on the final ISA operation.
// TileArray's participant mask governs its writers, not adjacent transports.
template <unsigned PEMask>
__attribute__((always_inline)) void
load_part(Leaf &dst, const global_tensor<uint32_t, RowMajor<32, 4>> &src) {
  static_assert(is_valid_pe_mask(PEMask) && PEMask != 0);
  asm volatile(
      "BSTART.TLSU TLOAD, U32\n"
      "B.DATR ND2M32.normal, Zero\n"
      "B.DIM zero, 1, ->lb0\n"
      "B.DIM zero, 32, ->lb1\n"
      PTO_PE_MASK_ASM("B.IOT mask=", ", last, ->%[Dst]<%Z[Size]>\n")
      "B.IOR [%[Base],%[Stride]], []\n"
      : [Dst] "=Tr"(dst.data())
      : [Base] "r"(src.data()), [Stride] "r"(src.GetStrideBytes(3)),
        [PEMask] "i"(PEMask), [Size] "i"(Leaf::TilesizeCode)
      : "memory");
}

template <unsigned PEMask>
__attribute__((always_inline)) void store_parent(uint32_t *output,
                                                const Parent &src) {
  static_assert(is_valid_pe_mask(PEMask) && PEMask != 0);
  asm volatile(
      "BSTART.TLSU TSTORE, U32\n"
      "B.DATR M322ND.normal, Null\n"
      "B.DIM zero, 4, ->lb0\n"
      "B.DIM zero, 32, ->lb1\n"
      PTO_PE_MASK_ASM("B.IOT %[Src].reuse, mask=", ", last\n")
      "B.IOR [%[Base],%[Stride]], []\n"
      :
      : [Src] "Tr"(src.data()), [Base] "r"(output), [Stride] "r"(16ul),
        [PEMask] "i"(PEMask)
      : "memory");
}

template <unsigned PEMask>
__attribute__((always_inline)) Parent assemble_parts(const uint32_t *input,
                                                    uint32_t *output) {
  TileArray<Leaf, 1, 4, PEMask> leaves;
  for (unsigned part = 0; part < 4; ++part) {
    Leaf leaf;
    global_tensor<uint32_t, RowMajor<32, 4>> source(input + part);
    load_part<PEMask>(leaf, source);
    TMOV(leaves[0][part], leaf);
  }
  Parent assembled = TASSEMBLY<Parent>(std::move(leaves));
  store_parent<PEMask>(output, assembled);
  return assembled;
}

extern "C" void assemble_pe0(const uint32_t *input, uint32_t *output) {
  assemble_parts<8>(input, output);
}

extern "C" void assemble_default(const uint32_t *input, uint32_t *output) {
  Parent assembled = assemble_parts<15>(input, output);
#ifndef PTO_TEST_MASK_TRANSPORT_ONLY
  auto parts = TPARTVIEW<32>(assembled, 128);
  Leaf selected;
  auto first = parts.part(0);
  TMOV(selected, first);
  auto &elements = TPARTELEMENT(selected);
#pragma pto element for
  for (unsigned element = 0; element < 32; ++element)
    elements[element] ^= 1u;
  global_tensor<uint32_t, RowMajor<32, 1>> selected_output(output + 128);
  TSTORE(selected_output, selected);
#endif
}
