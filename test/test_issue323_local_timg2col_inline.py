#!/usr/bin/env python3
"""Local TIMG2COL call-boundary regression; no numerical/model claim."""
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest

from issue323_ir_contract import check_paths, functions, tlsu_count

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'test/tileop_api/src/Issue323LocalTimg2colInline.cpp'
# Each entry records the tile height and model group row count.
CASES = {
    'm16_params_empty': (16, 16), 'm16_words_empty': (16, 16),
    'm16_group_empty': (16, 16), 'm16_group_full': (16, 64),
    'm16_group_tail': (16, 17), 'm32_params_empty': (32, 32),
    'm32_words_empty': (32, 32), 'm32_group_empty': (32, 32),
    'm32_group_full': (32, 128), 'm32_group_tail': (32, 33),
    'm32_group_runtime': (32, 33),
}
RUNTIME_CASE = 'm32_group_runtime'


class NativeCompilation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = os.environ.get('LINX_CXX')
        if not compiler and os.environ.get('COMPILER_DIR'):
            compiler = str(Path(os.environ['COMPILER_DIR']) / 'clang++')
        if not compiler:
            raise unittest.SkipTest('set LINX_CXX or COMPILER_DIR for native checks')
        output_root = os.environ.get('LINX_TEST_OUTPUT_DIR')
        if output_root:
            root = Path(output_root).resolve()
            root.mkdir(parents=True, exist_ok=True)
            cls.directory = Path(tempfile.mkdtemp(prefix='issue323-', dir=root))
        elif os.environ.get('LINX_MODEL_ROOT'):
            cls.directory = Path(tempfile.mkdtemp(prefix='issue323-model-'))
        else:
            work = tempfile.TemporaryDirectory(prefix='issue323-native-')
            cls.addClassCleanup(work.cleanup)
            cls.directory = Path(work.name)
        print(f'Issue 323 artifacts: {cls.directory}', flush=True)
        cls.version = cls.run_logged(cls.directory, 'compiler', [compiler, '--version']).stdout
        print(cls.version.splitlines()[0], flush=True)
        resource = Path(cls.run_logged(cls.directory, 'resource-dir',
                                       [compiler, '-print-resource-dir']).stdout.strip())
        overlay = cls.directory / 'resource'
        # Linx Clang searches resource TileOP before -I. Test candidate headers.
        shutil.copytree(resource, overlay, ignore=lambda directory, names:
                        ['tileop-api'] if Path(directory) == resource / 'include' else [])
        shutil.copytree(ROOT / 'include', overlay / 'include/tileop-api')
        cls.flags = [compiler, '--target=' + os.environ.get(
            'LINX_TARGET', 'linx64v5-unknown-linux-musl'),
            '-resource-dir', str(overlay), '-std=c++20', '-mlxbc',
            '-fno-discard-value-names',
            '-fenable-matrix', '-D__linx', '-DENABLE_TENSOR_INSTR',
            '-mllvm', '-enable-all-vector-as-tilereg=true']
        cls.flags += shlex.split(os.environ.get('LINX_TEST_CXXFLAGS', ''))
        if os.environ.get('LINX_SYSROOT'):
            sysroot = Path(os.environ['LINX_SYSROOT'])
            cls.flags += ['--sysroot=' + str(sysroot), '-nostdinc++',
                          '-isystem', str(sysroot / 'usr/include/c++/v1')]
        cls.objdump = os.environ.get('LINX_OBJDUMP',
                                     str(Path(compiler).parent / 'llvm-objdump'))

    @staticmethod
    def run_logged(directory, name, command, cwd=ROOT, timeout=120):
        invocation = f'cd {shlex.quote(str(cwd))} && {shlex.join(command)}'
        (directory / f'{name}.command').write_text(invocation + '\n')
        with ((directory / f'{name}.stdout').open('w+') as stdout,
              (directory / f'{name}.stderr').open('w+') as stderr):
            try:
                result = subprocess.run(command, cwd=cwd, stdout=stdout, stderr=stderr,
                                        text=True, timeout=timeout)
            except (OSError, subprocess.TimeoutExpired) as exc:
                (directory / f'{name}.exit').write_text(type(exc).__name__ + '\n')
                raise AssertionError(f'{exc}\nArtifacts: {directory}\n{invocation}') from exc
            stdout.seek(0)
            stderr.seek(0)
            result.stdout, result.stderr = stdout.read(), stderr.read()
        (directory / f'{name}.exit').write_text(str(result.returncode) + '\n')
        if result.returncode:
            raise AssertionError(f'Exit {result.returncode}; artifacts: {directory}\n'
                                 f'{invocation}\n{result.stdout[-3000:]}{result.stderr[-6000:]}')
        return result

    def compile(self, *args, source=SOURCE, directory=None, name='compile'):
        return self.run_logged(directory or self.directory, name,
                               self.flags + list(args) + [str(source)], timeout=300)

    def compile_ir(self, name, *flags, source=SOURCE):
        output = self.directory / (name + '.ll')
        self.compile(*flags, '-S', '-emit-llvm', '-o', str(output),
                     source=source, name=name)
        return output.read_text()

    def test_zero_threshold_ir_has_no_timg2col_wrapper_symbol(self):
        # Producer symbol coverage only. A consumer may still cross the Tile ABI.
        ir = self.compile_ir('zero-threshold', '-O2', '-mllvm', '-inline-threshold=0')
        self.assertNotRegex(ir, r'@_Z8TIMG2COL[^\s(]*\(')
        bodies = functions(ir)
        for name in CASES:
            with self.subTest(function=name):
                self.assertEqual(bodies[name].count('BSTART.TIMG2COL'), 1)

    def check_guards(self, ir, cases):
        bodies = functions(ir)
        for name, (m, rows) in cases.items():
            self.assertIn(name, bodies)
            self.assertEqual(bodies[name].count('BSTART.TIMG2COL'), 1, name)
            self.assertEqual(tlsu_count(bodies[name], 'TSTORE'), 1, name)
            row_counts = range(1, 4 * m + 1) if name == RUNTIME_CASE else (rows,)
            for total in row_counts:
                for pe in range(4):
                    try:
                        check_paths(bodies[name], pe, total, m,
                                    total if name == RUNTIME_CASE else None)
                    except AssertionError as exc:
                        self.fail(f'{name}, groupRows={total}, PE{pe}: {exc}')

    def test_o2_o3_ir_and_objects(self):
        for opt in ('-O2', '-O3'):
            with self.subTest(optimization=opt):
                name = opt[1:]
                ir = self.compile_ir(name + '-ir', opt)
                self.check_guards(ir, CASES)
                output = self.directory / (name + '.o')
                self.compile(opt, '-c', '-o', str(output), name=name + '-object')
                dump = self.run_logged(self.directory, name + '-objdump',
                                       [self.objdump, '-d', '-M', 'no-tile-macros', str(output)]).stdout
                self.assertNotIn('_Z8TIMG2COL', dump)
                bodies = dict(re.findall(
                    r'^[0-9a-f]+ <(\w+)>:\n(.*?)'
                    r'(?=^Disassembly of section|^[0-9a-f]+ <[A-Za-z_]|\Z)',
                    dump, re.M | re.S))
                self.assertTrue(CASES.keys() <= bodies.keys(), dump)
                for case in CASES:
                    body = bodies[case]
                    self.assertEqual(body.count('BSTART.TIMG2COL'), 1, body)
                    self.assertEqual(tlsu_count(body, 'TSTORE'), 1, body)
                    self.assertEqual(tlsu_count(body, 'TLOAD'), 0, body)
                self.assertNotRegex(dump, r'(?m)^\s*[0-9a-f]+:[^\n]*\sT(?:STORE|LOAD)\.')

    def test_doc_examples_and_guard_negative_controls(self):
        text = (ROOT / 'docs/block/TIMG2COL.md').read_text().split('## 使用示例', 1)[1]
        fence = chr(96) * 3
        example = text.split(fence + 'cpp\n', 1)[1].split(fence, 1)[0]
        cases = {'example_pe0': (16, 16), 'example_tail17': (16, 17)}
        producer = '  TIMG2COL(dst, src, exampleParams);\n'
        guard = '  if (get_thread_idx() == 0)\n'
        store = '    TSTORE(out, dst);\n'
        body = re.search(r'extern "C" void example_pe0\([^\n]*\n.*?^}', example,
                         re.M | re.S)[0]
        self.assertIn(producer + guard + store, body)
        mutations = {
            'wrong_pe': (body.replace('== 0', '== 1'), 'consumes an empty shard'),
            'no_guard': (body.replace(guard, ''), 'consumes an empty shard'),
            'guarded_producer': (body.replace(producer + guard + store,
                guard.rstrip() + ' {\n  ' + producer + store + '  }\n'),
                'skips collective producer'),
        }
        source = self.directory / 'docs-example.cpp'
        source.write_text(example + ''.join(
            '\n' + mutant.replace('example_pe0', name) + '\n'
            for name, (mutant, _) in mutations.items()))
        ir = self.compile_ir('docs-example', '-O2', source=source)
        self.check_guards(ir, cases)
        bodies = functions(ir)
        for name, (_, reason) in mutations.items():
            with self.subTest(mutation=name):
                with self.assertRaisesRegex(AssertionError, reason):
                    check_paths(bodies[name], pe=1, rows=16, m=16)

    @unittest.skipUnless(os.environ.get('LINX_MODEL_ROOT'),
                         'set LINX_MODEL_ROOT for four-PE golden/canary checks')
    def test_four_pe_golden_and_canary(self):
        model = Path(os.environ['LINX_MODEL_ROOT']).resolve()
        start = self.directory / 'start.s'
        # Same bare entry as the public #164 reproducer; no Tile crosses main's
        # return ABI. The model starts four PEs at this entry.
        start.write_text(
            '.global _start\n.type _start,@function\n.text\n_start:\n'
            ' bstart.std call main\n c.setret 2, ->ra\n c.bstart.sys fall\n'
            ' addi zero, 0x5e, ->x1\n acrc 1\n c.bstop\n')
        shutil.copyfile(SOURCE, self.directory / 'fixture.cpp')
        nm = str(Path(self.flags[0]).parent / 'llvm-nm')
        for name, (_, rows) in CASES.items():
            with self.subTest(function=name):
                directory = self.directory / name
                directory.mkdir()
                (directory / 'compiler-version.txt').write_text(self.version)
                source = directory / 'model.cpp'
                binary, output = directory / 'model.elf', directory / 'result.bin'
                values = [float(i % 13 - 6) for i in range(128 * 3)]
                extra = f', {rows}' if name == RUNTIME_CASE else ''
                source.write_text(
                    '#include "../fixture.cpp"\n'
                    'alignas(128) float input[] = {' +
                    ','.join(repr(v) + 'f' for v in values) + '};\n'
                    f'alignas(128) float result[{rows * 8 + 16}] = {{' +
                    ','.join(['93.0f'] * (rows * 8 + 16)) + '};\n'
                    f'int main() {{ {name}(input, result{extra}); return 0; }}\n')
                expected = [values[r * 3 + c] if c < 3 else 0.0
                            for r in range(rows) for c in range(8)] + [93.0] * 16
                golden = struct.pack('<' + str(len(expected)) + 'f', *expected)
                (directory / 'golden.bin').write_bytes(golden)
                self.compile('-O2', '-ffunction-sections', '-fdata-sections',
                             '-nostdlib++', '-nostartfiles', '-static',
                             '-Wl,--gc-sections', str(start), '-o', str(binary),
                             source=source, directory=directory)
                self.run_logged(directory, 'objdump',
                                [self.objdump, '-d', '-M', 'no-tile-macros', str(binary)])
                symbols = self.run_logged(directory, 'nm', [nm, str(binary)]).stdout
                symbol = re.search(r'^([0-9a-fA-F]+) \w result$', symbols, re.M)
                self.assertIsNotNone(symbol, f'Missing result symbol; artifacts: {directory}')
                address = int(symbol[1], 16)
                command = [str(model / 'bin/gfrun'), '-f', str(binary), '-s',
                           'softcore.multiThreadNum=4', '--dump-memory',
                           f'0x{address:x}:{len(golden)}:{output}']
                result = self.run_logged(directory, 'model', command, cwd=model, timeout=60)
                message = f'Artifacts: {directory}'
                self.assertRegex(result.stdout + result.stderr,
                                 r'Reach the End of Benchmark! R2 = 0\s', message)
                self.assertTrue(output.exists(), message)
                self.assertEqual(output.read_bytes(), golden, message)



if __name__ == '__main__':
    unittest.main()
