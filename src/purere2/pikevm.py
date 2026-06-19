"""Pike VM: a priority-ordered Thompson NFA simulation with submatches.

Runs in O(len(text) * len(program)) time and never backtracks, so no pattern
can trigger catastrophic blowup - that linear-time guarantee is the whole
point. Submatch semantics are leftmost-first (Perl / Python re / RE2 default):
the highest-priority thread to reach Match wins, and reaching Match cuts every
lower-priority thread still alive in the same step.

Performance: integer opcodes, a generation-stamped sparse set for per-step
thread dedup (no set allocation/hashing on the hot path), and an O(1)
frozenset fast path for small character classes.
"""
from __future__ import annotations

from ._ops import ANY, ASSERT, CHAR, JMP, MATCH, SAVE, SET, SPLIT

_WORD = frozenset(range(0x30, 0x3A)) | frozenset(range(0x41, 0x5B)) \
    | {0x5F} | frozenset(range(0x61, 0x7B))


def _is_word(text, i, n):
    return 0 <= i < n and ord(text[i]) in _WORD


def _assert_ok(kind, ml, text, pos, n):
    if kind == "^":
        return pos == 0 or (ml and text[pos - 1] == "\n")
    if kind == "$":
        return pos == n or (ml and text[pos] == "\n")
    if kind == "\\b":
        return _is_word(text, pos - 1, n) != _is_word(text, pos, n)
    if kind == "\\B":
        return _is_word(text, pos - 1, n) == _is_word(text, pos, n)
    if kind == "\\A":
        return pos == 0
    if kind == "\\z":
        return pos == n
    if kind == "\\Z":
        return pos == n or (pos == n - 1 and text[pos] == "\n")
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
    __slots__ = ("prog", "nslots", "_stamp", "_g", "_first",
                 "_has_asserts", "_dfa", "_start_state")

    def __init__(self, prog, nslots):
        self.prog = prog
        self.nslots = nslots
        self._stamp = [0] * len(prog)   # per-pc generation stamp (sparse set)
        self._g = 0                     # monotonically increasing generation
        self._first = self._compute_first()
        self._has_asserts = any(op[0] == ASSERT for op in prog)
        # Lazy-DFA state, used only when there are no assertions and no capture
        # groups: the regex is then a plain recognizer whose per-character step
        # (an ordered set of program counters -> next ordered set) is a pure
        # function we can memoize, turning each character into a dict lookup.
        self._dfa = {}
        self._start_state = None        # built on first DFA use

    def _compute_first(self):
        """The codepoints a match must begin with, or None if it can't be used
        (the regex is nullable, or its first consumed atom is `.`/a huge or
        negated class). Lets an unanchored search skip non-viable start
        positions instead of seeding a doomed thread at each one. Assertions
        are passed through - they are re-checked when the thread is seeded."""
        prog = self.prog
        seen = [False] * len(prog)
        stack = [0]
        cps = set()
        while stack:
            pc = stack.pop()
            if seen[pc]:
                continue
            seen[pc] = True
            op = prog[pc]
            k = op[0]
            if k == CHAR:
                cps.add(op[1])
            elif k == SET:
                if op[2] is None:
                    return None         # big/negated class: can't enumerate
                cps |= op[2]
            elif k == ANY or k == MATCH:
                return None             # matches anything / nullable
            elif k == SPLIT:
                stack.append(op[1])
                stack.append(op[2])
            elif k == JMP:
                stack.append(op[1])
            else:                       # SAVE or ASSERT: pass through
                stack.append(pc + 1)
        return frozenset(cps) if cps else None

    def _add(self, thlist, gen, pc, saved, pos, text, n):
        """Iterative epsilon-closure that preserves priority (DFS preorder).

        Linear epsilons (jmp/save/assert and a split's first branch) are
        followed inline; only a split's deferred second branch is pushed, so
        the stack stays tiny.
        """
        prog = self.prog
        stamp = self._stamp
        stack = [(pc, saved)]
        push = stack.append
        pop = stack.pop
        while stack:
            pc, saved = pop()
            while True:
                if stamp[pc] == gen:
                    break
                stamp[pc] = gen
                op = prog[pc]
                k = op[0]
                if k < SPLIT:          # CHAR/SET/ANY/MATCH: a real thread
                    thlist.append((pc, saved))
                    break
                if k == SPLIT:
                    push((op[2], saved))   # defer y; continue x inline (priority)
                    pc = op[1]
                elif k == JMP:
                    pc = op[1]
                elif k == SAVE:
                    saved = saved[:]
                    saved[op[1]] = pos
                    pc += 1
                else:                  # ASSERT
                    if _assert_ok(op[1], op[2], text, pos, n):
                        pc += 1
                    else:
                        break          # failed assertion: dead end

    def search(self, text, start=0, anchored=False):
        """Leftmost match at position >= start. Returns capture slots or None.

        Routes a plain recognizer (no assertions, no capture groups) through
        the lazy DFA; everything else uses the Pike VM, which alone tracks
        submatches and evaluates position-dependent assertions.
        """
        if self._has_asserts:
            return self._search_nfa(text, start, anchored)
        if self.nslots == 2:
            return self._search_dfa(text, start, anchored)
        # Capture groups, no assertions: locate the match fast with the DFA
        # (which skips non-matching regions cheaply), then run the Pike VM
        # anchored at that start to extract the captures over the short span.
        span = self._search_dfa(text, start, anchored)
        if span is None:
            return None
        return self._search_nfa(text, span[0], anchored=True)

    # --- lazy DFA (no captures, no assertions) --------------------------

    def _closure_ordered(self, seeds):
        """Epsilon-closure of `seeds` as an ordered tuple of consuming pcs
        (priority preserved), plus whether MATCH is reachable. Reaching MATCH
        cuts every lower-priority branch, exactly like the Pike VM."""
        prog = self.prog
        out = []
        seen = set()
        seen_add = seen.add
        st = list(seeds)
        st.reverse()
        while st:
            pc = st.pop()
            while True:
                if pc in seen:
                    break
                seen_add(pc)
                k = prog[pc][0]
                if k < SPLIT:
                    if k == MATCH:
                        return tuple(out), True
                    out.append(pc)
                    break
                if k == SPLIT:
                    st.append(prog[pc][2])
                    pc = prog[pc][1]
                elif k == JMP:
                    pc = prog[pc][1]
                else:                   # SAVE (no assertions on this path)
                    pc += 1
        return tuple(out), False

    def _step_dfa(self, state, cp):
        prog = self.prog
        seeds = []
        ap = seeds.append
        for pc in state:
            op = prog[pc]
            k = op[0]
            if k == CHAR:
                if cp == op[1]:
                    ap(pc + 1)
            elif k == SET:
                fset = op[2]
                if (cp in fset) if fset is not None else _in_ranges(cp, op[1]):
                    ap(pc + 1)
            else:                       # ANY
                if op[1] or cp != 0x0A:
                    ap(pc + 1)
        return self._closure_ordered(seeds)

    def _match_dfa(self, text, s, n):
        """End of the leftmost-first match anchored at s, or -1."""
        cache = self._dfa
        state, m = self._start_state
        best = s if m else -1
        pos = s
        while state and pos < n:
            cp = ord(text[pos])
            key = (state, cp)
            nxt = cache.get(key)
            if nxt is None:
                nxt = self._step_dfa(state, cp)
                cache[key] = nxt
            state, m = nxt
            pos += 1
            if m:
                best = pos
        return best

    def _search_dfa(self, text, start, anchored):
        n = len(text)
        if self._start_state is None:
            self._start_state = self._closure_ordered((0,))
        first = self._first
        if anchored:
            end = self._match_dfa(text, start, n)
            return [start, end] if end >= 0 else None
        pos = start
        while pos <= n:
            if first is not None:
                while pos < n and ord(text[pos]) not in first:
                    pos += 1
            end = self._match_dfa(text, pos, n)
            if end >= 0:
                return [pos, end]
            pos += 1
        return None

    def _search_nfa(self, text, start=0, anchored=False):
        """Pike VM: linear-time submatch search with assertion support."""
        prog = self.prog
        n = len(text)
        nslots = self.nslots
        add = self._add
        first = self._first if not anchored else None
        clist = []
        self._g += 1
        cur_gen = self._g
        matched = None
        pos = start
        while pos <= n:
            # When no match is in progress, skip straight to the next position
            # whose character can begin a match (required-first-char prefilter).
            if not clist and first is not None and matched is None:
                while pos < n and ord(text[pos]) not in first:
                    pos += 1
            if matched is None and (not anchored or pos == start) and (
                    first is None or pos >= n or ord(text[pos]) in first
                    or pos == start):
                add(clist, cur_gen, 0, [None] * nslots, pos, text, n)
            if not clist:
                if matched is not None or anchored:
                    break
                pos += 1
                self._g += 1
                cur_gen = self._g
                continue
            cp = ord(text[pos]) if pos < n else -1
            self._g += 1
            nxt_gen = self._g
            nlist = []
            for pc, saved in clist:
                op = prog[pc]
                k = op[0]
                if k == CHAR:
                    if cp == op[1]:
                        add(nlist, nxt_gen, pc + 1, saved, pos + 1, text, n)
                elif k == SET:
                    if cp >= 0:
                        fset = op[2]
                        if (cp in fset) if fset is not None \
                                else _in_ranges(cp, op[1]):
                            add(nlist, nxt_gen, pc + 1, saved, pos + 1, text, n)
                elif k == ANY:
                    if cp >= 0 and (op[1] or cp != 0x0A):
                        add(nlist, nxt_gen, pc + 1, saved, pos + 1, text, n)
                elif k == MATCH:
                    matched = saved
                    break              # cut every lower-priority thread this step
            pos += 1
            clist = nlist
            cur_gen = nxt_gen
        return matched
