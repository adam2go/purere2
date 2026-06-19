"""Differential fuzz: purere2 vs the real RE2 (google-re2).

Generates random RE2 patterns over a tiny alphabet and random inputs, runs
both engines, and reports any disagreement on match span or captures. The
real RE2 is the oracle - this is the same methodology purefzf used against the
fzf binary.
"""
import random
import sys

sys.path.insert(0, "src")
import purere2
import re2 as google  # google-re2

ALPHA = "abc"


def gen_atom(rng, depth):
    r = rng.random()
    if depth > 3 or r < 0.45:
        return rng.choice(ALPHA)
    if r < 0.55:
        return "."
    if r < 0.68:
        cls = "".join(rng.sample(ALPHA, rng.randint(1, 3)))
        neg = "^" if rng.random() < 0.3 else ""
        return "[%s%s]" % (neg, cls)
    if r < 0.78:
        return "(" + gen_alt(rng, depth + 1) + ")"
    if r < 0.86:
        return "(?:" + gen_alt(rng, depth + 1) + ")"
    if r < 0.93:
        return rng.choice([r"\d", r"\w", r"\s", r"\b"])
    return rng.choice(["^", "$"])


def gen_rep(rng, depth):
    a = gen_atom(rng, depth)
    if a in ("^", "$") or rng.random() < 0.4:
        return a
    q = rng.choice(["*", "+", "?", "{1,3}", "{2}", "{0,2}"])
    ng = "?" if rng.random() < 0.3 else ""
    return a + q + ng


def gen_concat(rng, depth):
    return "".join(gen_rep(rng, depth) for _ in range(rng.randint(1, 4)))


def gen_alt(rng, depth):
    parts = [gen_concat(rng, depth) for _ in range(rng.randint(1, 3))]
    return "|".join(parts)


def norm(m):
    if m is None:
        return None
    return (m.span(), m.groups())


def main():
    iters = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
    rng = random.Random(12345)
    mism = []
    skipped = 0
    tested = 0
    for _ in range(iters):
        pat = gen_alt(rng, 0)
        try:
            gp = google.compile(pat)        # oracle must accept it
        except Exception:
            skipped += 1
            continue
        try:
            pp = purere2.compile(pat)
        except purere2.RegexError:
            mism.append((pat, None, "purere2 rejected a pattern RE2 accepts"))
            continue
        for _ in range(6):
            text = "".join(rng.choice(ALPHA + "xy\n")
                           for _ in range(rng.randint(0, 8)))
            tested += 1
            try:
                a = norm(pp.search(text))
            except Exception as e:           # noqa: BLE001
                mism.append((pat, text, "purere2 crashed: %r" % e))
                continue
            b = norm(gp.search(text))
            if a != b:
                mism.append((pat, text, "ours=%r re2=%r" % (a, b)))
    print("patterns tested, %d match-checks, %d patterns skipped (RE2 rejected)"
          % (tested, skipped))
    print("MISMATCHES: %d" % len(mism))
    seen = set()
    for pat, text, msg in mism:
        key = msg.split("ours=")[0] if "ours=" in msg else msg
        sig = (pat.replace("a", "").replace("b", "").replace("c", "")[:12])
        if sig in seen and len(seen) > 40:
            continue
        seen.add(sig)
        if len([1 for _ in seen]) <= 40:
            print("  pat=%-22r text=%-12r %s" % (pat, text, msg))


if __name__ == "__main__":
    main()
