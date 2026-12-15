"""Unit tests for dual-branch condition routing and DAG edge execution."""

from backend.services.workflow_modules.resilience import (
    resolve_condition_branch_target,
    resolve_next_cursor,
    workflow_has_branching,
)
from backend.services.workflows import normalize_edges


def _simulate_run(steps, edges, condition_result: bool):
    """Simulate the exact cursor loop used in workflows.py."""
    step_index_by_id = {s["id"]: i for i, s in enumerate(steps)}
    executed = []
    cursor = 0
    guard = 0
    while cursor is not None and 0 <= cursor < len(steps) and guard < 30:
        guard += 1
        step = steps[cursor]
        executed.append(step["id"])
        jump_id = None
        if step["type"] == "condition":
            jump_id = resolve_condition_branch_target(step, condition_result) or None
            if not jump_id:
                break
        cursor = resolve_next_cursor(step, cursor, steps, step_index_by_id, edges, jump_id)
    return executed


def test_branch_true_stops_at_leaf_without_falling_into_false_branch():
    steps = [
        {"id": "c1", "type": "condition", "true_step_id": "a1", "false_step_id": "b1"},
        {"id": "a1", "type": "send_message"},
        {"id": "a2", "type": "wait"},
        {"id": "b1", "type": "send_message"},
        {"id": "b2", "type": "push_notify"},
    ]
    edges = [
        {"id": "e0", "source": "trigger", "target": "c1"},
        {"id": "e1", "source": "c1", "target": "a1", "branch": "true"},
        {"id": "e2", "source": "a1", "target": "a2"},
        {"id": "e3", "source": "c1", "target": "b1", "branch": "false"},
        {"id": "e4", "source": "b1", "target": "b2"},
    ]
    assert workflow_has_branching(steps, edges) is True
    assert _simulate_run(steps, edges, True) == ["c1", "a1", "a2"]
    assert _simulate_run(steps, edges, False) == ["c1", "b1", "b2"]


def test_branch_diamond_reconvergence():
    steps = [
        {"id": "c1", "type": "condition", "true_step_id": "a1", "false_step_id": "b1"},
        {"id": "a1", "type": "send_message"},
        {"id": "b1", "type": "click_button"},
        {"id": "m1", "type": "push_notify"},
    ]
    edges = [
        {"id": "e0", "source": "trigger", "target": "c1"},
        {"id": "e1", "source": "c1", "target": "a1", "branch": "true"},
        {"id": "e2", "source": "c1", "target": "b1", "branch": "false"},
        {"id": "e3", "source": "a1", "target": "m1"},
        {"id": "e4", "source": "b1", "target": "m1"},
    ]
    assert _simulate_run(steps, edges, True) == ["c1", "a1", "m1"]
    assert _simulate_run(steps, edges, False) == ["c1", "b1", "m1"]


def test_linear_workflow_remains_backward_compatible():
    steps = [
        {"id": "s1", "type": "send_message"},
        {"id": "s2", "type": "wait"},
        {"id": "s3", "type": "check_result"},
    ]
    edges = [
        {"id": "e0", "source": "trigger", "target": "s1"},
        {"id": "e1", "source": "s1", "target": "s2"},
        {"id": "e2", "source": "s2", "target": "s3"},
    ]
    assert workflow_has_branching(steps, edges) is False
    assert _simulate_run(steps, edges, True) == ["s1", "s2", "s3"]


def test_normalize_edges_preserves_branch_attribute():
    steps = [
        {"id": "c1", "type": "condition"},
        {"id": "a1", "type": "send_message"},
        {"id": "b1", "type": "send_message"},
    ]
    raw_edges = [
        {"id": "e0", "source": "trigger", "target": "c1"},
        {"id": "e1", "source": "c1", "target": "a1", "branch": "true"},
        {"id": "e2", "source": "c1", "target": "b1", "branch": "false"},
        {"id": "e3", "source": "a1", "target": "b1", "branch": "invalid"},
    ]
    normalized = normalize_edges(raw_edges, steps)
    by_id = {e["id"]: e for e in normalized}
    assert by_id["e1"].get("branch") == "true"
    assert by_id["e2"].get("branch") == "false"
    assert "branch" not in by_id["e3"]
