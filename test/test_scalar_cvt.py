#!/usr/bin/env python3
"""Issue 324: independent rational oracle, native objects and optional ELF run.

LINX_CXX/LINX_SYSROOT enable native checks. LINX_MODEL_ROOT additionally runs
the generated ELF with gfrun and compares the exported bytes to the oracle.
PTO_CVT_OUTPUT_DIR retains commands, ELF, disassembly, goldens and model logs.
"""
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import struct
import sys
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODES = ('RNONE', 'RNE', 'RTZ', 'RDN', 'RUP', 'RNA', 'RTO', 'RHB')
# Expectations are independent of the production emitter.
PRIMITIVES = ('fcvtn', 'fcvtn', 'fcvtz', 'fcvtm', 'fcvtp', 'fcvta', 'fcvtz', 'fcvtz')
UBSAN_FLAGS = ['-fsanitize=undefined', '-fno-sanitize-recover=undefined']
# Expected bits in CORE_STATE[36:32], from the common conversion contract.
NV, DZ, OF, NX = 0x01, 0x02, 0x04, 0x10
STATUS_CASES = (
    ('exact', 0x3f800000, 0),
    ('positive_zero', 0x00000000, 0),
    ('negative_zero', 0x80000000, 0),
    ('fractional', 0x40600000, NX),
    ('negative_fractional', 0xc0600000, NX),
    ('positive_overflow', 0x4f000000, OF | NX),
    ('negative_overflow', 0xcf000001, OF | NX),
    ('negative_limit', 0xcf000000, 0),
    ('positive_inf', 0x7f800000, NV),
    ('negative_inf', 0xff800000, NV),
    ('qnan', 0x7fc00000, NV),
    ('snan', 0x7f800001, NV),
)



def function_bodies(disassembly):
    matches = list(re.finditer(r'^\s*[0-9a-f]+ <([^>]+)>:\s*$', disassembly, re.M))
    return {match[1]: disassembly[match.end():matches[i+1].start()
                                if i+1 < len(matches) else len(disassembly)]
            for i, match in enumerate(matches)}


def assert_primitives(test, disassembly):
    bodies = function_bodies(disassembly)
    for sat in range(2):
        for mode, primitive in enumerate(PRIMITIVES):
            name = f'mode_{mode}_{sat}'
            test.assertIn(name, bodies)
            got = re.findall(r'\b(fcvt[a-z]+)\.fs2sw\b', bodies[name])
            test.assertEqual(got, [primitive], f'{name}: expected {primitive}, got {got}')


def primitive_source():
    return '#include <common/pto_tileop.hpp>\n' + '\n'.join(
        f'extern "C" __attribute__((noinline)) int32_t mode_{m}_{sat}(float x) {{'
        f'int32_t d; linx_cvt<pto::LINX_{mode},pto::LINX_{"SAT" if sat else "NOSAT"}>(d,x);'
        'return d;}'
        for sat in range(2) for m, mode in enumerate(MODES))


def host_check(library):
    # A child process isolates fatal UBSan from the unittest runner.
    import ctypes
    lib = ctypes.CDLL(library)
    rng = random.Random(165)
    values = inputs() + [rng.getrandbits(32) for _ in range(10000)]
    for m in range(8):
        for sat in range(2):
            fn = getattr(lib, f'f{m}{sat}')
            fn.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
            fn.restype = ctypes.c_uint32
            for b in values:
                base = oracle(b, 2 if m in (6, 7) else m, 0)
                got, want = fn(b, base), oracle(b, m, sat)
                if got != want:
                    raise AssertionError(f'mode={m} sat={sat} bits={b:#010x}: {got:#x} != {want:#x}')
    print(f'{len(values)*16} comparisons passed')



