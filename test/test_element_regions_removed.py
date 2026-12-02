#!/usr/bin/env python3
"""Retired views fail without weakening independent Tile storage APIs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class RemovedElementRegionsTest(unittest.TestCase):
    def test_storage_remains_and_view_calls_are_rejected(self):
        compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("c++")
        source = r"""
#include <common/pto_tile.hpp>
#include <common/pto_tile_region.hpp>
#include <common/pto_tileop_api_revision.hpp>
#ifdef PTO_TILEOP_API_HAS_TYPED_ELEMENT_VIEWS
#error retired capability
#endif
#ifdef PTO_TILEOP_API_HAS_ELEMENT_VIEW_METADATA
#error retired capability
#endif
#ifdef PTO_TILEOP_API_HAS_NORM_U32_ELEMENT_VIEW_V2
#error retired capability
#endif
using Tile = pto::ElementTile<unsigned,32>;
static_assert(Tile::Numel == 32);
template<class T> concept HasView = requires(T &t) { pto::TPARTELEMENT(t); };
static_assert(!HasView<Tile>);
void old(Tile &t) { pto::TPARTELEMENT(t); }
"""
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"retired.cpp"
            path.write_text(source)
            cmd = [compiler,"-std=c++20","-D__linx","-include",
                   str(ROOT/"test/linx_host_type_shim.hpp"),"-I",
                   str(ROOT/"include"),"-fsyntax-only",str(path)]
            result = subprocess.run(cmd,text=True,capture_output=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn("deleted",result.stderr)
            path.write_text(source.replace("void old(Tile &t) { pto::TPARTELEMENT(t); }", ""))
            result = subprocess.run(cmd,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)

if __name__ == "__main__":
    unittest.main()
