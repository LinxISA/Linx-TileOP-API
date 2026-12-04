#!/usr/bin/env python3
"""Run one pair-ABI image on eight functional cores and compare both payload halves."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

HERE = Path(__file__).resolve().parent
MASK = (1 << 64) - 1
CAP = 4


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def high(low):
    return (((low << 23) & MASK) | (low >> 41)) ^ 0xDEBC753BA9812347


def verify_pair_fields(disassembly):
    # A self-consistent MC encoder and printer can agree while swapping the
    # two destinations. Compare decoded *words* to the architectural fields.
    regs = {
        reg: idx
        for idx, reg in enumerate(
            ["zero", "sp"]
            + [f"a{i}" for i in range(8)]
            + ["ra"]
            + [f"s{i}" for i in range(9)]
            + [f"x{i}" for i in range(4)]
        )
    }
    regs["fp"] = regs["s0"]
    seen = set()
    pattern = (
        r"^\s*[0-9a-f]+:\s+([0-9a-f]{8}) ([0-9a-f]{8})\s+"
        r"hl\.(qpush\.inter\.rl|qpop\.inter\.aq)\s+\[(\w+)\],\s*"
        r"(?:->)?(\w+),\s*(\w+),\s*(?:->)?(\w+)"
    )
    for m in re.finditer(pattern, disassembly, re.M | re.I):
        first, second, op, base, a, b, c = m.groups()
        packed = int(second, 16) << 32 | int(first, 16)
        assert packed & 0xFFFF == 0x0A1F
        word = packed >> 16
        if op.lower().startswith("qpush"):
            lo, hi, dst = (regs[r] for r in (a, b, c))
            expected = 0x007D000E | 1 << 28 | 1 << 41 | lo << 36 | hi << 11
        else:
            dst, lo, hi = (regs[r] for r in (a, b, c))
            expected = 0x007D000E | 2 << 28 | 1 << 42 | lo << 11 | hi << 36
        expected |= regs[base] << 31 | dst << 23
        assert word == expected, (m[0], hex(word), hex(expected))
        seen.add(op.lower())
    assert seen == {"qpush.inter.rl", "qpop.inter.aq"}, seen


def run(tools, model, out):
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").unlink(missing_ok=True)
    obj, elf = out / "fifo.o", out / "fifo.elf"
    subprocess.run(
        [
            tools / "clang++",
            "--target=linx64v5-unknown-linux-musl",
            "-std=c++17",
            "-Xclang",
            "-target-feature",
            "-Xclang",
            "+gqm-pair",
            "-ffreestanding",
            "-nostdinc++",
            "-O2",
            "-fno-exceptions",
            "-fno-rtti",
            "-fno-vectorize",
            "-fno-slp-vectorize",
            "-I",
            HERE.parents[1] / "include",
            "-c",
            HERE / "kernel.cpp",
            "-o",
            obj,
        ],
        check=True,
    )
    subprocess.run(
        [tools / "ld.lld", "-T", HERE / "link.ld", obj, "-o", elf],
        check=True,
    )
    dis = subprocess.check_output(
        [tools / "llvm-objdump", "-dt", "--mattr=+gqm-pair", elf], text=True
    )
    (out / "fifo.dis").write_text(dis)
    for name in (
        "hl.qinit.inter",
        "hl.qrmncnt.inter",
        "hl.qpush.inter.rl",
        "hl.qpop.inter.aq",
    ):
        if name not in dis.lower():
            raise RuntimeError(f"missing {name}")
    verify_pair_fields(dis)
    if re.search(r"\bhl\.qmt\b", dis, re.I):
        raise RuntimeError("retired QMT in pair ABI ELF")
    symbols = {
        m[3]: (int(m[1], 16), int(m[2], 16))
        for m in re.finditer(
            r"^([0-9a-f]+)\s+g\s+O\s+\.\w+\s+([0-9a-f]+)\s+(qp_\w+)$", dis, re.M
        )
    }
    required = (
        "qp_done",
        "qp_report",
        "qp_consumed",
        "qp_queue",
        "qp_ack",
        "qp_start",
        "qp_proceed",
    )
    base = min(symbols[k][0] for k in required)
    limit = max(sum(symbols[k]) for k in required)
    expected = Counter(
        (lo, high(lo))
        for p in range(4)
        for i in range(6)
        for lo in [0xA500000000000000 | (p << 32) | i]
    )
    runs = []
    for first in (0, 4, 7):
        dump = out / f"first{first}.bin"
        dump.unlink(missing_ok=True)
        cmd = [
            str(model),
            "-f",
            str(elf),
            "--experimental-gqm-cores",
            "8",
            "--gqm-pair-abi",
            "--gqm-first-core",
            str(first),
            "--gqm-done-base",
            hex(symbols["qp_done"][0]),
            "--gqm-max-instructions",
            "1000000",
            "--dump-memory",
            f"{base:#x}:{limit - base}:{dump}",
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        log = p.stdout + p.stderr
        (out / f"first{first}.log").write_text(log)
        if p.returncode or "experimental_gqm_multi_core PASS" not in log:
            raise RuntimeError(f"first{first} failed; see {out}/first{first}.log")
        raw = dump.read_bytes()

        def words(name, n, offset=0):
            return struct.unpack_from(f"<{n}Q", raw, symbols[name][0] - base + offset)

        assert len(raw) == limit - base
        assert words("qp_done", 8) == tuple(0x47514D444F4E4500 | c for c in range(8))
        found = Counter()
        counts = []
        for c in range(8):
            identity, sp, n, code, free, empty_lo, empty_hi, done = words(
                "qp_report", 8, c * 64
            )
            assert (
                identity == c
                and done == 1
                and 0x20000000 + c * 0x100000 <= sp < 0x20100000 + c * 0x100000
            )
            if c == 0:
                assert (code, free, empty_lo, empty_hi) == (1, CAP, 0, 0)
            if c < 4:
                assert n == 6
            else:
                assert 0 < n <= 24
                counts.append(n)
                for j in range(n):
                    found[words("qp_consumed", 2, (c - 4) * 24 * 16 + j * 16)] += 1
        assert found == expected, (found - expected, expected - found)
        for name, capacity in [
            ("qp_queue", 4),
            ("qp_start", 4),
            ("qp_ack", 8),
            ("qp_proceed", 3),
        ]:
            assert words(name, 1, 64 + capacity * 16) == (0x94AC87364BFA529E,)
        runs.append(
            dict(
                first_core=first,
                consumed=counts,
                pairs=sum(found.values()),
                free_slots=CAP,
                dump_sha256=sha(dump),
                command=cmd,
            )
        )
        print(f"PASS first={first} {counts}: all 24 distinct low/high pairs")
    (out / "summary.json").write_text(
        json.dumps(
            dict(elf_sha256=sha(elf), gfrun_sha256=sha(model), runs=runs), indent=2
        )
        + "\n"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without Python -O")
    cli = argparse.ArgumentParser(description=__doc__)
    for param in ("--tool-bin", "--gfrun", "--output"):
        cli.add_argument(param, type=Path, required=True)
    args = cli.parse_args()
    run(args.tool_bin.resolve(), args.gfrun.resolve(), args.output.resolve())
