import pytest

from gazar.strategy_coordination import (
    StrategyTradeOutcome,
    StrategyValidationConfig,
    adaptive_research_weights,
    classify_market_regime,
    coordinate_strategy_intelligence,
    evaluate_strategy_validation,
)


def outcome(strategy_id, split, index, *, gross=0.5, timestamp=None):
    start = timestamp if timestamp is not None else (
        index * 10 if split == "TRAIN" else 10_000 + index * 10
    )
    return StrategyTradeOutcome(
        strategy_id=strategy_id,
        symbol="XAUUSD",
        timeframe="M15",
        regime="TREND",
        timestamp=start,
        outcome_end_timestamp=start + 5,
        gross_r=gross,
        spread_cost_r=0.03,
        slippage_cost_r=0.02,
        commission_cost_r=0.05,
        split=split,
        cost_model_id="broker-costs-v1",
    )


def profitable_trades(strategy_id="S01"):
    train = [
        outcome(strategy_id, "TRAIN", i, gross=0.5 if i % 5 else -0.5)
        for i in range(30)
    ]
    test = [
        outcome(
            strategy_id, "OUT_OF_SAMPLE", i,
            gross=0.5 if i % 5 else -0.5,
        )
        for i in range(20)
    ]
    return train + test


def validation_context(*, conflict=False, risk=True):
    contexts = {
        tf: {"direction": "SELL" if conflict and tf == "M5" else "BUY"}
        for tf in ("D1", "H4", "H1", "M15", "M5")
    }
    return dict(
        symbol="XAUUSD",
        selections={
            "SWING": {
                "selected": [{
                    "strategy_id": "S01",
                    "name": "Trend continuation",
                    "score": 80,
                }],
            },
        },
        adaptive_regime={
            "phase": "TREND",
            "regime": "DIRECTIONAL_TREND",
            "volatility_state": "NORMAL",
            "continuation_score": 0.9,
            "reasons": ("Sustained trend evidence",),
        },
        recent_phases=("TREND", "TREND"),
        mtf={
            "contexts": contexts,
            "higher_timeframe_bias": "BUY",
            "execution_alignment": "ALIGNED",
            "context_score": 0.9,
            "timeframe_conflict": conflict,
        },
        timeframe_evidence={
            "M15": {"bullish_pullback": True},
            "M5": {"bullish_confirmation": True},
        },
        event_risk={"status": "CLEAR", "trading_allowed": True},
        strategy_validation={
            "S01": {
                "status": "VALIDATED",
                "out_of_sample": {"trades": 100},
                "reasons": (),
            },
        },
        weights={"S01": {"research_weight": 1.0, "reasons": ()}},
        entry_assessment={"decision": "ENTRY_CONTEXT_CONFIRMED"},
        risk_approved=risk,
        trade_plan_approved=True,
    )


def test_cost_adjusted_validation_requires_independent_minimum_samples():
    report = evaluate_strategy_validation(profitable_trades())["S01"]
    assert report["status"] == "VALIDATED"
    assert report["training"]["trades"] == 30
    assert report["out_of_sample"]["trades"] == 20
    assert report["out_of_sample"]["expectancy_r"] > 0
    assert report["out_of_sample"]["profit_factor"] > 1
    assert report["cost_model_ids"] == ("broker-costs-v1",)
    assert "TREND" in report["by_regime"]
    assert "XAUUSD" in report["by_instrument"]
    assert "M15" in report["by_timeframe"]


def test_missing_oos_or_small_samples_remain_unvalidated():
    report = evaluate_strategy_validation(profitable_trades()[:30])["S01"]
    assert report["status"] == "UNVALIDATED"
    assert any("out-of-sample" in reason.lower() for reason in report["reasons"])


def test_outcome_horizon_overlap_is_purged_not_validated():
    trades = profitable_trades()
    trades[30] = outcome("S01", "OUT_OF_SAMPLE", 0, timestamp=295)
    report = evaluate_strategy_validation(trades)["S01"]
    assert report["status"] == "UNVALIDATED"
    assert any("overlap" in reason.lower() for reason in report["reasons"])


