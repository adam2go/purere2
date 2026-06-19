"""Unit tests for the re-compatible surface."""
import purere2
import pytest


def test_search_match_fullmatch():
    assert purere2.search(r"bc", "abcd").span() == (1, 3)
    assert purere2.match(r"abc", "abcdef").group(0) == "abc"
    assert purere2.match(r"bc", "abc") is None
    assert purere2.fullmatch(r"a.c", "abc").group(0) == "abc"
    assert purere2.fullmatch(r"a.c", "abcd") is None
    assert purere2.fullmatch(r"a|ab", "ab").group(0) == "ab"  # not just 'a'


def test_groups_named_span():
    m = purere2.search(r"(\w+)@(\w+)\.(\w+)", "see a@b.co here")
    assert m.groups() == ("a", "b", "co")
    assert m.group(0) == "a@b.co"
    assert m.span(2) == (6, 7)
    m2 = purere2.search(r"(?P<user>\w+)@(?P<host>\w+)", "x@y")
    assert m2.groupdict() == {"user": "x", "host": "y"}
    assert m2.group("host") == "y"


def test_quantifiers_and_laziness():
    assert purere2.search(r"a+", "aaaa").group(0) == "aaaa"
    assert purere2.search(r"a+?", "aaaa").group(0) == "a"
    assert purere2.search(r"a{2,3}", "aaaa").group(0) == "aaa"
    assert purere2.search(r"<.*>", "<a><b>").group(0) == "<a><b>"
    assert purere2.search(r"<.*?>", "<a><b>").group(0) == "<a>"
    assert purere2.search(r"colou?r", "color").group(0) == "color"


def test_classes_and_escapes():
    assert purere2.findall(r"[a-f0-9]+", "x ab12 9z") == ["ab12", "9"]
    assert purere2.search(r"[^0-9]+", "12abc34").group(0) == "abc"
    assert purere2.findall(r"\d+", "a1b22c") == ["1", "22"]
    assert purere2.search(r"[[:alpha:]]+", "12foo34").group(0) == "foo"
    assert purere2.search(r"\bword\b", "a word here").span() == (2, 6)


def test_anchors_multiline_dotall():
    assert purere2.search(r"^\d+$", "12345").group(0) == "12345"
    assert purere2.findall(r"^\w+", "ab\ncd\nef", purere2.M) == ["ab", "cd", "ef"]
    assert purere2.search(r"a.b", "a\nb") is None
    assert purere2.search(r"a.b", "a\nb", purere2.S).group(0) == "a\nb"


def test_ignorecase():
    assert purere2.search(r"(?i)hello", "say HELLO").group(0) == "HELLO"
    assert purere2.search(r"hello", "HELLO", purere2.I).group(0) == "HELLO"
    assert purere2.search(r"[a-z]+", "ABC", purere2.I).group(0) == "ABC"


def test_findall_sub_split():
    assert purere2.sub(r"\d+", "#", "a1b22c333") == "a#b#c#"
    assert purere2.sub(r"(\w)(\w)", r"\2\1", "abcd") == "badc"
    assert purere2.subn(r"a", "x", "banana") == ("bxnxnx", 3)
    assert purere2.split(r"\s*,\s*", "a, b ,c") == ["a", "b", "c"]
    assert purere2.sub(r"\d+", lambda m: str(int(m.group()) * 2), "1 2 3") == "2 4 6"


def test_finditer_no_overlap_and_empty():
    assert [m.group() for m in purere2.finditer(r"\d+", "a1b22")] == ["1", "22"]
    # empty matches must not stall
    assert purere2.findall(r"a*", "baac") == ["", "aa", "", ""]


def test_rejects_backreferences():
    with pytest.raises(purere2.RegexError):
        purere2.compile(r"(a)\1")    # RE2 has no backreferences, by design


def test_escape():
    pat = purere2.escape("a.b*c")
    assert purere2.fullmatch(pat, "a.b*c").group(0) == "a.b*c"
