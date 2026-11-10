from gazar.strategy_integration import propose_shared_risk_allocation

def test_supported_leg_counts_share_exactly_one_total_risk_budget():
    for legs in (1, 3, 5):
        proposal = propose_shared_risk_allocation(
            total_risk_cash=120, requested_legs=legs,
            existing_positions=0, max_open_positions=5,
        )
        assert proposal.approved_legs == legs
        assert proposal.risk_per_leg_cash * proposal.approved_legs == 120
        assert proposal.total_risk_cash == 120

def test_shared_risk_split_three_legs():
    p = propose_shared_risk_allocation(total_risk_cash=100, requested_legs=3,
                                       existing_positions=0, max_open_positions=5)
    assert p.approved_legs == 3
    assert p.risk_per_leg_cash == 100 / 3
    assert p.total_risk_cash == 100

def test_position_cap_reduces_requested_legs():
    p = propose_shared_risk_allocation(total_risk_cash=100, requested_legs=5,
                                       existing_positions=1, max_open_positions=5)
    assert p.approved_legs == 3
    assert p.risk_per_leg_cash == 100 / 3
    assert p.approved_legs in (1, 3, 5)


def test_position_cap_never_approves_unsupported_leg_count():
    p = propose_shared_risk_allocation(total_risk_cash=100, requested_legs=5,
                                       existing_positions=3, max_open_positions=5)
    assert p.approved_legs == 1
    assert p.risk_per_leg_cash == 100
    assert p.approved_legs in (1, 3, 5)

def test_position_cap_blocks_when_full():
    p = propose_shared_risk_allocation(total_risk_cash=100, requested_legs=3,
                                       existing_positions=5, max_open_positions=5)
    assert p.approved_legs == 0
    assert p.status == "BLOCKED_POSITION_CAP"

def test_zero_budget_is_not_multiplied():
    p = propose_shared_risk_allocation(total_risk_cash=0, requested_legs=5,
                                       existing_positions=0, max_open_positions=5)
    assert p.approved_legs == 0
    assert p.risk_per_leg_cash == 0
    assert p.total_risk_cash == 0
    assert p.status == "BLOCKED_NO_RISK_BUDGET"

def test_invalid_leg_count_rejected():
    import pytest
    with pytest.raises(ValueError):
        propose_shared_risk_allocation(total_risk_cash=100, requested_legs=2,
                                       existing_positions=0)


def test_allocator_rejects_boolean_or_fractional_counts_and_boolean_budget():
    import pytest
    for kwargs in (
        {"requested_legs": True, "existing_positions": 0},
        {"requested_legs": 1, "existing_positions": 0.5},
        {"requested_legs": 1, "existing_positions": 0, "max_open_positions": 5.5},
        {"requested_legs": 1, "existing_positions": 0, "total_risk_cash": True},
    ):
        values = {"total_risk_cash": 100, "requested_legs": 1,
                  "existing_positions": 0}
        values.update(kwargs)
        with pytest.raises(ValueError):
            propose_shared_risk_allocation(**values)
