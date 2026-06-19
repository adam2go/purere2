"""Benchmark purere2 against stdlib re and the real RE2 (google-re2).

Honest framing: purere2 is a pure-Python NFA, so it is slower than the
C-backed engines on ordinary patterns - the point is to track our *own*
absolute numbers and find what to optimize, while re/re2 are the ceiling.
"""
import re
import statistics
import sys
import time

sys.path.insert(0, "src")
import purere2

try:
    import re2 as gre2
except ImportError:
    gre2 = None

random_text = None


def make_text():
    import random
    rng = random.Random(0)
    words = ["alpha", "bravo", "charlie", "x42", "user@host.com", "2026-06-19",
             "foo_bar", "9", "", "the", "quick"]
    return " ".join(rng.choice(words) for _ in range(20000))   # ~120 KB


WORKLOADS = [
    ("findall \\w+", r"\w+", "findall"),
    ("findall \\d+", r"\d+", "findall"),
    ("email captures", r"(\w+)@(\w+)\.(\w+)", "findall"),
    ("date search", r"\d{4}-\d\d-\d\d", "search"),
    ("class+quant", r"[a-z_]+[0-9]*", "findall"),
    ("alternation", r"alpha|bravo|charlie|delta", "findall"),
]


def t(fn, runs=5):
    xs = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        xs.append(time.perf_counter() - t0)
    return statistics.median(xs) * 1000


def main():
    text = make_text()
    print("corpus: %.0f KB\n" % (len(text) / 1024))
    print("%-22s %12s %12s %12s" % ("workload", "purere2", "re (C)", "re2 (C)"))
    for name, pat, op in WORKLOADS:
        pp = purere2.compile(pat)
        rp = re.compile(pat)
        gp = gre2.compile(pat) if gre2 else None

        def run(p):
            return (lambda: list(p.finditer(text))) if op == "findall" \
                else (lambda: p.search(text))

        pm = t(run(pp))
        rm = t(run(rp))
        gm = t(run(gp)) if gp else float("nan")
        print("%-22s %10.1f ms %10.1f ms %10.1f ms  (%.0fx re)"
              % (name, pm, rm, gm, pm / rm if rm else 0))


if __name__ == "__main__":
    main()
