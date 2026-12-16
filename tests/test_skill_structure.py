"""Structural + trust invariants for the SKILL.md files in this repo.

Frontmatter shape (`test_frontmatter_schema.py` / `test_v066_skill_schema.py`)
and the installer mirror (`test_skills_data_parity.py`) are already tested.
This file adds the three things that were unguarded and that a quality audit
(ai-research-skills, 2026-05-28) flagged as defended only by convention:

  1. the <=500-line progressive-disclosure ceiling,
  2. the anti-fabrication safety strings (so a reword/sync can't silently drop
     "Do not invent" / "status: gap" / the hallucination + ground-truth guards),
  3. the sibling disambiguation arrows (so the easily-confused trio + the zotero
     pair + the gap-to-topic handoff keep naming each other for auto-trigger).

All assertions were verified against the live SKILL.md files on master before
this test shipped — they pass today; their job is to keep passing.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "skills"

MAX_LINES = 500

# Each skill must retain its anti-fabrication / fail-loud string. Substring
# match against the whole SKILL.md (robust to the string moving between the
# description and the body). Verified present on master 2026-05-28.
SAFETY_STRINGS = {
    "research-hub": "Do not invent",
    "paper-memory-builder": "status: gap",
    "paper-summarize": "hallucinated",
    "notebooklm-brief-verifier": "do NOT assume coverage",
    "research-analysis-verifier": "Do not invent",
}

# Each skill's SKILL.md must name these sibling skills so auto-trigger
# disambiguates the easily-confused cases. Verified present on master.
DISAMBIGUATION = {
    "paper-summarize": ["paper-memory-builder", "literature-triage-matrix"],
    "paper-memory-builder": ["paper-summarize"],
    "literature-triage-matrix": ["paper-memory-builder"],
    "zotero-library-curator": ["zotero-skills"],
    "gap-to-topic": ["literature-triage-matrix", "research-design-helper"],
    "research-analysis-verifier": ["paper-memory-builder", "academic-writing-skills"],
}


def _skill_md_paths():
    return sorted(SKILLS_DIR.glob("*/SKILL.md"))


def _read(name):
    return (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8")


def test_skills_dir_is_populated():
    paths = _skill_md_paths()
    assert paths, f"no skills/*/SKILL.md found under {SKILLS_DIR}"


@pytest.mark.parametrize("path", _skill_md_paths(), ids=lambda p: p.parent.name)
def test_skill_md_under_line_ceiling(path):
    n = len(path.read_text(encoding="utf-8").splitlines())
    assert n <= MAX_LINES, (
        f"{path.parent.name}/SKILL.md is {n} lines (> {MAX_LINES}); move deep "
        f"content into references/ to keep progressive disclosure"
    )


@pytest.mark.parametrize("skill, needle", sorted(SAFETY_STRINGS.items()))
def test_anti_fabrication_string_present(skill, needle):
    text = _read(skill)
    assert needle in text, (
        f"{skill}/SKILL.md no longer contains the anti-fabrication guard "
        f"{needle!r} — fail-loud / no-hallucination wording must survive every "
        f"edit and sync"
    )


@pytest.mark.parametrize(
    "skill, sibling",
    [(skill, s) for skill, siblings in sorted(DISAMBIGUATION.items()) for s in siblings],
    ids=lambda v: v,  # render ids as the literal skill / sibling name
)
def test_disambiguation_arrows_present(skill, sibling):
    text = _read(skill)
    assert sibling in text, (
        f"{skill}/SKILL.md no longer names sibling skill {sibling!r} — "
        f"disambiguation arrows keep auto-trigger from mis-firing between "
        f"the easily-confused skills"
    )


def test_zotero_curator_uses_complete_canonical_runtime_layout():
    text = _read("zotero-library-curator")
    assert "claude plugin marketplace add WenyuChiou/ai-research-skills" in text
    assert "claude plugin install zotero-skills@ai-research-skills --scope user" in text
    assert "skills/zotero-skills/SKILL.md" in text
    assert "`scripts/` at the repository root" in text
    assert "`references/` beside the skill" in text
    assert "~/.claude/skills/zotero-skills/SKILL.md" not in text
    assert "git clone https://github.com/WenyuChiou/zotero-skills ~/.claude/skills/" not in text
    assert "raw.githubusercontent.com/WenyuChiou/zotero-skills/master/SKILL.md" not in text


def test_zotero_curator_preserves_read_only_and_credential_boundaries():
    text = _read("zotero-library-curator")
    for guard in (
        "Always emit a **preview plan**, never apply.",
        "**Back up first.**",
        "**Do NOT call any Zotero create / update / delete endpoint.**",
        "do not install anything merely because an audit was requested",
        "Never print API keys or inspect credential",
        "`credentials_status()` helper's presence/source labels only",
        "Ask the user\nto handle credential or permission changes.",
    ):
        assert guard in text


def test_zotero_curator_uses_sqlite_backup_and_audited_scope():
    text = _read("zotero-library-curator")
    tpl = (
        SKILLS_DIR / "zotero-library-curator" / "references" / "report-template.md"
    ).read_text(encoding="utf-8")
    for doc in (text, tpl):
        assert "zotero.sqlite" in doc
        assert "storage/" in doc
        assert "Export Library → Zotero" not in doc
        assert "File → Export Library" not in doc
        assert "<N> / <total_library_items>" in doc
    assert "**Items audited**: <N> / <total_library_items>" in tpl


def test_gap_to_topic_uses_authoritative_paper_claims_path():
    text = _read("gap-to-topic")
    assert ".paper/claims.yml" in text
    assert ".research/claims.yml" not in text
    for md_path in sorted(SKILLS_DIR.rglob("*.md")):
        assert ".research/claims.yml" not in md_path.read_text(encoding="utf-8"), (
            f"{md_path.relative_to(ROOT)} still references stale .research/claims.yml"
        )
    assert ".research/claims.yml" not in (
        ROOT / "docs" / "ai-research-skills.md"
    ).read_text(encoding="utf-8")


def test_paper_memory_builder_anti_leakage_matches_schema_anchors_contract():
    text = _read("paper-memory-builder")
    assert "status: gap" in text
    assert "manuscript_anchors" in text
    assert "unanchored `status: draft`" not in text
    assert "and no anchor" not in text
    assert "never self-anchor" in text
    assert "evidence-bearing passages" in text
    for ev_type in (
        "source_passage",
        "formal_proof",
        "qualitative_coding",
        "conceptual_mapping",
    ):
        assert ev_type in text


def test_context_compressor_retains_standalone_design_brief_provenance():
    normalized = " ".join(_read("research-context-compressor").split())
    assert "provenance.brief_status" in normalized
    assert "provenance.brief_sha256" in normalized
    assert "provenance.from_gap" in normalized
    assert 'current_stage: "exploration"' in normalized
    assert 'current_stage: "design"' not in normalized
    assert "standalone brief" in normalized
    assert "omitting `from_gap`" in normalized
    assert "or its frontmatter `source` field is empty, omit the `provenance:` block" not in normalized

