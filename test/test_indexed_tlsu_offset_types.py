"""Indexed GM displacements use 32/64-bit integer lanes, including masks/ranges."""
import re
import unittest

import test_llvm138_narrow_tcmp as native


class IndexedTLSUOffsetTypes(unittest.TestCase):
    setUpClass = classmethod(native.LLVM138NarrowTCMPTest.setUpClass.__func__)
    compile = native.LLVM138NarrowTCMPTest.compile

    def source(self, dtype, operation, bounded, *, view_dtypes=(), element=False,
               elements=128):
        args = {
            'MGATHER': 'data, gm, offsets',
            'MSCATTER': 'gm, data, offsets',
            'MGATHER_MASK': 'data, gm, offsets, mask',
            'MSCATTER_MASK': 'gm, data, offsets, mask',
        }[operation]
        if bounded:
            args += ', IndexedByteRange{0, 4096}'
        offset_type = (f'ElementTile<{dtype}, {elements}>' if element else
                       f'Tile<Location::Vec, {dtype}, 1, {elements}, BLayout::RowMajor>')
        offset_parameter = 'backing_offsets' if view_dtypes else 'offsets'
        parameter = offset_parameter
        views = []
        for i, view_dtype in enumerate(view_dtypes):
            name = 'offsets' if i == len(view_dtypes) - 1 else f'view_{i}'
            views.append(f'  auto {name} = reinterpret_tile<{view_dtype}>({parameter});')
            parameter = name
        view_source = '\n'.join(views)
        return f'''#include <common/pto_tileop.hpp>
using namespace pto;
using Data = Tile<Location::Vec, float, 1, {elements}, BLayout::RowMajor>;
using Offset = {offset_type};
using Mask = Tile<Location::Vec, uint8_t, 1, {elements}, BLayout::RowMajor>;
using GM = global_tensor<float, RowMajor<1, {elements}>>;
void check(Data &data, Offset &{offset_parameter}, Mask &mask, GM &gm) {{
{view_source}
  {operation}({args});
}}
'''

    def all_overloads_source(self, dtype, **kwargs):
        functions = []
        for i, (operation, bounded) in enumerate(
                (op, bounded)
                for op in ('MGATHER', 'MSCATTER', 'MGATHER_MASK', 'MSCATTER_MASK')
                for bounded in (False, True)):
            text = self.source(dtype, operation, bounded, **kwargs)
            functions.append(text[text.index('void check('):].replace(
                'void check(', f'void check_{i}('))
        prefix = text.split('void check(')[0]
        return prefix + '\n'.join(functions)

    def test_legal_integer_offsets(self):
        # Every public ordinary/masked overload, with and without a range.
        for dtype in ('int32_t', 'uint32_t', 'int64_t', 'uint64_t'):
            source = self.output / (dtype + '.cpp')
            source.write_text(self.all_overloads_source(dtype))
            result = self.compile('-fsyntax-only', str(source))
            self.assertEqual(result.returncode, 0, result.stdout)
            result = self.compile('-c', str(source), '-o', str(self.output / (dtype + '.o')))
            self.assertEqual(result.returncode, 0, result.stdout)

    def test_legal_integer_offset_views(self):
        # Integer views must remain usable, including nested views and typed
        # ElementTile carriers rather than only the default U32 carrier.
        for dtype, views in (
                ('int32_t', ('uint32_t',)),
                ('uint32_t', ('int32_t', 'uint32_t')),
                ('uint32_t', ('float', 'uint32_t')),
                ('int64_t', ('uint64_t',)),
                ('uint64_t', ('int64_t', 'uint64_t'))):
            for element in (False, True):
                with self.subTest(dtype=dtype, views=views, element=element):
                    source = self.output / 'integer-views.cpp'
                    source.write_text(self.all_overloads_source(
                        dtype, view_dtypes=views, element=element))
                    result = self.compile('-c', str(source), '-o',
                                          str(self.output / 'integer-views.o'))
                    self.assertEqual(result.returncode, 0, result.stdout)

    def assert_rejected_overloads(self, dtype, **kwargs):
        source = self.output / 'invalid-overloads.cpp'
        source.write_text(self.all_overloads_source(dtype, **kwargs))
        result = self.compile('-fsyntax-only', '-ferror-limit=0', str(source))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        # Require the intended static assertion from all eight overloads,
        # rather than treating any unrelated compilation failure as success.
        diagnostics = re.findall(
            r'error: static assertion failed[^\n]*'
            r'indexed TLSU byte offsets must use S32, U32, S64, or U64',
            result.stdout)
        self.assertEqual(len(diagnostics), 8, result.stdout)

    def test_reject_floating_offset_carrier_views(self):
        # Plain Tile<float> has a generic U32 C++ carrier, but its producer
        # descriptor is FP32. ElementTile<float> has a typed FP32 carrier.
        # Cover the original 1x32 plain Tile repro and the existing 128-lane
        # fixtures, including nested views of both profiles.
        for element, elements in ((False, 32), (False, 128), (True, 128)):
            for views in (('uint32_t',), ('uint32_t', 'int32_t')):
                with self.subTest(element=element, elements=elements, views=views):
                    self.assert_rejected_overloads(
                        'float', view_dtypes=views, element=element,
                        elements=elements)

    def test_reject_floating_offset_views_of_integer_carriers(self):
        # Carrier validation must supplement, rather than replace, view dtype
        # validation: an FP32 view of a legal U32 register is also illegal.
        self.assert_rejected_overloads(
            'uint32_t', view_dtypes=('float',), element=True)

    def test_offset_validation_has_no_runtime_call_at_o0(self):
        for dtype in ('int32_t', 'uint32_t', 'int64_t', 'uint64_t'):
            with self.subTest(dtype=dtype):
                source = self.output / 'offsets-o0.cpp'
                source.write_text(self.all_overloads_source(dtype))
                result = self.compile('-O0', '-S', '-emit-llvm', str(source), '-o', '-')
                self.assertEqual(result.returncode, 0, result.stdout)
                # Ensure all eight wrapper bodies are present in unoptimized IR.
                operations = re.findall(r'asm sideeffect [^\n]*BSTART\.TLSU M', result.stdout)
                self.assertEqual(len(operations), 8, result.stdout)
                self.assertNotIn('check_indexed_tlsu_offset_type', result.stdout)
                # No other callable implementation of the validation may replace
                # the old helper and silently retain the same runtime overhead.
                calls = [line for line in result.stdout.splitlines()
                         if re.search(r'\b(?:call|invoke)\b', line)]
                self.assertFalse(any('indexed_tlsu_offset' in line for line in calls),
                                 '\n'.join(calls))

    def test_reject_narrow_and_floating_offsets(self):
        # The concat regression used U16; equal-width floating offsets are
        # invalid too. Confirm each overload diagnoses before code generation.
        self.assert_rejected_overloads('uint16_t')
        for dtype in ('int16_t', 'uint8_t', 'float'):
            source = self.output / 'invalid.cpp'
            source.write_text(self.source(dtype, 'MSCATTER', False))
            result = self.compile('-fsyntax-only', str(source))
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn('indexed TLSU byte offsets must use S32, U32, S64, or U64', result.stdout)


if __name__ == '__main__':
    unittest.main()
