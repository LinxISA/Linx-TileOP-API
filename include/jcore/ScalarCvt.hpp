#ifndef PTO_JCORE_SCALAR_CVT_HPP
#define PTO_JCORE_SCALAR_CVT_HPP

#include <cstdint>
#include "common/pto_rounding.hpp"

namespace pto::detail {

template <class...> struct linx_cvt_false { enum { value = 0 }; };
template <int RMode> struct linx_valid_rmode {
  enum { value = RMode >= pto::LINX_RNONE && RMode <= pto::LINX_RHB };
};
template <int Sat> struct linx_valid_sat {
  enum { value = Sat == LINX_NOSAT || Sat == LINX_SAT };
};

// FCVTZ supplies the result and numeric flags. Only fractional FP32 values
// need correction for RTO/RHB; every FP32 with |x| >= 2^23 is integral.
// All arithmetic on the integer encoding is unsigned (including wrap).
template <int RMode, int Sat>
constexpr uint32_t scalar_cvt_f32_s32_finish(uint32_t bits, uint32_t result) {
  constexpr unsigned FractionBits = 23;
  constexpr unsigned ExponentBias = 127;
  // Encoded exponent of 2^23, beyond which binary32 has no fractional bits.
  constexpr unsigned IntegralExponent = ExponentBias + FractionBits;
  constexpr uint32_t FractionMask = (uint32_t(1) << FractionBits) - 1;
  constexpr uint32_t ImplicitBit = uint32_t(1) << FractionBits;
  // Binary32 encoding of 2^31, the positive signed-word overflow threshold.
  constexpr uint32_t S32LimitMagnitude = (ExponentBias + 31u) << FractionBits;
  const uint32_t magnitude = bits & 0x7fffffffu;
  const bool negative = (bits >> 31) != 0;
  if (magnitude > 0x7f800000u) return 0; // NaN: zero, NV from FCVT.
  if (magnitude == 0x7f800000u)
    return negative ? 0x80000000u : 0x7fffffffu;
  if (magnitude >= S32LimitMagnitude) {
    if constexpr (Sat == LINX_SAT)
      return negative ? 0x80000000u : 0x7fffffffu;
    // Common-conversion finite overflow wraps to the destination width.
    // FP32 values this large have no fractional bits. Do not rely on a
    // host float-to-int cast or an implementation's overflow sentinel.
    const unsigned shift = (magnitude >> FractionBits) - IntegralExponent;
    const uint32_t significand = (magnitude & FractionMask) | ImplicitBit;
    const uint32_t wrapped = shift < 32 ? significand << shift : 0;
    return negative ? uint32_t(0) - wrapped : wrapped;
  }
  if constexpr (RMode == LINX_RTO || RMode == LINX_RHB) {
    const unsigned exponent = magnitude >> FractionBits;
    if (exponent < IntegralExponent && magnitude != 0) {
      const uint32_t significand = (magnitude & FractionMask) | ImplicitBit;
      const unsigned shift = exponent < ExponentBias ? FractionBits + 1
                                                     : IntegralExponent - exponent;
      const uint32_t remainder = significand & ((uint32_t(1) << shift) - 1);
      bool increment;
      if constexpr (RMode == LINX_RTO) {
        increment = remainder != 0 && (result & 1) == 0;
      } else {
        // RHB ties go towards +infinity, including negative inputs. Below
        // 0.5 even a maximal significand cannot round away from zero.
        const uint32_t half = uint32_t(1) << (shift - 1);
        increment = exponent >= ExponentBias - 1 &&
                    (negative ? remainder > half : remainder >= half);
      }
      if (increment) result += negative ? uint32_t(-1) : uint32_t(1);
    }
  }
  return result;
}

template <int RMode, int Sat>
__attribute__((always_inline)) inline int32_t scalar_cvt_f32_s32(float src) {
  static_assert(linx_valid_rmode<RMode>::value, "invalid cvt RMode");
  static_assert(linx_valid_sat<Sat>::value, "invalid cvt Sat");
  uint32_t bits;
  __builtin_memcpy(&bits, &src, sizeof(bits));
  const uint64_t input = bits;
  uint64_t output;
  // Use XLEN carriers, not i32 CopyFromReg or SIMT vr constraints. Volatile
  // preserves the conversion's sticky numeric-status effects even if the
  // C++ caller discards the result.
#define PTO_SCALAR_FCVT(MNEMONIC)                                              \
  asm volatile("BSTART.STD FALL\n" MNEMONIC ".fs2sw %1, ->%0\nBSTOP\n"        \
               : "=r"(output) : "r"(input))
  if constexpr (RMode == LINX_RNONE || RMode == LINX_RNE)
    PTO_SCALAR_FCVT("fcvtn");
  else if constexpr (RMode == LINX_RDN)
    PTO_SCALAR_FCVT("fcvtm");
  else if constexpr (RMode == LINX_RUP)
    PTO_SCALAR_FCVT("fcvtp");
  else if constexpr (RMode == LINX_RNA)
    PTO_SCALAR_FCVT("fcvta");
  else // RTZ, and the truncating primitive used by RTO and RHB.
    PTO_SCALAR_FCVT("fcvtz");
#undef PTO_SCALAR_FCVT
  const uint32_t encoded = scalar_cvt_f32_s32_finish<RMode, Sat>(bits, output);
  int32_t result;
  __builtin_memcpy(&result, &encoded, sizeof(result));
  return result;
}

} // namespace pto::detail
#endif
