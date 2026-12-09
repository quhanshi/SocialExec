"""Tests for answer parsers ensuring strict handling of ambiguous/malformed responses."""

from __future__ import annotations

from socialrsi.benchmarks.avalon import parse_avalon_bool
from socialrsi.benchmarks.simpletom import parse_mcq_ab
from socialrsi.benchmarks.tombench import parse_tombench_choice


def test_simpletom_parser_cases():
    assert parse_mcq_ab("(A)")[0:2] == ("A", "ok")
    assert parse_mcq_ab("Therefore, the answer is: **(B)**")[0:2] == ("B", "ok")
    assert parse_mcq_ab("Reasoning...\nThe answer is: (A)")[0:2] == ("A", "ok")
    assert parse_mcq_ab("B")[0:2] == ("B", "ok")
    assert parse_mcq_ab("")[0:2] == (None, "empty")
    assert parse_mcq_ab("   ")[0:2] == (None, "empty")
    assert parse_mcq_ab("Both (A) and (B) could happen in theory.")[0:2] == (None, "ambiguous")
    assert parse_mcq_ab("I cannot decide without more context.")[0:2] == (None, "unparseable")


def test_avalon_parser_cases():
    assert parse_avalon_bool("Analysis...\nANSWER: Yes")[0:2] == ("Yes", "ok")
    assert parse_avalon_bool("Analysis...\nANSWER: False")[0:2] == ("No", "ok")
    # Echoed instruction followed by actual answer
    echoed = "End with a line: 'ANSWER: Yes' or 'ANSWER: No'.\nLet's reason.\nANSWER: No"
    assert parse_avalon_bool(echoed)[0:2] == ("No", "ok")
    # Tail restatement fallback
    assert parse_avalon_bool("Therefore, the statement is false.")[0:2] == ("No", "ok")
    assert parse_avalon_bool("Yes")[0:2] == ("Yes", "ok")
    assert parse_avalon_bool("")[0:2] == (None, "empty")
    assert parse_avalon_bool("Truncated reasoning without conclusion...")[0:2] == (None, "unparseable")


def test_tombench_parser_cases():
    assert parse_tombench_choice("[[C]]", ("A", "B", "C", "D"))[0:2] == ("C", "ok")
    assert parse_tombench_choice("Step by step... therefore [[B]]", ("A", "B", "C", "D"))[0:2] == ("B", "ok")
    assert parse_tombench_choice("[A]", ("A", "B"))[0:2] == ("A", "ok")
    assert parse_tombench_choice("[[D]]", ("A", "B"))[0:2] == (None, "unparseable")
    assert parse_tombench_choice("No idea", ("A", "B", "C", "D"))[0:2] == (None, "unparseable")
    assert parse_tombench_choice(None, ("A", "B", "C", "D"))[0:2] == (None, "empty")
