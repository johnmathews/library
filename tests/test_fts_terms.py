"""``fts_terms``: the question words the full-text leg of semantic search drops.

``websearch_to_tsquery`` ANDs every word it keeps, so a question's frame
("find every document about ...") has to go before the parse or no document
matches (docs/ask.md §1.2). Pure string tests; the database side is in
``test_semantic_search.py``.
"""

import pytest

from library.search import FTS_QUESTION_WORDS_EN, FTS_QUESTION_WORDS_NL, fts_terms


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "Find every document about the solar panel installation.",
            "the solar panel installation.",
        ),
        ("What was done to the kiln?", "was done to the kiln?"),
        ("Show me the warranty for the boiler.", "the warranty for the boiler."),
        ("What has Northwind Energy billed me for?", "Northwind Energy billed for?"),
        ("What parking penalties did I get in 2022?", "parking penalties in 2022?"),
    ],
)
def test_english_question_words_are_dropped(query: str, expected: str) -> None:
    assert fts_terms(query) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Zoek alle documenten over de oven", "de oven"),
        ("Wat heb ik van het waterschap gekregen?", "van het waterschap gekregen?"),
        (
            "Laat me elke factuur van de energieleverancier zien",
            "factuur van de energieleverancier",
        ),
        ("Welke polis heeft een eigen risico?", "polis een eigen risico?"),
    ],
)
def test_dutch_question_words_are_dropped(query: str, expected: str) -> None:
    assert fts_terms(query) == expected


def test_matching_ignores_case_and_surrounding_punctuation() -> None:
    assert fts_terms("FIND (every) Document: kiln") == "kiln"


def test_a_quoted_phrase_passes_through_untouched() -> None:
    assert fts_terms('find "show me the money" receipts') == '"show me the money" receipts'


def test_an_unclosed_quote_runs_to_the_end_as_the_parser_reads_it() -> None:
    assert fts_terms('find "every document about') == '"every document about'


def test_a_negation_passes_through_even_when_it_names_a_question_word() -> None:
    assert fts_terms("find invoices -documents") == "invoices -documents"
    assert fts_terms('kiln -"what we did"') == 'kiln -"what we did"'


def test_the_or_operator_is_kept() -> None:
    assert fts_terms("find invoices or receipts") == "invoices or receipts"


def test_a_query_of_only_question_words_comes_back_unchanged() -> None:
    assert fts_terms("What do I have?") == "What do I have?"


def test_a_query_left_with_only_a_negation_comes_back_unchanged() -> None:
    # "-invoices" alone would match every document that is not an invoice.
    assert fts_terms("find -invoices") == "find -invoices"


def test_a_query_with_nothing_to_drop_comes_back_unchanged() -> None:
    assert fts_terms("  kiln   firing  ") == "  kiln   firing  "


def test_a_word_containing_a_question_word_is_kept() -> None:
    # Whole words only: "documentatie", "whatever" and "allergy" are subjects.
    assert fts_terms("documentatie whatever allergy") == "documentatie whatever allergy"


def test_empty_and_blank_queries_come_back_unchanged() -> None:
    assert fts_terms("") == ""
    assert fts_terms("   ") == "   "


def test_the_lists_hold_single_lowercase_words() -> None:
    """Matching casefolds the query word, so an entry with a capital, a space
    or punctuation could never match."""
    for word in FTS_QUESTION_WORDS_EN | FTS_QUESTION_WORDS_NL:
        assert word == word.casefold() and word.isalpha(), word


def test_the_lists_leave_subject_words_alone() -> None:
    """Words a question is about must survive, in both languages. Guards a
    list edit that reaches for a content word."""
    subjects = [
        "invoice",
        "factuur",
        "contract",
        "polis",
        "kiln",
        "oven",
        "boiler",
        "warranty",
        "garantie",
        "solar",
    ]
    assert not set(subjects) & (FTS_QUESTION_WORDS_EN | FTS_QUESTION_WORDS_NL)
