import re
import os
import subprocess
from pathlib import Path
import unittest
import test_llvm138_narrow_tcmp as native

class Contracts(unittest.TestCase):
    setUpClass = classmethod(native.LLVM138NarrowTCMPTest.setUpClass.__func__)
    compile = native.LLVM138NarrowTCMPTest.compile

    def build(self, text, *flags):
        path = self.output / 'contracts.cpp'
        path.write_text('#include <common/pto_tileop.hpp>\nusing namespace pto;\n' + text)
        return self.compile(*flags, str(path))

    def test_select_cube_inherits_layout_and_default_null_padding(self):
        text = ''
        for layout, rows, columns in [('CubeM16',16,4),('CubeM32',32,2)]:
            for vr in [rows,-1]:
                name=layout+str(abs(vr)) + ('dynamic' if vr<0 else 'static')
                text += f"""
using T_{name}=Tile<Location::Vec,uint16_t,{rows},{columns},BLayout::{layout},{vr},1>;
using P_{name}=Tile<Location::Vec,uint8_t,{rows},4,BLayout::{layout},{vr},1>;
extern "C" void select_{name}(T_{name}&d, T_{name}&a,T_{name}&b,P_{name}&p) {{ TSEL(d,p,a,b); }}
"""
        result=self.build(text,'-mlinx-runtime-intra-abi','-S','-o','-')
        self.assertEqual(result.returncode,0,result.stdout)
        blocks=re.findall(r'BSTART\.TEPL\s+TSEL,.*?(?=BSTART|#NO_APP)',result.stdout,re.S)
        self.assertEqual(len(blocks),4,result.stdout)
        for block in blocks:
            # TSEL inherits the numeric sources' layout. Omitted B.DATR
            # retains Null padding for static and dynamic CUBE shapes.
            self.assertNotRegex(block, r'B\.DATR\b')

    def test_memory_indices_reject_u16_but_tile_indices_accept_it(self):
        for ranged in [False,True]:
            for dtype in ['uint16_t','uint32_t','int64_t']:
                with self.subTest(ranged=ranged,dtype=dtype):
                    extra=', IndexedByteRange{0, 64}' if ranged else ''
                    result=self.build(f"""
using V=Tile<Location::Vec,float,16,16>;
using I=Tile<Location::Vec,{dtype},16,16>;
void scatter(global_tensor<float,RowMajor<16,16>>&g,V&v,I&i) {{ MSCATTER(g,v,i{extra}); }}
""",'-fsyntax-only')
                    if dtype=='uint16_t':
                        self.assertNotEqual(result.returncode,0,result.stdout)
                        self.assertIn('Indexed memory offsets must use S32/U32/S64/U64',result.stdout)
                    else:self.assertEqual(result.returncode,0,result.stdout)
        result=self.build("""
using V=Tile<Location::Vec,float,16,16>;
using I=Tile<Location::Vec,uint16_t,16,16>;
void local(V&d,V&s,I&i) { TGATHER(d,s,i); TSCATTER(d,s,i); }
""",'-fsyntax-only')
        self.assertEqual(result.returncode,0,result.stdout)

    def test_predicate_transport_roundtrip(self):
        source = Path(__file__).parent / 'tileop_api/src/PredicateTransportRoundTrip.cpp'
        obj = self.output / 'predicate-roundtrip.o'
        result = self.compile('-mlinx-runtime-intra-abi', '-c', str(source), '-o', str(obj))
        self.assertEqual(result.returncode, 0, result.stdout)
        gfrun = os.environ.get('LINX_GFRUN')
        runtime = os.environ.get('LINX_HOSTED_RUNTIME')
        if not gfrun or not runtime:
            return  # Object compilation still covers the complete RA pipeline.
        elf = self.output / 'predicate-roundtrip.elf'
        linker = os.environ.get('LINX_HOSTED_CXX', native.CXX)
        result = subprocess.run([linker, '--target=linx64v5-unknown-linux-musl',
                              '--sysroot', str(native.SYSROOT),
                              '-static', '-nostartfiles', str(obj),
                              *(str(Path(runtime) / name) for name in
                                ['adapter.o', 'group_worker.o', 'main_bridge.o']),
                              '-o', str(elf)], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)
        result = subprocess.run([gfrun, '-f', str(elf), '-s',
                                 'softcore.multiThreadNum=4'],
                                text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout, r'formal_End=1 formal_Abort=0 status=0')
