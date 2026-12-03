#!/usr/bin/env python3
"""Run the native TCOLARG -> TSTORE fixture with gfrun.

Set LINX_GFRUN, LINX_CXX and LINX_SYSROOT to run this optional model test.
"""

import os
from pathlib import Path
import struct
import subprocess
import unittest

import test_llvm138_narrow_tcmp as native
from test_tcolsum_runtime import read_symbols


@unittest.skipUnless(os.environ.get('LINX_GFRUN'), 'LINX_GFRUN is required')
class ColumnArgRuntime(unittest.TestCase):
    setUpClass = classmethod(native.LLVM138NarrowTCMPTest.setUpClass.__func__)
    compile = native.LLVM138NarrowTCMPTest.compile

    def test_cube_column_arg_stores_lowest_winning_indices(self):
        obj, elf = (self.output / f'tcolarg.{suffix}' for suffix in ('o', 'elf'))
        compiled = self.compile(
            '-ffreestanding', '-fno-builtin', '-fno-exceptions',
            '-mlinx-runtime-intra-abi', '-c',
            str(native.SOURCES / 'TColArgContract.cpp'), '-o', str(obj))
        self.assertEqual(compiled.returncode, 0, compiled.stdout)
        tool_dir = Path(native.CXX).parent
        layout = self.output / 'tcolarg.ld'
        layout.write_text("""
PHDRS { text PT_LOAD FLAGS(5); data PT_LOAD FLAGS(6); }
SECTIONS {
  . = 0x10000;
  .text : { *(.text*) } :text
  .rodata : { *(.rodata*) } :text
  . = ALIGN(0x1000);
  .data : { *(.data*) *(.sdata*) } :data
  .bss : { *(.bss*) *(.sbss*) } :data
  /DISCARD/ : { *(.init_array*) }
}
""")
        subprocess.run(
            [str(tool_dir / 'ld.lld'), '-m', 'elf64llinxv5', '-e', '_start',
             '-T', str(layout), '--gc-sections', '-o', str(elf), str(obj)],
            check=True)
        address, size = read_symbols(tool_dir / 'llvm-objdump', elf)['tcolarg_result']
        dump = self.output / 'result.bin'
        result = subprocess.run(
            [os.environ['LINX_GFRUN'], '-f', str(elf), '--test-finisher', 'true',
             '--dump-memory', f'{address:#x}:{size}:{dump}'],
            cwd=self.output, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('experimental_test_finisher_stop', result.stdout)
        self.assertEqual(dump.read_bytes(), struct.pack('<8I', *([2, 5, 4, 1] * 2)))


if __name__ == '__main__':
    unittest.main()