def test_transaction_costs_can_turn_a_gross_edge_into_a_loss():
    trades = [
        outcome("S02", "TRAIN", i, gross=0.15 if i % 5 else -0.1)
        for i in range(30)
    ] + [
        outcome("S02", "OUT_OF_SAMPLE", i, gross=0.15 if i % 5 else -0.1)
        for i in range(20)
    ]
    report = evaluate_strategy_validation(trades)["S02"]
    assert report["out_of_sample"]["expectancy_r"] < 0
    assert report["status"] == "UNVALIDATED"


def test_drawdown_or_loss_streak_breach_suspends_and_requires_revalidation():
    rows = [
        outcome("S03", "TRAIN", i, gross=0.5 if i % 5 else -0.5)
        for i in range(30)
    ]
    rows.extend(
        outcome("S03", "OUT_OF_SAMPLE", i, gross=-1.5 if i < 6 else 0.5)
        for i in range(20)
    )
    report = evaluate_strategy_validation(rows)["S03"]
    assert report["status"] == "SUSPENDED"
    assert report["revalidation_required"] is True
    assert report["suspension_reasons"]
    weight = adaptive_research_weights({"S03": report})["S03"]
    assert weight["changed"] is False
    assert "frozen" in weight["reasons"][0]


def test_invalid_or_unmodeled_trade_rows_are_rejected():
    bad = outcome("S01", "TRAIN", 1)
    with pytest.raises(ValueError, match="split"):
        evaluate_strategy_validation([
            StrategyTradeOutcome(**{**bad.__dict__, "split": "VALIDATION"}),
        ])
    with pytest.raises(ValueError, match="cost_model_id"):
        evaluate_strategy_validation([
            StrategyTradeOutcome(**{**bad.__dict__, "cost_model_id": ""}),
        ])


def test_adaptive_weight_is_bounded_and_only_changes_research_ranking():
    validation = evaluate_strategy_validation(profitable_trades())
    weights = adaptive_research_weights(
        validation, previous_weights={"S01": 0.7},
        config=StrategyValidationConfig(maximum_weight_change=0.05),
    )
    assert weights["S01"]["research_weight"] <= 0.75
    assert weights["S01"]["changed"]
    assert any("never exposure" in reason for reason in weights["S01"]["reasons"])


def test_unvalidated_strategy_weight_does_not_change():
    weights = adaptive_research_weights(
        {"S01": {"status": "UNVALIDATED"}},
        previous_weights={"S01": 0.8},
    )
    assert weights["S01"]["research_weight"] == 0.8
    assert weights["S01"]["changed"] is False


def test_regime_transition_needs_persistence_and_uncertainty_is_not_forced():
    snapshot = {
        "phase": "TREND",
        "regime": "DIRECTIONAL_TREND",
        "volatility_state": "NORMAL",
        "continuation_score": 0.8,
    }
    tentative = classify_market_regime(snapshot, recent_phases=("EXPANSION", "TREND"))
    confirmed = classify_market_regime(snapshot, recent_phases=("TREND", "TREND"))
    uncertain = classify_market_regime(
        {"phase": "TRANSITION", "regime": "CHOPPY_OR_UNRESOLVED",
         "volatility_state": "NORMAL", "continuation_score": 0.9},
    )
    assert tentative["transition_status"] == "TRANSITION_UNCONFIRMED"
    assert confirmed["transition_status"] == "STABLE"
    assert uncertain["classification"] == "UNCERTAIN"
    assert uncertain["certainty"] <= 0.4


def test_coordinator_requires_validation_and_all_independent_gates():
    report = coordinate_strategy_intelligence(**validation_context(risk=False))
    assert report["final_decision"] == "WAIT"
    assert report["trade_eligibility"] is False
    assert report["execution_eligibility"] is False
    assert any("risk" in reason.lower() for reason in report["reasons"])


