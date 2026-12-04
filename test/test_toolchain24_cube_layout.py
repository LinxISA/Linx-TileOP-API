import re
import subprocess
import unittest
from pathlib import Path

import test_llvm138_narrow_tcmp as narrow


class CubeLayoutTest(unittest.TestCase):
    setUpClass = classmethod(narrow.LLVM138NarrowTCMPTest.setUpClass.__func__)
    compile = narrow.LLVM138NarrowTCMPTest.compile

    def test_cube_comparison_and_select_layouts(self):
        source = self.output / "cube-layout.cpp"
        for rows, layout in ((16, "CubeM16"), (32, "CubeM32")):
            for mode in ("EQ", "NE", "LT", "LE", "GT", "GE"):
                with self.subTest(layout=layout, mode=mode):
                    source.write_text(
                        '#include <common/pto_tileop.hpp>\nusing namespace pto;\n'
                        f'using Values = Tile<Location::Vec, uint32_t, {rows}, 4, '
                        f'BLayout::{layout}>;\n'
                        f'using Mask = Tile<Location::Vec, uint8_t, {rows}, 4, '
                        f'BLayout::{layout}>;\n'
                        'void compare(Values &left, Values &right, Mask &mask) {\n'
                        f'TCMP<CmpMode::{mode}>(mask, left, right);\n'
                        'TSEL(left, mask, right);\n}\n'
                        'void scalar(Values &left, Values &right, Mask &mask, '
                        'uint32_t threshold) {\n'
                        f'TCMPS<CmpMode::{mode}>(mask, left, threshold);\n'
                        'TSEL(left, mask, right);\n}\n'
                    )
                    obj = self.output / "cube-layout.o"
                    result = self.compile("-c", str(source), "-o", str(obj))
                    self.assertEqual(result.returncode, 0, result.stdout)
                    text = subprocess.check_output([
                        str(Path(self.flags[0]).parent /
                            "llvm-objdump"), "-d",
                        "--disassembler-options=no-tile-macros", str(obj),
                    ], text=True)
                    bundles = re.findall(
                        r'BSTART\.TEPL\s+(TCMP|TCMPS|TSEL)\b'
                        r'([^\n]*\n(?:(?![^\n]*BSTART)[^\n]*\n)*)', text)
                    self.assertEqual(
                        [op for op, _ in bundles],
                        ['TCMP', 'TSEL', 'TCMPS', 'TSEL'], text)
                    for op, bundle in bundles:
                        attributes = re.findall(r'B\.DATR[^\n]*', bundle)
                        if op == 'TSEL':
                            # TSEL infers layout from the numeric sources and
                            # uses Null padding with no attribute record.
                            self.assertEqual(attributes, [], f'{op}{bundle}')
                            continue
                        # TCMP/TCMPS inherit the CUBE source descriptor.
                        # The disassembler may omit EQ as the default mode.
                        self.assertEqual(len(attributes), 1, f'{op}{bundle}')
                        match = re.fullmatch(
                            r'B\.DATR\s+NORM\.normal, Zero(?:, (EQ|NE|LT|LE|GT|GE))?\s*',
                            attributes[0])
                        self.assertIsNotNone(match, f'{op}{bundle}')
                        self.assertEqual(match[1] or 'EQ', mode, f'{op}{bundle}')


if __name__ == "__main__":
    unittest.main()
