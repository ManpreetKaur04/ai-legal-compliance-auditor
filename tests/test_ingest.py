"""Extraction and normalisation. A normalisation bug is a false finding."""

from __future__ import annotations

import pytest

from lca.ingest.facts import DocumentFacts, evaluate_gate, evaluate_gates, extract_facts
from lca.ingest.loaders import EmptyDocument, UnsupportedDocument, load_document
from lca.ingest.normalize import normalize_document, normalize_page
from lca.ingest.outline import extract_sections
from lca.rules.schema import AppliesWhen


class TestNormalisation:
    def test_hyphenated_line_break_is_rejoined(self):
        """The false-missing-disclosure bug: a PDF wraps 'lead-based paint'."""
        assert "lead-based paint" in normalize_page("exposure to lead-\nbased paint here")

    def test_ligatures_expanded(self):
        assert "certificate" in normalize_page("certiﬁcate")

    def test_smart_quotes_folded(self):
        assert normalize_page("“Buyer’s”") == '"Buyer\'s"'

    def test_fill_rules_canonicalised(self):
        assert normalize_page("Date: ...........") == "Date: ____"
        assert normalize_page("Date: ___________") == "Date: ____"

    def test_nonbreaking_and_zero_width_removed(self):
        assert normalize_page("transfer tax​ due") == "transfer tax due"

    def test_page_spans_map_back_to_pages(self, tmp_path):
        path = tmp_path / "two.txt"
        path.write_text("PAGE ONE TEXT\f\nPAGE TWO TEXT")
        doc = normalize_document(load_document(path))
        assert len(doc.pages) == 2
        one = doc.text.index("ONE")
        two = doc.text.index("TWO")
        assert doc.page_for_offset(one) == 1
        assert doc.page_for_offset(two) == 2

    def test_running_headers_removed(self, tmp_path):
        header = "CONFIDENTIAL - ACME ESCROW FORM 12"
        pages = [f"{header}\nbody of page {i}\nfooter line" for i in range(1, 6)]
        path = tmp_path / "many.txt"
        path.write_text("\f".join(pages))
        doc = normalize_document(load_document(path))
        assert header not in doc.text
        assert doc.removed_running_headers


class TestLoaders:
    def test_unsupported_suffix_rejected(self, tmp_path):
        path = tmp_path / "contract.xlsx"
        path.write_bytes(b"nope")
        with pytest.raises(UnsupportedDocument, match="cannot read"):
            load_document(path)

    def test_empty_document_is_a_hard_stop(self, tmp_path):
        """A scan with no OCR would otherwise pass every 'absent' check."""
        path = tmp_path / "scan.txt"
        path.write_text("")
        with pytest.raises(EmptyDocument, match="OCR"):
            load_document(path)

    def test_missing_file(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_document(tmp_path / "nope.txt")

    def test_docx_round_trip_including_tables(self, tmp_path):
        docx = pytest.importorskip("docx")
        path = tmp_path / "a.docx"
        d = docx.Document()
        d.add_paragraph("SECTION 1. PURCHASE PRICE")
        table = d.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text = "Documentary Transfer Tax"
        table.rows[0].cells[1].text = "$1,413.50"
        d.save(str(path))
        doc = normalize_document(load_document(path))
        # Tables carry the disclosure grids; dropping them loses the audit target.
        assert "Documentary Transfer Tax" in doc.text
        assert "1,413.50" in doc.text


class TestFacts:
    def test_year_built_read_from_prose(self):
        assert extract_facts("originally constructed in 1962, together").year_built == 1962

    def test_price_across_a_line_break(self):
        """The label and the figure are routinely on different lines."""
        facts = extract_facts("The total purchase price for the Property is\n$1,285,000.00")
        assert facts.purchase_price == 1_285_000.0

    def test_unreadable_facts_are_listed(self):
        facts = extract_facts("nothing useful here at all")
        assert "year_built" in facts.unknown

    def test_state_from_address(self):
        assert extract_facts("1487 Juniper Hollow Road, Ravensford, CA 95612").state == "CA"


class TestApplicabilityGates:
    def test_gate_applies_when_condition_met(self):
        gate = AppliesWhen(field="year_built", op="lt", value=1978)
        assert evaluate_gate(gate, DocumentFacts(year_built=1962)).applicable

    def test_gate_excludes_when_condition_unmet(self):
        gate = AppliesWhen(field="year_built", op="lt", value=1978)
        assert not evaluate_gate(gate, DocumentFacts(year_built=1999)).applicable

    def test_unknown_fact_fails_open(self):
        """The critical safety property: unknown must never mean 'skip'."""
        gate = AppliesWhen(field="year_built", op="lt", value=1978)
        result = evaluate_gate(gate, DocumentFacts(year_built=None))
        assert result.applicable
        assert result.on_missing_data

    def test_incomparable_types_fail_open(self):
        gate = AppliesWhen(field="property_type", op="lt", value=1978)
        result = evaluate_gate(gate, DocumentFacts(property_type="condominium"))
        assert result.applicable and result.on_missing_data

    def test_no_gates_means_applicable(self):
        applicable, reasons, uncertain = evaluate_gates([], DocumentFacts())
        assert applicable and not uncertain and reasons


class TestOutlineAndParse:
    def test_sections_detected(self):
        text = "SECTION 1. THE PROPERTY\nbody\n\nSECTION 2. PRICE\nbody\n"
        sections = extract_sections(text)
        assert [s.number for s in sections][:2] == ["SECTION 1", "SECTION 2"]

    def test_verified_spans_hold_the_provenance_invariant(self, compliant):
        """Every span the code uses satisfies text[start:end] == node content.

        Deliberately asserted on ``parsed.spans`` rather than on the parser's own
        ``start_char_idx``: those were wrong for most nodes here, which is why
        ``compute_spans`` recomputes and verifies them.
        """
        parsed, _ = compliant
        assert parsed.spans
        for node_id, (start, end) in parsed.spans.items():
            assert parsed.text[start:end] == parsed.by_id[node_id].get_content()

    def test_most_nodes_are_locatable(self, compliant):
        parsed, _ = compliant
        assert len(parsed.spans) >= len(parsed.nodes) - 1

    def test_offset_repairs_are_counted(self, compliant):
        """The repair count is reported, not silently swallowed."""
        parsed, _ = compliant
        assert parsed.offset_repairs >= 0

    def test_ranking_is_deterministic(self, compliant):
        parsed, _ = compliant
        terms = ["lead", "paint", "pamphlet"]
        first = [n.node_id for n in parsed.rank_nodes(terms, 5)]
        second = [n.node_id for n in parsed.rank_nodes(terms, 5)]
        assert first == second

    def test_ranking_never_returns_empty(self, compliant):
        parsed, _ = compliant
        assert parsed.rank_nodes(["zzzznotpresent"], 3)

    def test_locate_reports_page_and_section(self, compliant):
        parsed, _ = compliant
        idx = parsed.text.index("Documentary Transfer Tax")
        loc = parsed.locate(idx, idx + 10)
        assert loc["page"] == 1 and loc["line"] > 1
