"""Verify assembly binders and the completed Tile at its native consumers."""
import re
import subprocess
import unittest
from pathlib import Path

import test_llvm138_narrow_tcmp as native


SOURCE = native.SOURCES / 'TCvtAssemblyCarrier.cpp'
# Physical B.IOT assigns a fresh entry to the named queue. A selector refers
# back through that queue. Resolve each source to the block that published it.
DESTINATION = re.compile(r'->\s*([tumn])<([^>]+)>', re.I)
SOURCE_SELECTOR = re.compile(r'([tumn])#(\d+)(\.reuse)?', re.I)


def blocks(text):
    return re.split(r'(?=(?<![.\w])(?:[CL]\.)?BSTART\.)', text)


def binders(block):
    return re.findall(r'\bB\.IOT\s+([^\n]+)', block)


def sources(binder):
    return SOURCE_SELECTOR.findall(binder.split('mask=', 1)[0])


class TCvtAssemblyCarrier(unittest.TestCase):
    setUpClass = classmethod(native.LLVM138NarrowTCMPTest.setUpClass.__func__)
    compile = native.LLVM138NarrowTCMPTest.compile

    def test_low_optimization_keeps_assign_data_inline(self):
        result = self.compile(
            '-O0', '-S', '-emit-llvm',
            str(native.SOURCES / 'AssignDataCarrier.cpp'), '-o', '-')
        self.assertEqual(result.returncode, 0, result.stdout)
        function = re.search(
            r'^define [^\n]*@assign_packed\([^\n]*\{\n(.*?)^\}',
            result.stdout, re.M | re.S,
        )
        self.assertIsNotNone(function, result.stdout)
        body = function[1]
        self.assertNotRegex(body, r'\bcall\b[^\n]*(?:assignData|llvm\.memcpy)')
        carrier = re.search(r'(%[\w.]+) = load <512 x i32>,', body)
        self.assertIsNotNone(carrier, body)
        self.assertIn(f'store <512 x i32> {carrier[1]},', body)

    def test_continuation_preserves_both_input_roles(self):
        result = self.compile('-O2', '-S', '-emit-llvm', str(SOURCE), '-o', '-')
        self.assertEqual(result.returncode, 0, result.stdout)
        continuations = [line for line in result.stdout.splitlines()
                         if 'call void asm' in line and 'B.ASSEMBLE' in line]
        self.assertEqual(len(continuations), 15)  # three per fixture function
        # Check the two roles before register allocation. LLVM may infer
        # ParentRef reuse on its own even if the assembly template omits it.
        for line in continuations:
            records = binders(line.replace(r'\0A', '\n'))
            self.assertEqual(len(records), 1, line)
            binder = records[0]
            inputs = binder.split(', mask=', 1)[0].split(', ')
            self.assertEqual(len(inputs), 2, binder)
            math_source, parent_ref = inputs
            self.assertTrue(math_source.endswith('.reuse'), binder)
            self.assertTrue(parent_ref.endswith('.reuse'), binder)

    def test_packed_parent_and_continuation_reuse(self):
        obj = self.output / 'tcvt.o'
        result = self.compile('-O2', '-c', str(SOURCE), '-o', str(obj))
        self.assertEqual(result.returncode, 0, result.stdout)
        disassembly = subprocess.check_output([
            str(Path(self.flags[0]).parent / 'llvm-objdump'), '-dr',
            '--no-show-raw-insn', '--disassembler-options=no-tile-macros',
            str(obj),
        ], text=True)
        functions = dict(re.findall(
            r'^[0-9a-f]+ <(\w+)>:\n(.*?)(?=^Disassembly of section|\Z)',
            disassembly, re.M | re.S,
        ))
        profiles = {
            'm32_direct': ('2KB', '3', 'BF16', 'TMATMULMX', 'e2m1x2'),
            'm32_subview': ('2KB', '3', 'BF16', 'TMATMULMX', 'e2m1x2'),
            'm16_direct': ('4KB', '4', 'BF16', 'TSTORE', 'FP32'),
            'row_direct': ('512B', '1', 'S32', 'TSTORE', 'FP32'),
            'm32_cross_call': ('2KB', '3', 'BF16', 'TSTORE', 'e2m1x2'),
        }
        for name, profile in profiles.items():
            with self.subTest(function=name):
                self.check_function(functions[name], *profile,
                                    subview=name == 'm32_subview',
                                    cross_call=name == 'm32_cross_call')

    def check_function(self, body, size, writer, source_dtype, consumer, dtype,
                       *, subview, cross_call):
        queues = {queue: [] for queue in 'tumn'}
        parent = None
        phases = []
        consumed = []
        call_seen = False
        reload_block = None

        def producer(selector):
            queue, distance, _ = selector
            entries = queues[queue.lower()]
            self.assertIn(int(distance), range(1, len(entries) + 1), body)
            return entries[-int(distance)]

        for block in blocks(body):
            records = binders(block)
            destinations = DESTINATION.findall(' '.join(records))
            if 'opaque_call' in block:
                call_seen = True

            if 'B.ASSEMBLE' in block:
                self.assertRegex(block, r'BSTART\.TEPL\s+TCVT\b')
                modifier = re.search(
                    r'B\.ASSEMBLE\s+([01]),\s+([01]),[^\n]*,\s*(\d+)[ \t]*$',
                    block, re.M,
                )
                self.assertIsNotNone(modifier, block)
                init, last, width = modifier.groups()
                phases.append((init, last))
                self.assertEqual(width, writer, block)
                self.assertEqual('B.SUBVIEW' in block, subview, block)
                self.assertEqual(len(records), 1, block)
                self.assertRegex(records[0], r'mask=1111,\s+last')
                operands = sources(records[0])
                self.assertEqual(len(operands), 1 if init == '1' else 2, block)
                # The math input and ParentRef are independent source slots.
                if init == '1':
                    self.assertIsNone(parent, block)
                    self.assertEqual([capacity for _, capacity in destinations],
                                     [size], block)
                    parent = block
                else:
                    self.assertFalse(destinations, block)
                    self.assertEqual(operands[0][2], '.reuse', block)
                    self.assertEqual(operands[1][2], '.reuse', block)
                    self.assertEqual(producer(operands[1]), parent, block)
                math_source = producer(operands[0])
                self.assertRegex(math_source, r'BSTART\.TLOAD\s+' + source_dtype)
                if subview:
                    self.assertIn('ND2M32', math_source)
                    self.assertRegex(math_source, r'128,\s*->lb0')

            if re.match(r'BSTART\.' + consumer + r'\s+', block):
                self.assertRegex(block, r'BSTART\.' + consumer + r'\s+' + dtype)
                self.assertTrue(phases and phases[-1][1] == '1', block)
                operand = sources(records[0])[0]
                expected = reload_block if call_seen else parent
                self.assertIsNotNone(expected, block)
                self.assertEqual(producer(operand), expected, block)
                consumed.append((operand[2], block))
            if call_seen and re.match(r'BSTART\.TLOAD\s+', block):
                self.assertIsNone(reload_block, block)
                self.assertRegex(block, r'BSTART\.TLOAD\s+e2m1x2\b')
                self.assertIn('ND2M32', block)
                self.assertEqual([capacity for _, capacity in destinations],
                                 [size], block)
                self.assert_packed_shape(block)
                reload_block = block

            for queue, _ in destinations:
                queues[queue.lower()].append(block)

        self.assertEqual(phases, [('1', '0'), ('0', '0'), ('0', '0'), ('0', '1')], body)
        # In the cross-call path one store is the stack save and two stores
        # write the requested outputs. All three use the packed descriptor.
        self.assertEqual(len(consumed), 3 if cross_call else 2, body)
        self.assertEqual(consumed[0][0], '.reuse', body)
        if cross_call:
            self.assertIsNotNone(reload_block, body)
            for _, block in consumed:
                self.assertIn('M322ND', block)
                self.assert_packed_shape(block)

    def assert_packed_shape(self, block):
        self.assertRegex(block, r'128,\s*->lb0')
        self.assertRegex(block, r'32,\s*->lb1')


if __name__ == '__main__':
    unittest.main()
