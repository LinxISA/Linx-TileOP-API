Method 1: in Makefile.common to specify COMPILER DIRECTORY(COMPILER_DIR) in your own environment

Method 2: invoke the make command with COMPILER_DIR in parameter e.g.:

`make TESTCASE=TAdd PLAT=linx COMPILER_DIR=/path-to-compiler-bin-dir`

## x86 plat
`make clean;make TESTCASE=TAdd PLAT=cpu`
`make clean;make TESTCASE=attention PLAT=cpu`

## arm plat
`make clean;make TESTCASE=TAdd PLAT=arm_sme`
`make clean;make TESTCASE=attention PLAT=arm_sme`
## linxISA plat
`make clean;make TESTCASE=TAdd PLAT=linx`
`make clean;make TESTCASE=attention PLAT=linx`

## build all cases

`make PLAT=linx build_all`

## output
- the elf will be in output dir/case_name

# compile py lib
- make clean;make TESTCASE=tileop_py PLAT=cpu PY_LIB=on

It will generate tileop_py.so in output/tileop_py

using golden cmp.py to compare python result with tileop_c result

- python3 golden_cmp/golden_cmp.py -i tadd(for example)

- for how to add new case, please ref to golden_cmp/README.md

# run case

## set qemu simulator binary
Method 1: change the `QEMU` variable in Makefile.common to the qemu-linx binary location

Method 2: pass the qemu-linx binary location through make command parameter e.g.:
`make TESTCASE=TAdd QEMU=path-to-qemu-linx-bin-exe`

## run a single case

`make TESTCASE=TAdd sim`

## run all cases
`make sim_all`

## Local TIMG2COL issue #323

Run eleven Local M16/M32 fixtures with candidate headers. Default O2/O3
checks evaluate PE predicates and control flow for all four PEs. Every PE must
execute the collective producer, and only nonempty shards can consume its
result. Coverage includes M32 params/words, a 33-row tail and runtime groupRows
(all 1..128 values in IR). The block-page examples are compiled directly.
The same control flow check must reject a wrong PE, a missing guard and a
producer moved inside the guard.

The separate zero-inline-threshold check covers TIMG2COL wrapper symbol
elimination only. At threshold zero, TSTORE can remain out of line and its ABI
can spill before the caller's guard. Use the default O2/O3 object checks to
check for native Tile spills and reloads in these fixtures.

```sh
LINX_CXX=/path/to/clang++ LINX_SYSROOT=/path/to/sysroot \
  python3 test/test_issue323_local_timg2col_inline.py -v
```

Set `LINX_MODEL_ROOT=/path/to/SuperScalarModel` as well to enable four-PE
execution of all eleven cases with independent NHWC goldens and trailing
canaries. The model must support the selected compiler's encoding and memory
dump interface. Compilation alone does not establish numerical correctness.
Use the Janus non-SIMT target; do not enable legacy SIMT. Compiler versions
that reject the existing error-path `printf` for missing Scalar shareability
must report that failure rather than disabling the check.



The harness prints the actual compiler version and the gate records its
resolved source SHA. The required gate uses development pin b19e8c0e184c.
For 0.59 release-pair validation, rerun with the 0.59 compiler and its sysroot,
the unmodified candidate headers, and a compatible model. The release pairing
and the existing error-path printf Scalar shareability failure are tracked in
[LLVM #164](https://github.com/LinxISA/llvm-project/issues/164).

Set LINX_TEST_OUTPUT_DIR to retain IR, objects, disassembly, commands,
stdout/stderr, exit codes and compiler version in a unique subdirectory per
run. Model runs retain their directory by default. Each case saves its source,
ELF, compiler version, golden.bin, result.bin when exported, and compile/model
commands and logs. Failure and timeout diagnostics report the artifact path.
Required CI uploads the directory on failure.