def oracle(bits, mode, sat):
    """PTO common conversion on exact IEEE binary32 values, returning bits."""
    exponent, fraction = (bits >> 23) & 255, bits & 0x7fffff
    negative = bool(bits >> 31)
    if exponent == 255:
        if fraction:
            return 0
        return 0x80000000 if negative else 0x7fffffff
    value = Fraction(fraction if exponent == 0 else fraction + (1 << 23))
    power = -149 if exponent == 0 else exponent - 150
    value *= Fraction(2) ** power
    if negative:
        value = -value
    lower = value.numerator // value.denominator
    remainder = value - lower
    if mode in (0, 1):
        rounded = lower + (remainder > Fraction(1, 2) or
                           (remainder == Fraction(1, 2) and lower % 2 != 0))
    elif mode == 2:
        rounded = int(value)
    elif mode == 3:
        rounded = lower
    elif mode == 4:
        rounded = lower + (remainder != 0)
    elif mode == 5:
        rounded = lower + (remainder > Fraction(1, 2) or
                           (remainder == Fraction(1, 2) and not negative))
    elif mode == 6:
        rounded = lower if remainder == 0 or lower % 2 else lower + 1
    elif mode == 7:
        rounded = lower + (remainder >= Fraction(1, 2))
    if sat:
        rounded = max(-(1 << 31), min((1 << 31) - 1, rounded))
    return rounded & 0xffffffff


def inputs():
    result = [struct.unpack('<I', struct.pack('<f', v))[0]
              for v in (2.5, 3.5, -2.5, -3.5, 2.2, -2.2,
                        0, -0.0, 1, -1, 0.5, -0.5, 1.5, -1.5)]
    # Adjacent values at rounding, exponent, overflow and special boundaries.
    for center in (0, 1, 0x007fffff, 0x00800000, 0x3effffff, 0x3f000000,
                   0x3f800000, 0x4affffff, 0x4b000000, 0x4effffff,
                   0x4f000000, 0x4f800000, 0x5f000000, 0x7f7fffff,
                   0x7f800000, 0x7fc00000, 0x7f800001):
        for delta in (-1, 0, 1):
            bits = center + delta
            if 0 <= bits <= 0x7fffffff:
                result += [bits, bits | 0x80000000]
    rng = random.Random(324)
    result += [rng.getrandbits(32) for _ in range(256)]
    return result


def source(bits):
    cases = ','.join(hex(b) + 'u' for b in bits)
    return '''#include <common/pto_tileop.hpp>
extern "C" {
volatile uint32_t scalar_cvt_input[] = {''' + cases + '''};
// Guards catch over/under-writes; all result accesses are volatile.
volatile uint32_t scalar_cvt_result[16 * ''' + str(len(bits)) + ''' + 2] = {0x12345678};
}
template<int Mode, int Sat> __attribute__((noinline))
void convert(unsigned offset) {
  for (unsigned i = 0; i < sizeof(scalar_cvt_input)/4; ++i) {
    uint32_t raw = scalar_cvt_input[i];
    float value; __builtin_memcpy(&value, &raw, 4);
    int32_t result;
    linx_cvt<Mode, Sat>(result, value);
    scalar_cvt_result[offset + i] = static_cast<uint32_t>(result);
  }
}
int main() {
  constexpr unsigned N = sizeof(scalar_cvt_input)/4;
  scalar_cvt_result[16*N+1] = 0xabcdef01;
''' + '\n'.join(f'  convert<{m},{sat}>(1 + {sat * 8 + m} * N);'
                 for sat in range(2) for m in range(8)) + '''
  return 0;
}
'''


