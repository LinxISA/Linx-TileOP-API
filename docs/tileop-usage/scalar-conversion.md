# Janus scalar conversion

`#include <common/pto_tileop.hpp>` exposes these scalar conversion calls:

| Call | Template argument order and defaults |
| --- | --- |
| `linx_cvt(dst, src)` | `linx_cvt<RMode=pto::LINX_RNONE, Sat=pto::LINX_NOSAT>(dst, src)` |
| `linx_cvt_as<Dst>(src)` | Destination type first; RNONE and NOSAT. |
| `linx_cvt_as<RMode, Sat, Dst>(src)` | Both selectors and destination type are explicit. |

On non-SIMT Janus the supported type pair is FP32 (`float`) to S32
(`int32_t`). Both `pto::LINX_NOSAT` and `pto::LINX_SAT` are supported.
The source may be const or volatile; the destination may be volatile but
must be writable. Volatile references perform one source load and one
destination store. This is a C++ access guarantee; device-specific MMIO
ordering remains the caller's responsibility. Both objects must exist with
their declared types in the default address space. Reinterpreting a live
float as an int32 destination violates the C++ object access rules.

```cpp
#include <common/pto_tileop.hpp>

int32_t round_input(const float &input) {
  int32_t result;
  linx_cvt<pto::LINX_RNE, pto::LINX_SAT>(result, input);
  return result;
}

void round_volatile(volatile int32_t &dst, const volatile float &src) {
  linx_cvt<pto::LINX_RHB>(dst, src); // One read, then one write.
}

int32_t examples() {
  const float input = -2.5f;
  int32_t result;
  linx_cvt<pto::LINX_RNE>(result, input); // -2
  linx_cvt<pto::LINX_RNA>(result, input); // -3
  linx_cvt<pto::LINX_RHB>(result, input); // -2
  auto rounded = linx_cvt_as<pto::LINX_RNE, pto::LINX_NOSAT, int32_t>(input);
  auto default_rounded = linx_cvt_as<int32_t>(input);
  return result + rounded + default_rounded;
}
```

The selectors live in `pto`. Including the public API also preserves the
historical unqualified names, including `LinxSat`, `LINX_SAT`, and
`LINX_NOSAT`. Internal validation traits live in `pto::detail`; the
global trait names remain compatibility aliases in the public API header.

| Mode | FP32 to S32 behavior |
| --- | --- |
| `LINX_RNONE`, `LINX_RNE` | Nearest, ties to even. The API default is fixed RNE, independent of scalar FRM. |
| `LINX_RTZ` | Towards zero. |
| `LINX_RDN` | Towards negative infinity. |
| `LINX_RUP` | Towards positive infinity. |
| `LINX_RNA` | Nearest, ties away from zero. |
| `LINX_RTO` | Exact integers unchanged; truncate inexact inputs, then adjust an even result one unit away from zero to make it odd. |
| `LINX_RHB` | Nearest, ties towards positive infinity. |

The five directly encoded modes use scalar `FCVTN/Z/M/P/A.fs2sw` with
64-bit GPR carriers. RTO and RHB use FCVTZ followed by exact integer
correction of fractional FP32 inputs. No SIMT register or floating cast is
used to approximate these modes.

Finite overflow wraps modulo 2^32 with `LINX_NOSAT`, and clamps to the signed
32-bit endpoints with `LINX_SAT`. NaNs return zero; positive and negative
infinity return `INT32_MAX` and `INT32_MIN` respectively. Both zero encodings
return integer zero. The native scalar conversion supplies sticky numeric
status; integer correction does not clear or otherwise modify that status.
RTO/RHB corrections apply only to fractional values with magnitude below
2^23, which cannot overflow S32.

These result rules follow the common conversion domain at PTO ASL commit
`0179a7d36bcc9f3a96ebdb34663dd481072e983f`, particularly
`asl/scalar/model/fsu/arithmetic.asl`,
`asl/tile/model/numeric/reference-conversion.asl`, and
`asl/tile/model/execution/matrix-quantization.asl`. Native status behavior
depends on the target implementing that scalar conversion contract.

Other normal type pairs and non-default address spaces produce an API
diagnostic on Janus, including through both `linx_cvt_as` signatures.
All packed/package and P2P conversions are unsupported, including
`linx_cvt_packed`, `linx_cvt_package`, and `linx_cvt_package_as`.
Use the separately documented `TCVT` API for supported Local Tile conversions;
its shape, capacity and type rules still apply.

## Selector spaces and compiler compatibility

