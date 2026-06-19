"""Pike VM: a priority-ordered Thompson NFA simulation with submatches.

Runs in O(len(text) * len(program)) time and never backtracks, so no pattern
can trigger catastrophic blowup - that linear-time guarantee is the whole
point. Submatch semantics are leftmost-first (Perl / Python re / RE2 default):
the highest-priority thread to reach Match wins, and reaching Match cuts every
lower-priority thread still alive in the same step.
"""
from __future__ import annotations

_WORD = set(range(0x30, 0x3A)) | set(range(0x41, 0x5B)) | {0x5F} \
    | set(range(0x61, 0x7B))


def _is_word(text, i, n):
    return 0 <= i < n and ord(text[i]) in _WORD


def _assert_ok(kind, ml, text, pos, n):
    if kind == "^":
        return pos == 0 or (ml and text[pos - 1] == "\n")
    if kind == "$":
        return pos == n or (ml and text[pos] == "\n")
    if kind == "\\A":
        return pos == 0
    if kind == "\\z":
        return pos == n
    if kind == "\\Z":
        return pos == n or (pos == n - 1 and text[pos] == "\n")
    if kind == "\\b":
        return _is_word(text, pos - 1, n) != _is_word(text, pos, n)
    if kind == "\\B":
        return _is_word(text, pos - 1, n) == _is_word(text, pos, n)
    return False


def _in_ranges(cp, ranges):
    lo, hi = 0, len(ranges) - 1
    while lo <= hi:                 # binary search over disjoint sorted ranges
        mid = (lo + hi) >> 1
        a, b = ranges[mid]
        if cp < a:
            hi = mid - 1
        elif cp > b:
            lo = mid + 1
        else:
            return True
    return False


class Program:
    __slots__ = ("prog", "nslots")

    def __init__(self, prog, nslots):
        self.prog = prog
        self.nslots = nslots

    def _add(self, thlist, seen, pc, saved, pos, text, n):
        """Iterative epsilon-closure that preserves priority (DFS preorder)."""
        prog = self.prog
        stack = [(pc, saved)]
        while stack:
            pc, saved = stack.pop()
            if pc in seen:
                continue
            seen.add(pc)
            op = prog[pc]
            k = op[0]
            if k == "jmp":
                stack.append((op[1], saved))
            elif k == "split":
                # push y then x so x (higher priority) is popped/processed first
                stack.append((op[2], saved))
                stack.append((op[1], saved))
            elif k == "save":
                s2 = saved[:]
                s2[op[1]] = pos
                stack.append((pc + 1, s2))
            elif k == "assert":
                if _assert_ok(op[1], op[2], text, pos, n):
                    stack.append((pc + 1, saved))
            else:
                # consuming instruction or match: a real thread
                thlist.append((pc, saved))

    def search(self, text, start=0, anchored=False):
        """Leftmost match at position >= start. Returns capture slots or None."""
        prog = self.prog
        n = len(text)
        nslots = self.nslots
        clist = []
        seen = set()
        matched = None
        pos = start
        while pos <= n:
            # Seed a fresh start thread at this position (lowest priority, so
            # carried-over threads that began further left keep priority). An
            # unanchored search seeds at every position until it matches; an
            # anchored search seeds only at `start`.
            if matched is None and (not anchored or pos == start):
                self._add(clist, seen, 0, [None] * nslots, pos, text, n)
            if not clist:
                if matched is not None or anchored:
                    break            # no way to find a (better) match
                pos += 1             # keep scanning later start positions
                seen = set()
                continue
            cp = ord(text[pos]) if pos < n else -1
            nlist = []
            nseen = set()
            for pc, saved in clist:
                k = prog[pc][0]
                if k == "char":
                    if cp == prog[pc][1]:
                        self._add(nlist, nseen, pc + 1, saved, pos + 1, text, n)
                elif k == "set":
                    if cp >= 0 and _in_ranges(cp, prog[pc][1]):
                        self._add(nlist, nseen, pc + 1, saved, pos + 1, text, n)
                elif k == "any":
                    if cp >= 0 and (prog[pc][1] or cp != 0x0A):
                        self._add(nlist, nseen, pc + 1, saved, pos + 1, text, n)
                elif k == "match":
                    matched = saved
                    break            # cut every lower-priority thread this step
            pos += 1
            clist = nlist
            seen = nseen
        return matched