def status_source():
    bits = ','.join(f'{bits:#x}u' for _, bits, _ in STATUS_CASES)
    calls = '\n'.join(
        f'  status_case<{m}, {sat}, {str(discard).lower()}>();'
        for m in range(8) for sat in range(2) for discard in (False, True))
    return '''#include <common/pto_tileop.hpp>
constexpr unsigned N = ''' + str(len(STATUS_CASES)) + ''';
constexpr unsigned Shift = 32;
constexpr uint64_t Mask = 0x1full << Shift;
constexpr uint64_t Seed = 0x2ull << Shift; // DZ is independent of conversion flags.
extern "C" {
volatile uint32_t status_input[N] = {''' + bits + '''};
volatile uint32_t status_result[8 * 2 * 2 * 2 * N + 2] = {0x12345678};
}
static inline __attribute__((always_inline)) uint64_t read_state() {
  uint64_t state;
  asm volatile("BSTART.SYS FALL\\nssrget 0x20, ->%0\\nBSTOP\\n"
               : "=r"(state) :: "memory");
  return state;
}
static inline __attribute__((always_inline)) void write_state(uint64_t state) {
  asm volatile("BSTART.SYS FALL\\nssrset %0, 0x20\\nBSTOP\\n"
               :: "r"(state) : "memory");
}
template<int Mode, int Sat, bool Discard> __attribute__((noinline))
void status_case() {
  const uint64_t saved = read_state();
  for (unsigned seeded = 0; seeded < 2; ++seeded) {
    for (unsigned i = 0; i < N; ++i) {
      uint32_t raw = status_input[i];
      float value;
      __builtin_memcpy(&value, &raw, sizeof(value));
      write_state((saved & ~Mask) | (seeded ? Seed : 0));
      if constexpr (Discard) {
        (void)linx_cvt_as<Mode, Sat, int32_t>(value);
      } else {
        int32_t result;
        linx_cvt<Mode, Sat>(result, value);
        // Force the C++ result live without modifying architectural status.
        asm volatile("" :: "r"(static_cast<uint64_t>(static_cast<uint32_t>(result))));
      }
      const uint64_t flags = (read_state() & Mask) >> Shift;
      status_result[1 + ((((Mode * 2 + Sat) * 2 + Discard) * 2 + seeded) * N) + i] = flags;
    }
  }
  write_state(saved);
}
int main() {
''' + calls + '''
  status_result[8 * 2 * 2 * 2 * N + 1] = 0xabcdef01;
  return 0;
}
'''


class ScalarConversion(unittest.TestCase):
    def test_required_halfway_results(self):
        expected = (
            [2, 4, -2, -4, 2, -2], [2, 4, -2, -4, 2, -2],
            [2, 3, -2, -3, 2, -2], [2, 3, -3, -4, 2, -3],
            [3, 4, -2, -3, 3, -2], [3, 4, -3, -4, 2, -2],
            [3, 3, -3, -3, 3, -3], [3, 4, -2, -3, 2, -2])
        for mode in range(8):
            self.assertEqual([oracle(b, mode, 0) for b in inputs()[:6]],
                             [x & 0xffffffff for x in expected[mode]])

    def test_integer_correction_against_rational_oracle(self):
        # Exercise production correction on the host; the primitive FCVT
        # result is independently supplied. Native execution below exercises
        # the actual primitive as well as the complete public entry point.
        with tempfile.TemporaryDirectory(prefix='scalar-cvt-host-') as tmp:
            d = Path(tmp)
            wrappers = '\n'.join(
                f'extern "C" uint32_t f{m}{sat}(uint32_t b, uint32_t r) {{'
                f'return pto::detail::scalar_cvt_f32_s32_finish<{m},{sat}>(b,r);}}'
                for m in range(8) for sat in range(2))
            (d/'host.cpp').write_text('#include <jcore/ScalarCvt.hpp>\n' + wrappers)
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++20', '-O2',
                            *UBSAN_FLAGS, '-fPIC', '-shared',
                            '-I'+str(ROOT/'include'), str(d/'host.cpp'),
                            '-o', str(d/'host.so')], check=True)
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()),
                                     '--host-check', str(d/'host.so')],
                                    capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('165920 comparisons passed', result.stdout)

    def test_ubsan_harness_rejects_known_ub(self):
        with tempfile.TemporaryDirectory(prefix='scalar-cvt-ubsan-') as tmp:
            d = Path(tmp)
            # Volatile prevents constant folding from hiding the invalid shift.
            (d/'ub.cpp').write_text(
                '#include <cstdint>\nextern "C" uint32_t f00(uint32_t, uint32_t) {'
                'volatile unsigned shift=32; return uint32_t(1) << shift;}')
            subprocess.run([os.environ.get('CXX', 'c++'), '-O2', *UBSAN_FLAGS,
                            '-fPIC', '-shared', str(d/'ub.cpp'), '-o', str(d/'ub.so')],
                           check=True)
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()),
                                     '--host-check', str(d/'ub.so')],
                                    capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0, 'UBSan must fail the child')
            self.assertIn('runtime error', result.stderr)
            self.assertIn('shift exponent 32', result.stderr)


