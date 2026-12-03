"""Host-only controls for the optimized-IR guard reader."""
import unittest

from issue323_ir_contract import check_paths, tlsu_count

BASIC = '''
entry:
  %pe = call i64 @llvm.linx.get.thread.id()
  %guard = icmp eq i64 %pe, 0
  %tile = call <128 x i32> asm sideeffect "BSTART.TIMG2COL B.IOT mask=1111, last, ->", ""()
  br i1 %guard, label %store, label %exit
store:
  call void asm sideeffect "BSTART.TLSU TSTORE, FP32", ""()
  br label %exit
exit:
  ret void
'''


class IRContract(unittest.TestCase):
    def test_pe_guard_and_collective(self):
        for pe in range(4):
            check_paths(BASIC, pe, rows=16, m=16)

    def test_pe_independent_validation_branch(self):
        guarded = BASIC.replace('  %pe =',
            '  %valid = call i1 @validate()\n'
            '  br i1 %valid, label %kernel, label %invalid\n'
            'invalid:\n  call void @llvm.trap()\n  unreachable\n'
            'kernel:\n  %pe =')
        for pe in range(4):
            check_paths(guarded, pe, rows=16, m=16)

    def test_wrong_pe_or_missing_guard(self):
        for mutant in (BASIC.replace('i64 %pe, 0', 'i64 %pe, 1'),
                       BASIC.replace('br i1 %guard, label %store, label %exit',
                                     'br label %store')):
            with self.assertRaisesRegex(AssertionError, 'consumes an empty shard'):
                check_paths(mutant, 1, rows=16, m=16)

    def test_guarded_producer(self):
        producer = next(line for line in BASIC.splitlines() if 'BSTART.TIMG2COL' in line)
        mutant = BASIC.replace(producer + '\n', '').replace('store:\n', 'store:\n' + producer + '\n')
        with self.assertRaisesRegex(AssertionError, 'skips collective producer'):
            check_paths(mutant, 1, rows=16, m=16)

    def test_spill_before_guard(self):
        mutant = BASIC.replace('  br i1', '  call void @llvm.linx.blk.tstore.v128i32()\n  br i1')
        with self.assertRaisesRegex(AssertionError, 'consumes an empty shard'):
            check_paths(mutant, 1, rows=16, m=16)

    def test_unknown_pe_predicate_fails(self):
        mutant = BASIC.replace('icmp eq i64 %pe, 0', 'call i1 @unknown(i64 %pe)')
        with self.assertRaisesRegex(AssertionError, 'unsupported PE guard'):
            check_paths(mutant, 1, rows=16, m=16)

    def test_runtime_saturating_shards(self):
        runtime = BASIC.replace(
            '%guard = icmp eq i64 %pe, 0',
            '%start = shl i64 %pe, 5\n'
            '  %remain = call i64 @llvm.usub.sat.i64(i64 %groupRows, i64 %start)\n'
            '  %rows = call i64 @llvm.umin.i64(i64 %remain, i64 32)\n'
            '  %guard = icmp ne i64 %rows, 0')
        for rows in range(1, 129):
            for pe in range(4):
                check_paths(runtime, pe, rows, 32, rows)

    def test_objdump_spellings(self):
        for op in ('TLOAD', 'TSTORE'):
            for text in (f'BSTART.TLSU {op}, FP32', f'BSTART.{op} FP32'):
                self.assertEqual(tlsu_count(text, op), 1)
                self.assertEqual(tlsu_count(text, 'TSTORE' if op == 'TLOAD' else 'TLOAD'), 0)
        self.assertEqual(tlsu_count('TSTORE.M162ND', 'TSTORE'), 0)


if __name__ == '__main__':
    unittest.main()
