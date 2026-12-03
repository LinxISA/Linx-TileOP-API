#ifndef PTO_ROUNDING_HPP
#define PTO_ROUNDING_HPP

namespace pto {
// Historical C++ selectors match B.DATR RMode encodings. Do not pass these
// values directly to CORE_STATE.FRM or ASL's public conversion decoder.
enum LinxRMode {
  LINX_RNONE = 0,
  LINX_RNE = 1,
  LINX_RTZ = 2,
  LINX_RDN = 3,
  LINX_RUP = 4,
  LINX_RNA = 5,
  LINX_RTO = 6,
  LINX_RHB = 7,
};
// Keep these values stable for existing Tile and scalar callers.
static_assert(LINX_RNONE == 0 && LINX_RNE == 1 && LINX_RTZ == 2 &&
              LINX_RDN == 3 && LINX_RUP == 4 && LINX_RNA == 5 &&
              LINX_RTO == 6 && LINX_RHB == 7);

enum LinxSat { LINX_NOSAT = 0, LINX_SAT = 1 };
static_assert(LINX_NOSAT == 0 && LINX_SAT == 1);
} // namespace pto
#endif