@unittest.skipUnless(os.environ.get('LINX_CXX'), 'set LINX_CXX for native checks')
class NativeConversion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cxx = os.environ['LINX_CXX']
        # Record the checkout before creating any run files under the user's root.
        revision = cls.git_metadata('rev-parse', 'HEAD')
        dirty = cls.git_metadata('status', '--porcelain', '--untracked-files=all')
        if os.environ.get('PTO_CVT_OUTPUT_DIR'):
            output_root = Path(os.environ['PTO_CVT_OUTPUT_DIR']).resolve()
            output_root.mkdir(parents=True, exist_ok=True)
            prefix = datetime.now(timezone.utc).strftime('run-%Y%m%dT%H%M%SZ-')
            cls.d = Path(tempfile.mkdtemp(prefix=prefix, dir=output_root))
            print(f'Artifacts: {cls.d}', flush=True)
        else:
            cls.tmp = tempfile.TemporaryDirectory(prefix='scalar-cvt-native-')
            cls.addClassCleanup(cls.tmp.cleanup)
            cls.d = Path(cls.tmp.name)
        resource = Path(subprocess.check_output(
            [cls.cxx, '-print-resource-dir'], text=True).strip())
        overlay = cls.d/'resource'
        shutil.copytree(resource, overlay, ignore=lambda d, names:
                        ['tileop-api'] if Path(d) == resource/'include' else [])
        shutil.copytree(ROOT/'include', overlay/'include/tileop-api')
        cls.flags = [cls.cxx, '--target=linx64v5-unknown-linux-musl', '-mcpu=janus',
                     '-std=c++20', '-mlxbc', '-fenable-matrix',
                     '-mllvm', '-enable-all-vector-as-tilereg=true',
                     '-resource-dir', str(overlay)]
        if os.environ.get('LINX_SYSROOT'):
            s = Path(os.environ['LINX_SYSROOT'])
            cls.flags += ['--sysroot='+str(s), '-nostdinc++',
                          '-isystem', str(s/'usr/include/c++/v1')]
        cls.objdump = str(Path(cls.cxx).parent/'llvm-objdump')
        cls.bits = inputs()
        (cls.d/'scalar.cpp').write_text(source(cls.bits))
        (cls.d/'primitives.cpp').write_text(primitive_source())
        cls.commands = []
        header_hash = hashlib.sha256()
        for header in sorted((ROOT/'include').rglob('*')):
            if header.is_file():
                header_hash.update(str(header.relative_to(ROOT)).encode())
                header_hash.update(header.read_bytes())
        cls.manifest = {
            'compiler': str(Path(cls.cxx).resolve()),
            'compiler_version': subprocess.check_output([cls.cxx, '--version'], text=True),
            'candidate_revision': revision.strip() if revision else None,
            'candidate_dirty': bool(dirty) if dirty is not None else None,
            'candidate_status': dirty.splitlines() if dirty is not None else None,
            'headers_sha256': header_hash.hexdigest(),
            'modes': dict(zip(MODES, PRIMITIVES)), 'saturation': [0, 1],
            'inputs_count': len(cls.bits),
            'inputs_sha256': hashlib.sha256(struct.pack('<'+'I'*len(cls.bits), *cls.bits)).hexdigest(),
            'status_cases': STATUS_CASES, 'status_seed': DZ,
            'flags': cls.flags, 'model': os.environ.get('LINX_MODEL_ROOT'),
            'numerical_acceptance': 'pending', 'status_acceptance': 'pending',
        }
        cls.write_manifest()

    @staticmethod
    def git_metadata(*args):
        try:
            result = subprocess.run(['git', *args], cwd=ROOT, text=True, capture_output=True)
        except FileNotFoundError:
            return None
        return result.stdout if result.returncode == 0 else None

    @classmethod
    def write_manifest(cls):
        (cls.d/'manifest.json').write_text(json.dumps(cls.manifest, indent=2)+'\n')

    def run_command(self, cmd, log):
        self.commands.append([str(s) for s in cmd])
        (self.d/'commands.json').write_text(json.dumps(self.commands, indent=2)+'\n')
        try:
            result = subprocess.run(cmd, text=True, capture_output=True, timeout=180)
        except subprocess.TimeoutExpired as error:
            def decode(value):
                return value.decode(errors='replace') if isinstance(value, bytes) else value or ''
            (self.d/log).write_text('TIMEOUT after 180s\n' +
                                    decode(error.stdout) + decode(error.stderr))
            raise
        (self.d/log).write_text(f'exit_status={result.returncode}\n' + result.stdout + result.stderr)
        return result

    def test_native_objects_and_wrappers(self):
        for opt in ('-O0', '-O2', '-O3'):
            obj = self.d/(opt[1:]+'.o')
            r = self.run_command(self.flags + [opt, '-c', str(self.d/'scalar.cpp'),
                                              '-o', str(obj)], opt[1:]+'-build.log')
            self.assertEqual(r.returncode, 0, r.stderr)
            dump = self.run_command([self.objdump, '-d', '--no-show-raw-insn', str(obj)],
                                    opt[1:]+'.dis')
            self.assertEqual(dump.returncode, 0, dump.stderr)
            self.assertNotIn('v.cvt', dump.stdout)
            primitive_obj = self.d/(opt[1:]+'-primitives.o')
            r = self.run_command(self.flags + [opt, '-c', str(self.d/'primitives.cpp'),
                                              '-o', str(primitive_obj)],
                                 opt[1:]+'-primitives-build.log')
            self.assertEqual(r.returncode, 0, r.stderr)
            dump = self.run_command([self.objdump, '-d', '--no-show-raw-insn', str(primitive_obj)],
                                    opt[1:]+'-primitives.dis')
            self.assertEqual(dump.returncode, 0, dump.stderr)
            assert_primitives(self, dump.stdout)
        (self.d/'wrappers.cpp').write_text('''#include <common/pto_tileop.hpp>
extern "C" int32_t implicit(float x) { return linx_cvt_as<int32_t>(x); }
extern "C" int32_t explicit_mode(float x) {
 return linx_cvt_as<LINX_RHB, LINX_SAT, int32_t>(x);
}
extern "C" void qualified(int32_t &d, const float &s) {
 linx_cvt<pto::LINX_RNE, pto::LINX_SAT>(d, s);
}
extern "C" void volatile_objects(volatile int32_t &d, const volatile float &s) {
 linx_cvt<pto::LINX_RHB, pto::LINX_SAT>(d, s);
}
extern "C" void discarded(float s) {
 (void)linx_cvt_as<pto::LINX_RTO, pto::LINX_NOSAT, int32_t>(s);
}
''')
        r = self.run_command(self.flags + ['-O2', '-c', str(self.d/'wrappers.cpp'),
                                          '-o', str(self.d/'wrappers.o')], 'wrappers.log')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_command(self.flags + ['-O2', '-S', '-emit-llvm',
                                          str(self.d/'wrappers.cpp'), '-o',
                                          str(self.d/'wrappers.ll')], 'wrappers-ir.log')
        self.assertEqual(r.returncode, 0, r.stderr)
        ir = (self.d/'wrappers.ll').read_text()
        body = re.search(r'define[^\n]*@volatile_objects\(.*?^}', ir, re.S | re.M)[0]
        # Some Linx revisions lower scalar memory to target intrinsics before
        # writing IR. Their final i32 1 argument carries the volatile bit.
        loads = re.findall(r'load volatile float[^\n]*|call i64 @llvm\.linx\.scalar\.load[^\n]*', body)
        stores = re.findall(r'store volatile i32[^\n]*|call void @llvm\.linx\.scalar\.store[^\n]*', body)
        self.assertEqual(len(loads), 1)
        self.assertEqual(len(stores), 1)
        for access in loads + stores:
            if '@llvm.linx.scalar.' in access:
                self.assertIn('i32 4, i32 1)', access)
        self.assertLess(body.index(loads[0]), body.index('asm sideeffect'))
        self.assertLess(body.index('asm sideeffect'), body.index(stores[0]))
        body = re.search(r'define[^\n]*@discarded\(.*?^}', ir, re.S | re.M)[0]
        self.assertIn('asm sideeffect', body)
        self.assertIn('fcvtz.fs2sw', body)

    def test_instruction_mapping_rejects_swapped_primitives(self):
        mutation = self.d/'mutation/jcore'
        mutation.mkdir(parents=True)
        header = (ROOT/'include/jcore/ScalarCvt.hpp').read_text()
        mutated = header.replace('"fcvtn"', '"swap"').replace('"fcvtz"', '"fcvtn"').replace('"swap"', '"fcvtz"')
        self.assertNotEqual(mutated, header)
        (mutation/'ScalarCvt.hpp').write_text(mutated)
        obj = self.d/'mutation.o'
        source_file = mutation.parent/'primitives.cpp'
        source_file.write_text('#include "jcore/ScalarCvt.hpp"\n' + primitive_source())
        r = self.run_command(self.flags + ['-O2', '-c', str(source_file), '-o', str(obj)],
                             'mutation-build.log')
        self.assertEqual(r.returncode, 0, r.stderr)
        dump = self.run_command([self.objdump, '-d', '--no-show-raw-insn', str(obj)], 'mutation.dis')
        self.assertEqual(dump.returncode, 0, dump.stderr)
        with self.assertRaisesRegex(AssertionError, 'mode_0_0'):
            assert_primitives(self, dump.stdout)

    def test_target_capability_matrix(self):
        p = self.d/'capability.cpp'
        p.write_text('#include <common/pto_tileop.hpp>\n'
                     'extern "C" int32_t f(float x) { return linx_cvt_as<int32_t>(x); }')
        # Test old compilers and zero-valued macros as restricted Janus.
        for name, options in (('no-macro', ['-U__linx_simt']),
                              ('zero-macro', ['-D__linx_simt=0']),
                              ('no-contract', ['-mcpu=simt', '-U__linx_simt_contract'])):
            output = self.d/(name+'.ll')
            r = self.run_command(self.flags + options + ['-O2', '-S', '-emit-llvm',
                                     str(p), '-o', str(output)], name+'.log')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('fcvtn.fs2sw', output.read_text())
            self.assertNotIn('v.cvt', output.read_text())
        flags = [flag for flag in self.flags if not flag.startswith('-mcpu=')]
        matrices = (
            ('janus', ['-mcpu=janus'], False),
            ('simt', ['-mcpu=simt'], True),
            ('janus-no-simt', ['-mcpu=janus', '-Xclang', '-target-feature', '-Xclang', '-simt'], False),
            ('janus-simt', ['-mcpu=janus', '-Xclang', '-target-feature', '-Xclang', '+simt'], True),
            ('simt-disabled', ['-mcpu=simt', '-Xclang', '-target-feature', '-Xclang', '-simt'], False),
        )
        has_capability = False
        for name, options, enabled in matrices:
            r = self.run_command(flags + options + ['-dM', '-E', '-x', 'c++', '/dev/null'],
                                 name+'-macros.log')
            self.assertEqual(r.returncode, 0, r.stderr)
            macro = re.search(r'^#define __linx_simt (\d+)$', r.stdout, re.M)
            if name == 'simt':
                contract = re.search(r'^#define __linx_simt_contract (\d+)$', r.stdout, re.M)
                has_capability = bool(contract and int(contract[1]) >= 1 and macro and int(macro[1]))
                if os.environ.get('PTO_CVT_REQUIRE_SIMT_CAPABILITY'):
                    self.assertTrue(has_capability, 'compiler must publish the LLVM #168 SIMT contract')
            if name == 'janus':
                self.assertIsNone(macro)
            elif has_capability:
                self.assertEqual(bool(macro and int(macro[1])), enabled, name)
            # Older compilers may publish __linx_simt without the versioned
            # contract. The API must still select the restricted fallback.
            output = self.d/(name+'.ll')
            r = self.run_command(flags + options + ['-O2', '-S', '-emit-llvm',
                                                    str(p), '-o', str(output)], name+'-ir.log')
            self.assertEqual(r.returncode, 0, r.stderr)
            ir = output.read_text()
            if enabled and has_capability:
                self.assertIn('v.cvt.fp322s32', ir)
                self.assertNotIn('fcvtn.fs2sw', ir)
            else:
                self.assertIn('fcvtn.fs2sw', ir)
                self.assertNotIn('v.cvt', ir)
        self.manifest['simt_capability'] = has_capability
        self.write_manifest()
        if not has_capability:
            self.skipTest('legacy compiler verified restricted fallback; compiler-defined SIMT needs LLVM #168')

    def test_header_include_order(self):
        for i, headers in enumerate((
                ('jcore/ScalarCvt.hpp', 'common/pto_tileop.hpp'),
                ('common/pto_tileop.hpp', 'jcore/ScalarCvt.hpp'),
                ('common/pto_rounding.hpp', 'jcore/ScalarCvt.hpp', 'common/pto_tileop.hpp'))):
            p = self.d/f'include-order-{i}.cpp'
            p.write_text(''.join(f'#include <{h}>\n' for h in headers) +
                         'static_assert(LINX_SAT == pto::LINX_SAT);\n'
                         'static_assert(linx_valid_sat<LINX_SAT>::value);\n'
                         'static_assert(pto::detail::linx_valid_sat<pto::LINX_SAT>::value);\n'
                         'int32_t f(float x) { return linx_cvt_as<pto::LINX_RNE,pto::LINX_SAT,int32_t>(x); }')
            r = self.run_command(self.flags + ['-fsyntax-only', str(p)], f'include-order-{i}.log')
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_invalid_combinations(self):
        cases = [
            ('const_dst', 'const int32_t d=0; float s=0; linx_cvt(d,s);', 'destination must be writable'),
            ('as_float_src', 'int32_t d; __attribute__((address_space(6))) float *s=nullptr; '
             'linx_cvt(d,*s);', 'default address space'),
            ('as_int_dst', '__attribute__((address_space(6))) int32_t *d=nullptr; float s=0; '
             'linx_cvt(*d,s);', 'default address space'),

            ('mode', 'int32_t d; float s=0; linx_cvt<8>(d,s);', 'invalid cvt RMode'),
            ('negative_mode', 'int32_t d; float s=0; linx_cvt<-1>(d,s);', 'invalid cvt RMode'),
            ('sat', 'int32_t d; float s=0; linx_cvt<1,2>(d,s);', 'invalid cvt Sat'),
            ('type', 'float d; int32_t s=0; linx_cvt(d,s);', 'supports only FP32 to S32'),
            ('double', 'int32_t d; double s=0; linx_cvt(d,s);', 'supports only FP32 to S32'),
            ('packed', '__fp16x2 d; float s=0; linx_cvt_packed(d,s,s);', 'legacy SIMT conversion/BF16 API unavailable'),
            ('p2p', '__fp16x2 d,s; linx_cvt(d,s);', 'supports only FP32 to S32'),
            ('as6', '__attribute__((address_space(6))) __fp16x2 *d=nullptr; '
             '__bf16x2 s; linx_cvt(*d,s);', 'legacy SIMT conversion/BF16 API unavailable'),
            ('package', '__fp16x2 d; float s=0; linx_cvt_package(d,s,s);', 'legacy SIMT conversion/BF16 API unavailable'),
            ('package_as', 'float s=0; (void)linx_cvt_package_as<__fp16x2>(s,s);', 'legacy SIMT conversion/BF16 API unavailable'),
            ('as', 'double s=0; (void)linx_cvt_as<int32_t>(s);', 'supports only FP32 to S32'),
        ]
        for name, body, diagnostic in cases:
            with self.subTest(case=name):
                p = self.d/(name+'.cpp')
                p.write_text('#include <common/pto_tileop.hpp>\nvoid f(){'+body+'}\n')
                r = self.run_command(self.flags + ['-O2', '-c', str(p), '-o',
                                                  str(self.d/(name+'.o'))], name+'.log')
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(diagnostic, r.stderr)
                self.assertNotIn('Do not know how to promote', r.stderr)
                self.assertNotIn('PLEASE submit a bug report', r.stderr)

    def build_elf(self, name):
        start = self.d/'start.s'
        start.write_text(""".global _start
.global scalar_cvt_done
.type _start,@function
.text
_start:
 bstart.std call main
 c.setret 2, ->ra
scalar_cvt_done:
 bstart.std direct, scalar_cvt_done
""")
        elf = self.d/(name+'.elf')
        r = self.run_command(self.flags + ['-O2', '-static', '-nostdlib',
                                          '-Wl,-e,_start', str(start),
                                          str(self.d/(name+'.cpp')), '-o', str(elf)],
                             name+'-elf-build.log')
        self.assertEqual(r.returncode, 0, r.stderr)
        return elf

    def compare_model(self, elf, symbol, expected, labels, acceptance):
        if not os.environ.get('LINX_MODEL_ROOT'):
            self.skipTest(f'set LINX_MODEL_ROOT for {acceptance} ELF execution')
        r = self.run_command(['readelf', '-sW', str(elf)], elf.stem+'-symbols.log')
        self.assertEqual(r.returncode, 0, r.stderr)
        symbols = {fields[-1]: int(fields[1], 16) for line in r.stdout.splitlines()
                   if len(fields := line.split()) == 8 and fields[0].endswith(':')
                   and fields[0][:-1].isdigit()}
        address = symbols[symbol]
        done = symbols['scalar_cvt_done']
        golden = struct.pack('<'+'I'*len(expected), *expected)
        (self.d/(elf.stem+'-golden.bin')).write_bytes(golden)
        dump = self.d/(elf.stem+'-observed.bin')
        model = Path(os.environ['LINX_MODEL_ROOT'])/'bin/gfrun'
        record = acceptance+'_acceptance'
        self.manifest[record] = 'failed'
        try:
            r = self.run_command([str(model), '-f', str(elf), '-s', 'softcore.multiThreadNum=1',
                                  '--stop_pc', str(done),
                                  '--dump-memory', f'0x{address:x}:{len(golden)}:{dump}'],
                                 elf.stem+'-model.log')
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-3000:])
            self.assertTrue(dump.exists(), f'model did not export {acceptance} results')
            observed = dump.read_bytes()
            self.assertEqual(len(observed), len(golden))
            actual = struct.unpack('<'+'I'*len(expected), observed)
            for label, got, want in zip(labels, actual, expected):
                self.assertEqual(got, want, f'{label}: got={got:#x} expected={want:#x}')
            self.manifest[record] = 'passed'
        finally:
            self.write_manifest()

    def test_native_elf_numerical_results(self):
        elf = self.build_elf('scalar')
        expected = [0x12345678]
        labels = ['leading guard']
        for sat in range(2):
            for mode, name in enumerate(MODES):
                for bits in self.bits:
                    expected.append(oracle(bits, mode, sat))
                    labels.append(f'{name} sat={sat} input={bits:#010x}')
        self.compare_model(elf, 'scalar_cvt_result', expected + [0xabcdef01],
                           labels + ['trailing guard'], 'numerical')

    def test_native_elf_sticky_status(self):
        (self.d/'status.cpp').write_text(status_source())
        elf = self.build_elf('status')
        expected = [0x12345678]
        labels = ['leading guard']
        for mode in MODES:
            for sat in range(2):
                for discard in (False, True):
                    for seed in (0, DZ):
                        for name, _, flags in STATUS_CASES:
                            expected.append(seed | flags)
                            labels.append(f'{mode} sat={sat} discard={discard} seed={seed:#x} {name}')
        self.compare_model(elf, 'status_result', expected + [0xabcdef01],
                           labels + ['trailing guard'], 'status')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--host-check':
        host_check(sys.argv[2])
    else:
        unittest.main()
