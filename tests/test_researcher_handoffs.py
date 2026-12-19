"""Instruction contracts only. A matching template cannot establish model behavior."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "skills"


def _section(skill, heading, filename="SKILL.md"):
    text = (ROOT / skill / filename).read_text(encoding="utf-8")
    marker = f"## {heading}\n"
    assert marker in text
    section = text.split(marker, 1)[1].split("\n## ", 1)[0]
    return " ".join(section.split())


def test_native_answer_keeps_reading_depth_and_conflicting_evidence_visible():
    answer = _section("research-hub", "Research answer")
    assert answer.index("answer") < answer.index("source version") < answer.index("one next action")
    assert "section actually read" in answer and "strongest contrary evidence" in answer
    assert "coverage record" in answer and "requested outputs" in answer
    assert "no evidence was checked" in answer


def test_matrix_example_answers_the_question_before_reporting_activity():
    output = _section("literature-triage-matrix", "Output format for the user")
    assert output.index("cannot rank") < output.index("Results §4") < output.index("Check B's")
    assert "strongest contrary evidence" in output
    assert "Results §4" in output and "3/4 claims checked" in output and "partial" in output.casefold()
    assert ".research/literature_matrix.md" in output and "requested columns" in output


def test_resume_summary_keeps_manifest_limits_and_complete_memo_available():
    memo = _section("research-project-orienter", "Output: orientation memo")
    assert "research question and current stage" in memo
    assert "manifest field" in memo and "stale" in memo and "one next action" in memo
    assert "full memo" in memo and "on request" in memo


def test_completion_summary_preserves_gates_and_stage_history():
    summary = _section("research-workflow-orchestrator", "Completion output")
    assert "current stage and status" in summary and "completed stages" in summary
    assert "human decisions and their scope" in summary and "validated artifacts" in summary
    assert "strongest contrary evidence" in summary and "one next action" in summary
    assert "full decision packet" in summary and "workflow_state.yml" in summary


def test_primary_reports_a_verified_outcome_and_preserves_sharing_limits():
    skill = "research-hub-multi-ai"
    summary = _section(skill, "Researcher handoff")
    assert "plan only" in summary and "partial" in summary
    assert "result_artifact" in summary and "one next action" in summary
    template = _section(skill, "Constraints", "references/multi_ai_plan_template.md")
    for instructions in (template, _section(skill, "Guardrails")):
        assert "minimum necessary" in instructions
        assert "authorized for that recipient" in instructions
        assert "Agent agreement cannot verify a scientific claim" in instructions
