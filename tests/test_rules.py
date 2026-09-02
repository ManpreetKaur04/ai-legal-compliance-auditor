"""Rule packs must fail loudly, never silently under-check."""

from __future__ import annotations

import pytest
import yaml

from lca.rules.loader import RulePackError, available_packs, load_pack, load_packs, merge_packs
from lca.rules.schema import RulePack, Severity


class TestShippedPacks:
    def test_every_pack_loads(self):
        packs = load_packs()
        assert len(packs) >= 3

    def test_requirement_ids_unique_across_packs(self):
        reqs, _ = merge_packs(load_packs())
        ids = [r.id for r in reqs]
        assert len(ids) == len(set(ids))

    def test_every_critical_requirement_has_a_required_check(self):
        """The fallback only exists if critical requirements are checkable offline."""
        reqs, _ = merge_packs(load_packs())
        for r in reqs:
            if r.severity is Severity.CRITICAL:
                assert r.required_checks, f"{r.id} has no required deterministic check"

    def test_every_requirement_has_remediation(self):
        """A finding without a fix is a complaint, not a compliance report."""
        reqs, _ = merge_packs(load_packs())
        missing = [r.id for r in reqs if not r.remediation.strip()]
        assert not missing, f"no remediation text for: {missing}"

    def test_every_requirement_cites_authority(self):
        reqs, _ = merge_packs(load_packs())
        assert not [r.id for r in reqs if not r.citation.strip()]

    def test_provenance_is_citable(self):
        for loaded in load_packs():
            p = loaded.provenance()
            assert len(p["checksum_sha256"]) == 64
            assert p["version"] and p["jurisdiction"]

    def test_checksum_changes_with_content(self, tmp_path):
        path = available_packs()[0]
        original = load_pack(path)
        copy = tmp_path / "copy.yaml"
        copy.write_text(path.read_text() + "\n# a comment\n")
        assert load_pack(copy).checksum != original.checksum


class TestValidation:
    def _pack(self, requirement: dict) -> dict:
        return {
            "id": "t",
            "name": "t",
            "version": "1",
            "jurisdiction": "X",
            "requirements": [requirement],
        }

    def test_critical_without_required_check_is_rejected(self):
        with pytest.raises(ValueError, match="required.*deterministic check"):
            RulePack.model_validate(
                self._pack(
                    {
                        "id": "A-1",
                        "title": "t",
                        "severity": "critical",
                        "checks": [
                            {"id": "c", "type": "any_phrase", "phrases": ["x"], "required": False}
                        ],
                    }
                )
            )

    def test_requirement_with_no_detector_is_rejected(self):
        with pytest.raises(ValueError, match="nothing would ever evaluate"):
            RulePack.model_validate(
                self._pack(
                    {
                        "id": "A-1",
                        "title": "t",
                        "severity": "major",
                        "ai_review": {"enabled": False},
                    }
                )
            )

    def test_bad_regex_is_rejected_at_load_time(self):
        with pytest.raises(ValueError, match="invalid regex"):
            RulePack.model_validate(
                self._pack(
                    {
                        "id": "A-1",
                        "title": "t",
                        "severity": "major",
                        "checks": [{"id": "c", "type": "regex", "pattern": "([unclosed"}],
                    }
                )
            )

    def test_duplicate_requirement_ids_rejected(self):
        with pytest.raises(ValueError, match="duplicate requirement id"):
            RulePack.model_validate(
                {
                    "id": "t",
                    "name": "t",
                    "version": "1",
                    "jurisdiction": "X",
                    "requirements": [
                        {
                            "id": "A-1",
                            "title": "a",
                            "severity": "advisory",
                            "checks": [{"id": "c", "type": "any_phrase", "phrases": ["x"]}],
                        },
                        {
                            "id": "A-1",
                            "title": "b",
                            "severity": "advisory",
                            "checks": [{"id": "d", "type": "any_phrase", "phrases": ["y"]}],
                        },
                    ],
                }
            )

    def test_duplicate_check_ids_rejected(self):
        with pytest.raises(ValueError, match="duplicate check id"):
            RulePack.model_validate(
                self._pack(
                    {
                        "id": "A-1",
                        "title": "t",
                        "severity": "major",
                        "checks": [
                            {"id": "c", "type": "any_phrase", "phrases": ["x"]},
                            {"id": "c", "type": "any_phrase", "phrases": ["y"]},
                        ],
                    }
                )
            )

    def test_unknown_field_rejected(self):
        """extra=forbid: a typo in a pack must not be silently ignored."""
        with pytest.raises(ValueError):
            RulePack.model_validate(
                self._pack(
                    {
                        "id": "A-1",
                        "title": "t",
                        "severity": "major",
                        "sevrity": "typo",
                        "checks": [{"id": "c", "type": "any_phrase", "phrases": ["x"]}],
                    }
                )
            )

    def test_malformed_yaml_reports_the_file(self, tmp_path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("id: [unclosed\n")
        with pytest.raises(RulePackError, match="not valid YAML"):
            load_pack(bad)

    def test_missing_pack_reports_available_ones(self):
        with pytest.raises(RulePackError, match="Available:"):
            load_packs(["does_not_exist"])


class TestPackYamlHygiene:
    def test_packs_carry_an_illustrative_warning(self):
        """These are checklists, not legal advice; the file must say so."""
        for path in available_packs():
            head = path.read_text()[:600].lower()
            assert "illustrative" in head and "attorney" in head, path.name

    def test_packs_are_plain_yaml_mappings(self):
        for path in available_packs():
            assert isinstance(yaml.safe_load(path.read_text()), dict)
