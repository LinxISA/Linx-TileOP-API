#ifndef PTO_GQM_HPP
#define PTO_GQM_HPP

#if !defined(__linx_v5) || __linx_xlen != 64
#error "The native GQM API requires a 64-bit LinxV5 target"
#endif

#if !defined(__linx_gqm_pair)
#error "This TileOP revision requires the paired HL.Q ABI"
#endif

#include "common/pto_gqm_pair.hpp"

#endif