`LinxRMode` preserves this C++ API's historical B.DATR selector values.
It is distinct from the ASL public conversion ordinal and scalar
`CORE_STATE.FRM`. This table follows
`DecodeBundleRoundingSelection`, `DecodePublicConversionRoundingSelection`,
and `ResolveScalarFPActiveRoundingMode` in the pinned ASL:

| Behavior | C++ / B.DATR selector | ASL public conversion ordinal | Scalar FRM |
| --- | --- | --- | --- |
| Operation default (scalar API fixes RNE) | RNONE=0 | 0 | 0 selects RNE |
| RNE | 1 | 1 | 0 |
| RNA | 5 | 2 | No distinct RNA value |
| RDN / RTM | 3 | 3 | 1 |
| RUP / RTP | 4 | 4 | 2 |
| RTZ | 2 | 5 | 3 |
| RTO | 6 | 6 | No distinct RTO value |
| RHB | 7 | Unassigned | No distinct RHB value |

FRM values 4..7 resolve to RNE in that ASL; they do not extend the C++
selector space. Do not write `LINX_*` values directly into FRM or feed
them to the ASL public conversion decoder. Translate by the intended
behavior and reject modes absent from the destination space. Header
static assertions preserve the historical selector values.

Legacy `v.cvt` overloads require a compiler that defines `__linx_simt=1`
for an explicitly selected SIMT target. The minimum capability implementation
is companion [LLVM #167](https://github.com/LinxISA/llvm-project/pull/167)
at `9079465fafb4ec6bcd6d26a29dae41c08021365c` (or a compiler containing
equivalent changes). Janus remains scalar; target feature overrides must
make the compiler macro agree with its selected features.

Compilers without this capability macro, including the existing required
CI pin `b19e8c0e184cd7e3a1fa5ab57b368cbf978c3aa8`, select the restricted
Janus implementation. This also applies to older SIMT compilers: upgrade
to the capability implementation before using legacy SIMT conversions.
Do not define the macro manually. A separate CI job tests the companion
compiler's macro and IR matrix; the original pin still tests fallback.

## Verification

```bash
LINX_CXX=/path/to/clang++ LINX_SYSROOT=/path/to/sysroot \
LINX_MODEL_ROOT=/path/to/SuperScalarModel \
PTO_CVT_OUTPUT_DIR=/tmp/scalar-cvt-results \
python3 test/test_scalar_cvt.py -v
```

The test compiles candidate headers at O0/O2/O3 and checks the exact
primitive independently for each of the 16 Mode/Sat functions, including
RNONE=RNE and RTO/RHB=FCVTZ. A negative control swaps FCVTN/FCVTZ in an
isolated header and must fail that same assertion. Other checks cover
qualified selectors, include order, cv/address-space diagnostics, volatile
loads/stores and retaining FCVT when the C++ result is discarded.

Host correction runs 165,920 comparisons in a child process with fatal
UBSan; a known invalid shift must terminate that child unsuccessfully.
This checks integer correction independently of native primitive selection.

Two separate ELF fixtures export numerical results and sticky numeric
status. The status fixture clears only CORE_STATE[36:32], then checks
exact/±zero (0), fractional (NX), finite ±overflow (OF|NX), ±infinity and
qNaN/sNaN (NV), all modes and saturation settings, with and without an
existing DZ flag, and with the C++ result used or discarded. It restores
the saved control state. Status acceptance is independent of value
acceptance.

ELFs build even without a model; execution is explicitly skipped without
`LINX_MODEL_ROOT`. When supplied, an incompatible/failing model fails the
test and retains its logs; it is never counted as a numerical or status
pass. The single-PE debug launcher stops after `main`; it does not validate
the hosted kernel completion protocol.

Each `PTO_CVT_OUTPUT_DIR` root receives a unique run subdirectory. Existing
runs are preserved. Its manifest records compiler version, candidate SHA
and dirty state, candidate header hash, mode/primitive table, input hash,
and separate numerical/status outcomes. Commands, exit statuses, timeout
output, objects, ELF and expected/observed bytes are retained. Without an
explicit output root the test owns and cleans its temporary directory.

At SSM commit `911702dbcf29561cedb4781c4cbab091dabb8a7e`, the scalar conversion
dispatcher passes `FRMMode` (RNE=1 through RNA=5) directly to a converter that
expects RNE=0 through RNA=4. This makes RNE behave as RTZ and RNA assert.
The native numerical test fails on that model. The full ELF built with the
local LLVM 0.59 compiler also encounters an earlier `swi.intra` decoding
fault (`encoded carrier has no assigned operation`) before numerical
comparison. Neither the golden values nor model legality are adjusted to
accommodate these failures. Numeric status also needs independent target
verification. Object generation and host correction checks alone do not
establish full functional acceptance.
