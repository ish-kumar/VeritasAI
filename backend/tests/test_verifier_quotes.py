import pytest

from src.agents.verifier import CitationVerifier

CLAUSE = "3.2 Security Deposit. Tenant has deposited $12,500 (two months' rent) as security."


@pytest.mark.parametrize("quote", [
    CLAUSE,
    f'"{CLAUSE}"',
    f"“{CLAUSE}”",
    '  "Tenant has deposited $12,500"  ',
])
def test_verbatim_quote_is_found_with_or_without_enclosing_marks(quote):
    assert CitationVerifier()._verify_quoted_text(quote, CLAUSE) == (True, 1.0)


@pytest.mark.parametrize("quote", ['"Landlord waives all rent for the entire term of this lease."', '""', ""])
def test_fabricated_or_empty_quote_is_still_rejected(quote):
    found, _ = CitationVerifier()._verify_quoted_text(quote, CLAUSE)
    assert not found
