"""Small, fail-closed scalar/CFG reader for the issue 323 optimized IR fixtures.

Evaluate PE-dependent branch predicates for PE0..3, then inspect all reachable
paths. Unrelated branches are explored both ways; unsupported PE-dependent
predicates fail instead of silently weakening the guard check.
"""
import re

VALUE = r'%[-\w.$]+|true|false|-?\d+'


def functions(ir):
    return dict(re.findall(
        r'^define [^\n]*@([\w.]+)\([^\n]*\)[^\n]*\{\n(.*?)^}',
        ir, re.M | re.S))


def tlsu_count(text, operation):
    # Old alias and current canonical printer spellings encode the same bundle.
    return len(re.findall(r'\bBSTART\.(?:TLSU\s+' + operation +
                          r'\b|' + operation + r'\b)', text))


def check_paths(body, pe, rows, m, runtime_rows=None):
    definitions = dict(re.findall(r'^\s*(%[-\w.$]+) = (.*)$', body, re.M))
    blocks = {'entry': []}
    block = 'entry'
    for line in body.splitlines():
        label = re.match(r'^([-\w.$]+):', line)
        if label:
            block = label[1]
            blocks.setdefault(block, [])
        elif line.strip():
            blocks[block].append(line.strip())
    entry = next(iter(blocks))
    if not blocks[entry]:
        entry = next(k for k, v in blocks.items() if v)
    cache = {'%groupRows': runtime_rows}

    def value(token):
        if token == 'true':
            return 1
        if token == 'false':
            return 0
        if not token.startswith('%'):
            return int(token)
        if token in cache:
            return cache[token]
        expression = definitions.get(token, '')
        result = None
        if re.search(r'@llvm\.linx\.get\.thread\.(?:id|idx)\(', expression):
            result = pe
        elif re.search(r'@llvm\.linx\.ssrget\(i\d+ 38\)', expression):
            result = pe
        else:
            binary = re.match(
                r'(add|sub|mul|shl|lshr|ashr|and|or|xor) (?:[a-z]+ )*i(\d+) (' +
                VALUE + r'), (' + VALUE + r')', expression)
            compare = re.match(r'icmp (\w+) i(\d+) (' + VALUE +
                               r'), (' + VALUE + r')', expression)
            cast = re.match(r'(zext|sext|trunc) i(\d+) (' + VALUE +
                            r') to i(\d+)', expression)
            select = re.match(r'select i1 (' + VALUE + r'), i\d+ (' +
                              VALUE + r'), i\d+ (' + VALUE + r')', expression)
            intrinsic = re.search(r'@llvm\.(umin|umax|usub\.sat)\.i(\d+)'
                                  r'\(i\d+ (' + VALUE + r'), i\d+ (' +
                                  VALUE + r')\)', expression)
            if binary or compare or intrinsic:
                match = binary or compare or intrinsic
                op, bits, left, right = match.groups()
                bits = int(bits)
                left, right = value(left), value(right)
                if left is not None and right is not None:
                    mask = (1 << bits) - 1
                    left, right = left & mask, right & mask
                    signed = lambda x: x - (1 << bits) if x >> (bits - 1) else x
                    operations = {
                        'add': lambda: left + right, 'sub': lambda: left - right,
                        'mul': lambda: left * right, 'shl': lambda: left << right,
                        'lshr': lambda: left >> right,
                        'ashr': lambda: signed(left) >> right,
                        'and': lambda: left & right, 'or': lambda: left | right,
                        'xor': lambda: left ^ right,
                        'eq': lambda: left == right, 'ne': lambda: left != right,
                        'ult': lambda: left < right, 'ule': lambda: left <= right,
                        'ugt': lambda: left > right, 'uge': lambda: left >= right,
                        'slt': lambda: signed(left) < signed(right),
                        'sle': lambda: signed(left) <= signed(right),
                        'sgt': lambda: signed(left) > signed(right),
                        'sge': lambda: signed(left) >= signed(right),
                        'umin': lambda: min(left, right),
                        'umax': lambda: max(left, right),
                        'usub.sat': lambda: max(0, left - right)}
                    if op not in operations:
                        raise AssertionError('unsupported scalar operation: ' + expression)
                    result = int(operations[op]()) & mask
            elif cast:
                op, bits, operand, target = cast.groups()
                result = value(operand)
                if result is not None:
                    result &= (1 << int(bits)) - 1
                    if op == 'sext' and result >> (int(bits) - 1):
                        result -= 1 << int(bits)
                    result &= (1 << int(target)) - 1
            elif select:
                condition = value(select[1])
                if condition is not None:
                    result = value(select[2] if condition else select[3])
        cache[token] = result
        return result

    def depends_on_pe(token, seen=None):
        seen = set() if seen is None else seen
        if token in seen:
            return False
        seen.add(token)
        expression = definitions.get(token, '')
        return bool(re.search(r'@llvm\.linx\.(get\.thread\.|ssrget)', expression)
                    or token == '%groupRows' or any(
                        depends_on_pe(v, seen) for v in re.findall(r'%[-\w.$]+', expression)))

    expected_store = int(pe * m < rows)
    pending = [(entry, 0, 0)]
    visited = set()
    completed = 0
    while pending:
        block, producers, stores = pending.pop()
        state = block, producers, stores
        if state in visited:
            continue
        visited.add(state)
        assert len(visited) < 1000, 'unexpected CFG cycle'
        for line in blocks[block]:
            if 'BSTART.TIMG2COL' in line:
                assert 'mask=1111, last, ->' in line, 'collective mask changed'
                producers += 1
                assert producers == 1, 'multiple producers on a path'
            elif (re.search(r'@llvm\.linx\.blk\.t(?:store|load)', line)
                  or re.search(r'\b(?:store|call)\b.*<\d+ x ', line)
                  or 'BSTART.TLSU' in line or 'BSTART.TSTORE' in line
                  or 'BSTART.TLOAD' in line):
                assert expected_store, f'PE{pe} consumes an empty shard: {line}'
                assert producers == 1, 'consumer precedes producer'
                # These fixtures allow only the explicit inlined TLSU store.
                assert tlsu_count(line, 'TSTORE') == 1, 'Tile spill/reload or call: ' + line
                stores += 1
                assert stores == 1, 'multiple stores on a path'
            if '@llvm.trap(' in line or line == 'unreachable':
                break
            branch = re.match(r'br i1 (' + VALUE + r'), label %([-\w.$]+), '
                              r'label %([-\w.$]+)', line)
            if branch:
                condition = value(branch[1])
                if condition is None:
                    assert not depends_on_pe(branch[1]), 'unsupported PE guard: ' + line
                    targets = branch.group(2, 3)
                else:
                    targets = [branch[2] if condition else branch[3]]
                pending.extend((target, producers, stores) for target in targets)
                break
            jump = re.match(r'br label %([-\w.$]+)', line)
            if jump:
                pending.append((jump[1], producers, stores))
                break
            if line.startswith('ret '):
                assert producers == 1, f'PE{pe} skips collective producer'
                assert stores == expected_store, f'PE{pe}: {stores} stores, expected {expected_store}'
                completed += 1
    assert completed, f'PE{pe}: no checked return path'