def test_coordinator_selects_only_with_validation_and_all_gates():
    report = coordinate_strategy_intelligence(**validation_context())
    assert report["final_decision"] == "BUY"
    assert report["selected_strategy"]["strategy_id"] == "S01"
    assert report["trade_eligibility"] is True
    assert report["execution_eligibility"] is False
    assert report["confidence"]["is_probability"] is False


def test_coordinator_selects_highest_ranked_when_validated_strategies_agree():
    context = validation_context()
    context["selections"]["SWING"]["selected"].append({
        "strategy_id": "S02",
        "name": "Distribution continuation",
        "score": 90,
    })
    context["strategy_validation"]["S02"] = {
        "status": "VALIDATED",
        "out_of_sample": {"trades": 100},
        "reasons": (),
    }
    context["weights"]["S02"] = {"research_weight": 1.0, "reasons": ()}

    report = coordinate_strategy_intelligence(**context)

    assert report["final_decision"] == "BUY"
    assert report["selected_strategy"]["strategy_id"] == "S02"


def test_unvalidated_top_ranked_candidate_does_not_suppress_validated_candidate():
    context = validation_context()
    context["selections"]["SWING"]["selected"] = [
        {"strategy_id": "S02", "name": "Unvalidated rank leader", "score": 100},
        {"strategy_id": "S01", "name": "Validated trend continuation", "score": 90},
    ]
    context["strategy_validation"]["S02"] = {
        "status": "UNVALIDATED",
        "out_of_sample": {"trades": 0},
        "reasons": ("No independent out-of-sample evidence.",),
    }
    context["weights"]["S02"] = {"research_weight": 1.0, "reasons": ()}

    report = coordinate_strategy_intelligence(**context)

    assert report["selected_strategy"]["strategy_id"] == "S01"
    assert report["final_decision"] == "BUY"


def test_conflicting_directions_on_one_timeframe_are_explicit_and_blocking():
    context = validation_context()
    context["timeframe_evidence"]["M5"]["bearish_confirmation"] = True

    report = coordinate_strategy_intelligence(**context)

    assert report["final_decision"] == "WAIT"
    assert any(
        conflict["type"] == "INTRA_TIMEFRAME_SIGNAL_CONFLICT"
        for conflict in report["strategy_conflicts"]
    )


def test_ineligible_registry_candidates_are_reported_as_rejected():
    context = validation_context()
    context["selections"]["SWING"]["candidates"] = [
        {
            "strategy_id": "S01",
            "name": "Trend continuation",
            "score": 80,
            "eligible": False,
            "cautions": ("Required trend evidence is absent.",),
        },
    ]

    report = coordinate_strategy_intelligence(**context)

    assessment = report["strategy_assessments"][0]
    assert assessment["research_eligible"] is False
    assert assessment["eligible"] is False
    assert any(item["strategy_id"] == "S01" for item in report["rejected_strategies"])


def test_conflicting_timeframes_force_wait_and_reduce_confidence():
    report = coordinate_strategy_intelligence(
        **validation_context(conflict=True),
    )
    assert report["final_decision"] == "WAIT"
    assert report["timeframe_confirmation"]["status"] == "CONFLICT"
    assert report["strategy_conflicts"][0]["type"] == "TIMEFRAME_DISAGREEMENT"


def test_event_uncertainty_conflicts_with_technical_setup_and_blocks():
    inputs = validation_context()
    inputs["event_risk"] = {
        "status": "DEGRADED",
        "trading_allowed": False,
    }
    report = coordinate_strategy_intelligence(**inputs)
    assert report["final_decision"] == "WAIT"
    assert any(
        item["type"] == "EVENT_RISK_VS_TECHNICAL_SETUP"
        for item in report["strategy_conflicts"]
    )


def test_unvalidated_candidates_are_not_promoted_to_selected_strategy():
    inputs = validation_context()
    inputs["strategy_validation"] = {}
    report = coordinate_strategy_intelligence(**inputs)
    assert report["selected_strategy"] is None
    assert report["trade_eligibility"] is False
    assert report["strategy_assessments"][0]["validation_status"] == "UNVALIDATED"
