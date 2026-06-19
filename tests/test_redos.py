"""The reason purere2 exists: linear time, no catastrophic backtracking.

Every pattern here makes Python's stdlib `re` take superlinear (often
exponential) time. purere2 must answer each in well under a second, proving
the linear-time guarantee that makes it safe for untrusted/LLM-generated
patterns.
"""
import time

import purere2
import pytest

EVIL = [
    (r"(a+)+$", "a" * 40 + "!"),
    (r"(a*)*$", "a" * 40 + "!"),
    (r"(a|a)*$", "a" * 40 + "!"),
    (r"(.*a){25}$", "a" * 30 + "!"),
    (r"(a+)+(b+)+$", "a" * 25 + "b" * 25 + "!"),
    (r"(x+x+)+y", "x" * 40),
    (r"(\w+\s?)*$", "word " * 30 + "!"),
]


@pytest.mark.parametrize("pat,text", EVIL)
def test_no_catastrophic_backtracking(pat, text):
    prog = purere2.compile(pat)
    t0 = time.perf_counter()
    prog.search(text)            # answer (match or None) doesn't matter; speed does
    dt = time.perf_counter() - t0
    assert dt < 0.5, "%r took %.3fs - not linear" % (pat, dt)


def test_scales_linearly():
    # doubling input length must not explode the runtime
    pat = purere2.compile(r"(a+)+$")

    def t(n):
        s = "a" * n + "!"
        t0 = time.perf_counter()
        pat.search(s)
        return time.perf_counter() - t0

    t(200)                       # warm
    small = min(t(200) for _ in range(3))
    big = min(t(2000) for _ in range(3))   # 10x input
    assert big < max(small, 1e-4) * 60     # ~linear, generous noise margin
