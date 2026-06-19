"""Integer opcodes for the NFA program (faster dispatch than string tags).

Layout matters: the consuming/terminal ops (CHAR/SET/ANY/MATCH) are all < SPLIT
and the epsilon ops (SPLIT/JMP/SAVE/ASSERT) are all >= SPLIT, so the VM's
epsilon-closure can group them with a single `k >= SPLIT` test.
"""
CHAR = 0      # (CHAR, cp)
SET = 1       # (SET, ranges, fset_or_None)
ANY = 2       # (ANY, dotall)
MATCH = 3     # (MATCH,)
SPLIT = 4     # (SPLIT, x, y)   x has priority
JMP = 5       # (JMP, x)
SAVE = 6      # (SAVE, slot)
ASSERT = 7    # (ASSERT, kind, multiline)
