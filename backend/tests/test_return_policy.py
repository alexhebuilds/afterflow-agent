"""Unit coverage for the pre-refund conversation policy."""

from app.agent.return_policy import has_reason, next_refund_step


def test_refund_starts_by_asking_reason_and_then_offers_optional_help():
    assert next_refund_step("我要退货", None, reason_known=False) == "ask_reason"
    state = {"status": "reason_requested"}
    assert next_refund_step("充不上电，指示灯一直闪", state, reason_known=True) == "offer_help"


def test_buyer_can_skip_troubleshooting_without_being_blocked():
    assert (
        next_refund_step(
            "不用排查，继续退货",
            {"status": "help_offered"},
            reason_known=True,
        )
        == "continue_return"
    )
    assert (
        next_refund_step(
            "I just want a refund",
            {"status": "reason_requested"},
            reason_known=False,
        )
        == "continue_return"
    )


def test_optional_help_and_resolved_issue_paths():
    assert (
        next_refund_step(
            "可以先帮我排查一下",
            {"status": "help_offered"},
            reason_known=True,
        )
        == "try_help"
    )
    assert (
        next_refund_step(
            "已经好了，不用退了",
            {"status": "troubleshooting"},
            reason_known=True,
        )
        == "close_return"
    )


def test_reason_detection_covers_common_fault_and_preference_reasons():
    assert has_reason("S1 Pro 充不上电，我想退货")
    assert has_reason("买错型号了")
    assert has_reason("The item is damaged and I want a refund")
    assert not has_reason("T2080 我要退款")
