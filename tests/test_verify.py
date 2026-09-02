"""Evidence verification: the guard against fabricated quotes."""

from __future__ import annotations

from lca.audit.verify import MIN_QUOTE_CHARS, QuoteVerifier


class TestQuoteVerification:
    def test_exact_quote_verified_and_located(self, compliant):
        parsed, _ = compliant
        check = QuoteVerifier(parsed).check("Buyer has received the federally approved")
        assert check.verified and check.reason == "exact match"
        assert parsed.text[check.start : check.end].startswith("Buyer has received")

    def test_whitespace_differences_tolerated(self, compliant):
        """A model reading wrapped text will re-flow it when quoting."""
        parsed, _ = compliant
        original = parsed.text[parsed.text.index("Every purchaser of any") :][:120]
        reflowed = " ".join(original.split())
        check = QuoteVerifier(parsed).check(reflowed)
        assert check.verified

    def test_fabricated_quote_rejected(self, compliant):
        parsed, _ = compliant
        check = QuoteVerifier(parsed).check(
            "Seller warrants the roof is free from all defects whatsoever"
        )
        assert not check.verified and check.reason == "not found"

    def test_paraphrase_rejected(self, compliant):
        """Tolerating whitespace must not become tolerating paraphrase."""
        parsed, _ = compliant
        check = QuoteVerifier(parsed).check(
            "the buyer received the lead pamphlet from the seller as required by law"
        )
        assert not check.verified

    def test_trivially_short_quote_rejected(self, compliant):
        parsed, _ = compliant
        check = QuoteVerifier(parsed).check("Buyer")
        assert not check.verified
        assert "too short" in check.reason
        assert len("Buyer") < MIN_QUOTE_CHARS

    def test_verify_builds_locatable_evidence(self, compliant):
        parsed, _ = compliant
        result = QuoteVerifier(parsed).verify(
            [
                "Buyer has received the federally approved",
                "Seller warrants the roof is free from all defects whatsoever",
            ]
        )
        assert result.verified_count == 1
        assert len(result.fabricated) == 1
        assert result.has_verified_evidence
        assert result.evidence[0].page == 1
        assert result.evidence[0].section

    def test_all_fabricated_means_no_verified_evidence(self, compliant):
        parsed, _ = compliant
        result = QuoteVerifier(parsed).verify(["totally invented passage of contract text"])
        assert not result.has_verified_evidence
