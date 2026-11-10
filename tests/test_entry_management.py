import pytest
from gazar.entry_management import (EntryContext, assess_entry, PositionSnapshot,
                                    ManagementConfig, manage_position)


def test_entry_context_confirms_only_with_confluence():
    a = assess_entry(EntryContext("BUY", 100, 99, 101, 2, True, True, True, True))
    assert a.decision == "ENTRY_CONTEXT_CONFIRMED"
    assert a.score == 100


def test_entry_waits_when_far_from_zone():
    a = assess_entry(EntryContext("SELL", 110, 99, 101, 2))
    assert a.decision == "WAIT_FOR_ZONE"


def test_spread_veto_overrides_confluence():
    a = assess_entry(EntryContext("BUY", 100, 99, 101, 2, True, True, True, True, 3, 1))
    assert a.decision == "VETO_SPREAD"


def test_near_zone_is_not_inside():
    a = assess_entry(EntryContext("BUY", 101.4, 99, 101, 2, zone_tolerance_atr=0.25))
    assert a.zone_status == "NEAR_ZONE_ABOVE"
    assert a.decision == "WAIT_FOR_CONFIRMATION"


def test_invalid_entry_context_rejected():
    with pytest.raises(ValueError): assess_entry(EntryContext("BUY", 100, 102, 99, 1))


def test_entry_confirmation_flags_must_be_boolean_values():
    with pytest.raises(ValueError,match="flags must be booleans"):
        assess_entry(EntryContext("BUY",100,99,101,2,"false",True,True,True))


def test_invalid_maximum_spread_type_fails_with_value_error():
    with pytest.raises(ValueError,match="Maximum spread"):
        assess_entry(EntryContext("BUY",100,99,101,2,max_spread="tight"))


def test_buy_break_even_and_trailing_stop():
    p = PositionSnapshot("BUY", 100, 98, 104, 1, 105, 99)
    a = manage_position(p, ManagementConfig())
    assert a.break_even_activated and a.trailing_activated
    assert a.proposed_stop == 103
    assert a.target1 == 102 and a.target2 == 104


def test_sell_break_even_and_trailing_stop():
    p = PositionSnapshot("SELL", 100, 102, 96, 1, 101, 95)
    a = manage_position(p, ManagementConfig())
    assert a.break_even_activated and a.trailing_activated
    assert a.proposed_stop == 97
    assert a.target1 == 98 and a.target2 == 96


def test_no_trailing_before_threshold():
    p = PositionSnapshot("BUY", 100, 98, 101, 1, 101, 99)
    a = manage_position(p)
    assert not a.trailing_activated
    assert a.proposed_stop == 98
    assert a.action == "HOLD_AND_MONITOR"


def test_existing_break_even_state_is_retained():
    p = PositionSnapshot("BUY", 100, 98, 99, 1, 101, 98, True, False)
    a = manage_position(p)
    assert a.break_even_activated
    assert a.proposed_stop >= 100


def test_invalid_position_geometry_rejected():
    p = PositionSnapshot("BUY", 100, 101, 102, 1, 102, 99)
    with pytest.raises(ValueError): manage_position(p)


def test_position_management_state_flags_must_be_boolean_values():
    p=PositionSnapshot("BUY",100,98,101,1,101,99,"false",False)
    with pytest.raises(ValueError,match="state flags must be booleans"):
        manage_position(p)


def test_management_threshold_types_fail_with_value_error():
    with pytest.raises(ValueError,match="finite numbers"):
        manage_position(
            PositionSnapshot("BUY",100,98,101,1,101,99),
            ManagementConfig(trailing_atr_multiple="wide"),
        )


def test_inconsistent_extremes_rejected():
    p = PositionSnapshot("BUY", 100, 98, 102, 1, 101, 99)
    with pytest.raises(ValueError): manage_position(p)


def test_proposed_stop_breach_is_flagged():
    p = PositionSnapshot("BUY", 100, 98, 102, 1, 105, 99)
    a = manage_position(p)
    assert a.proposed_stop == 103
    assert a.action == "STOP_LEVEL_BREACHED_REVIEW_EXIT"
