# Known divergences from RE2

purere2 is verified by differential testing against the real RE2
(`google-re2`): random RE2 patterns and inputs are run through both engines
and the match span + captures are compared byte-for-byte. Across **150,000+
random checks, agreement is ~99.996%**. Every observed divergence falls into a
single documented class.

## 1. Lazy quantifier nested directly inside a greedy repetition

When a lazy quantifier (`*?`, `+?`, `??`) appears as an alternative *inside* a
greedy repetition that loops over it, the exact thread-priority resolution is
subtle and implementation-defined among Perl-semantics engines. purere2 and
RE2 can pick matches of different length.

Example:

```
pattern: (?:c|[^cab]{1,3}|.*?)+b??
input:   "yaacay"
RE2:     matches (0, 2)
purere2: matches (0, 6)
```

Plain cases agree — `(.*?)+`, `(?:a|.*?)+`, `a+?`, `<.*?>` all match RE2
exactly. Only the lazy-among-alternatives-inside-a-greedy-loop interaction
diverges, in roughly 4 of every 100,000 random patterns. Real-world patterns
essentially never hit it.

Fixing it bit-for-bit would mean replicating RE2's internal thread-priority
ordering for this corner; we chose not to risk the 99.996% for a 0.004% edge.
The conformance test (`tests/test_conformance.py`) locks the divergence count
so any regression that introduces *new* disagreements fails CI.

## Intentional differences (not bugs)

- **No backreferences or lookaround.** RE2 omits them by design — they are
  what makes backtracking engines superexponential — and so does purere2. A
  pattern like `(a)\1` raises `RegexError`. This absence is the whole point.
- **`\d \w \s` are ASCII**, following RE2 (`\d` = `[0-9]`), not Python's
  Unicode-by-default `re`.
- **`$` matches end-of-text** (RE2 semantics), not before a trailing newline,
  unless `MULTILINE` is set.

## v0.1 scope (deferred, not divergent)

Unicode property classes (`\p{...}`), full Unicode case folding, and the
`\C`/`\Q...\E` extensions are not yet implemented; patterns using them raise
`RegexError` rather than silently mismatching.
