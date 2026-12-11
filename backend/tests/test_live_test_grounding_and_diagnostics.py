"""Regression tests for live-test grounding and diagnostics bugs:
- QUOTE_POST quote_content verification in report_grounding.provenance_issues
- Word-boundary & mode-aware topic coverage in SimulationRunner._diagnostics_by_topic
"""

from __future__ import annotations

from app.services.report_grounding import CONTRACT, provenance_issues
from app.services.simulation_runner import AgentAction, SimulationRunner


def _make_grounding_with_quote_post():
    return {
        "report_contract": CONTRACT,
        "simulation_id": "sim_test",
        "project_id": "proj_test",
        "graph_id": "graph_test",
        "original_sources": [],
        "simulation_activity": {
            "actions": [
                {
                    "origin": "model_action",
                    "action_type": "QUOTE_POST",
                    "reference": "twitter:trace:21",
                    "action_args": {
                        "original_content": "The startup offers a 4-year sunset clause.",
                        "quote_content": (
                            'A written 4-year change date is the fork-risk mitigation that actually matters — '
                            'it turns "trust us" into a schedule.'
                        ),
                    },
                }
            ]
        },
    }


def test_provenance_accepts_verbatim_quote_post_quote_content_and_rejects_unverified():
    grounding = _make_grounding_with_quote_post()
    forecast = {"reason": "ok"}

    # Exact verbatim quote from action_args.quote_content with matching [twitter:trace:21]
    ok_text = (
        'The maintainer moved to conditional acceptance because the written change date '
        'turned "trust us" into a schedule [twitter:trace:21].'
    )
    ok_issues = [i for i in provenance_issues(ok_text, grounding, forecast) if i.get("blocking")]
    assert ok_issues == []

    # Fabricated quote not present in quote_content must still fail as blocking unverified_quotation
    bad_text = 'The maintainer promised "guaranteed unconditional support" [twitter:trace:21].'
    bad_issues = [i for i in provenance_issues(bad_text, grounding, forecast) if i.get("blocking")]
    assert any(i["code"] == "unverified_quotation" for i in bad_issues)

    # Quoting original_content (the quoted post, not model's own words) must not pass as model_action quote
    orig_text = 'The maintainer wrote "offers a 4-year sunset" [twitter:trace:21].'
    orig_issues = [i for i in provenance_issues(orig_text, grounding, forecast) if i.get("blocking")]
    assert any(i["code"] == "unverified_quotation" for i in orig_issues)


def test_diagnostics_by_topic_uses_word_boundaries_and_mode_specific_topics():
    general_actions = [
        AgentAction(
            round_num=1,
            timestamp="2026-12-10T17:00:00",
            platform="twitter",
            agent_id=0,
            agent_name="Maintainer",
            action_type="CREATE_POST",
            action_args={"content": "Hyperscalers offering managed forks create license backlash and fork risk."},
            success=True,
        )
    ]

    # In general mode: meaningful domain topics (risk, governance, competition), NO legal "settlement"
    gen_topics = SimulationRunner._diagnostics_by_topic(general_actions, legal_mode=False)
    assert "settlement" not in gen_topics
    assert "risk" in gen_topics
    assert "governance" in gen_topics
    assert "competition" in gen_topics

    # In legal mode: whole-word matching prevents "offering" from falsely triggering "offer" -> settlement
    legal_no_false_pos = SimulationRunner._diagnostics_by_topic(general_actions, legal_mode=True)
    assert "settlement" not in legal_no_false_pos

    legal_actions = [
        AgentAction(
            round_num=1,
            timestamp="2026-12-10T17:00:00",
            platform="twitter",
            agent_id=1,
            agent_name="Counsel",
            action_type="CREATE_POST",
            action_args={"content": "Counsel submitted a written settlement offer ahead of the court hearing."},
            success=True,
        )
    ]
    legal_topics = SimulationRunner._diagnostics_by_topic(legal_actions, legal_mode=True)
    assert "settlement" in legal_topics
    assert "procedure" in legal_topics


def test_get_run_diagnostics_reads_simulation_config_for_general_mode(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    sim_dir = Path(tmp_path) / "sim_general"
    twitter_dir = sim_dir / "twitter"
    twitter_dir.mkdir(parents=True)
    (sim_dir / "simulation_config.json").write_text(
        json.dumps({"forecast_mode": "general", "report_mode": "prediction"}),
        encoding="utf-8",
    )
    (twitter_dir / "actions.jsonl").write_text(
        json.dumps(
            {
                "round": 1,
                "timestamp": "2026-12-10T17:00:00",
                "agent_id": 0,
                "agent_name": "Maintainer",
                "action_type": "CREATE_POST",
                "action_args": {
                    "content": "Hyperscalers offering managed forks raise license governance and fork risk."
                },
                "success": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    diagnostics = SimulationRunner.get_run_diagnostics("sim_general")
    assert "settlement" not in diagnostics["topics"]
    assert set(diagnostics["topics"].keys()) >= {"risk", "governance", "competition"}
