"""Regression tests ensuring simulated_hours in run-status API matches UI elapsed hours."""

import json
from app.services.simulation_runner import SimulationRunner, SimulationRunState, RunnerStatus
from scripts.action_logger import PlatformActionLogger


def test_platform_action_logger_records_simulated_hours_on_round_end(tmp_path):
    logger = PlatformActionLogger("twitter", str(tmp_path))
    logger.log_round_end(4, 3, simulated_hours=4)

    log_path = tmp_path / "twitter" / "actions.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["event_type"] == "round_end"
    assert lines[0]["round"] == 4
    assert lines[0]["simulated_hours"] == 4


def test_read_action_log_computes_simulated_hours_even_when_log_omits_field(tmp_path):
    log_path = tmp_path / "actions.jsonl"
    # Legacy round_end entries omitted simulated_hours; 4 rounds x 60 min/round = 4 simulated hours.
    entries = [
        {"round": 0, "event_type": "round_end", "actions_count": 2},
        {"round": 4, "event_type": "round_end", "actions_count": 3},
    ]
    log_path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")

    state = SimulationRunState(
        simulation_id="sim_hours",
        runner_status=RunnerStatus.RUNNING,
        total_rounds=4,
        total_simulation_hours=4,
        minutes_per_round=60,
    )
    SimulationRunner._read_action_log(str(log_path), 0, state, "twitter")

    assert state.twitter_current_round == 4
    assert state.twitter_simulated_hours == 4
    assert state.simulated_hours == 4


def test_read_action_log_handles_fractional_simulated_hours_for_30_min_rounds(tmp_path):
    log_path = tmp_path / "actions.jsonl"
    log_path.write_text(json.dumps({"round": 3, "event_type": "round_end", "actions_count": 1}) + "\n", encoding="utf-8")

    state = SimulationRunState(
        simulation_id="sim_half",
        runner_status=RunnerStatus.RUNNING,
        total_rounds=10,
        total_simulation_hours=5,
        minutes_per_round=30,
    )
    SimulationRunner._read_action_log(str(log_path), 0, state, "reddit")

    assert state.reddit_current_round == 3
    assert state.reddit_simulated_hours == 1.5
    assert state.simulated_hours == 1.5


def test_simulation_run_state_preserves_minutes_per_round_roundtrip():
    state = SimulationRunState(
        simulation_id="sim_rt",
        runner_status=RunnerStatus.RUNNING,
        total_rounds=4,
        total_simulation_hours=4,
        minutes_per_round=60,
        simulated_hours=4,
    )
    restored = SimulationRunner._state_from_dict("sim_rt", state.to_detail_dict())
    assert restored.minutes_per_round == 60
    assert restored.simulated_hours == 4
