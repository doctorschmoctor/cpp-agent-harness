from runlib import classify
from runlib.classify import Execution


def ex(**kw):
    base = dict(exit_code=0, timed_out=False, token_limit_hit=False, turns_completed=1, turns_failed=0,
                error_messages=[], stderr_tail="")
    base.update(kw)
    return Execution(**base)


def test_usage_limit_is_infrastructure():
    e = ex(exit_code=1, turns_completed=0, turns_failed=1,
           error_messages=["You’ve hit your usage limit. Visit https://chatgpt.com/settings/usage ..."])
    assert classify.classify(e, False) == {"category": "infrastructure", "kind": "rate_limit",
                                           "detail": e.error_messages[0][:500]}


def test_auth_failure_precedes_other_kinds():
    e = ex(exit_code=1, turns_completed=0, error_messages=["unexpected status 401 Unauthorized: refresh_token_reused"])
    assert classify.classify(e, False)["kind"] == "auth"


def test_retry_exhausted_stream_error_is_network():
    e = ex(exit_code=1, turns_completed=0, turns_failed=1,
           error_messages=["Reconnecting... 5/5", "stream disconnected before completion"])
    assert classify.classify(e, False)["kind"] == "network"


def test_transient_reconnect_then_completion_is_not_infrastructure():
    e = ex(error_messages=["Reconnecting... 1/5"])
    assert classify.classify(e, True) == {"category": "completed", "kind": "changed", "detail": None}


def test_model_outcomes():
    assert classify.classify(ex(exit_code=124, timed_out=True, turns_completed=0), True)["kind"] == "timeout"
    assert classify.classify(ex(exit_code=-9, token_limit_hit=True, turns_completed=0), True)["kind"] == "token_limit"
    assert classify.classify(ex(exit_code=1, turns_completed=0, error_messages=["panic in tool"]), False) == \
        {"category": "model", "kind": "agent_error", "detail": "exit 1, turns completed 0, failed 0"}
    assert classify.classify(ex(), False)["kind"] == "no_change"


def test_vm_and_auth_sync_conflict_are_infrastructure():
    e = ex()
    e.vm_error = "VMError: orbctl clone failed"
    assert classify.classify(e, True)["kind"] == "vm"
    e = ex()
    e.auth_sync = "CONFLICT: master and guest copy both changed"
    assert classify.classify(e, True)["kind"] == "auth"


def test_question_detection():
    assert classify.ends_with_question("Which option would you like me to take?")
    assert classify.ends_with_question("I can do A or B. Let me know.")
    assert not classify.ends_with_question("Done. Parsing is 2x faster; tests pass.")
    assert not classify.ends_with_question("")
    assert not classify.ends_with_question(None)


def test_resume_once_only_for_question_without_change():
    q = "Should I proceed with option A?"
    assert classify.should_resume(ex(), False, q, already_resumed=False)
    assert not classify.should_resume(ex(), True, q, already_resumed=False)          # changed
    assert not classify.should_resume(ex(), False, q, already_resumed=True)          # only once
    assert not classify.should_resume(ex(), False, "Done.", already_resumed=False)   # no question
    assert not classify.should_resume(ex(timed_out=True), False, q, already_resumed=False)


def test_rerun_policy_only_infrastructure_bounded():
    assert classify.rerun_decision("model", "timeout", 0, 2)["rerun"] is False
    assert classify.rerun_decision("completed", "changed", 0, 2)["rerun"] is False
    assert classify.rerun_decision("infrastructure", "rate_limit", 1, 2)["rerun"] is True
    assert classify.rerun_decision("infrastructure", "rate_limit", 2, 2)["rerun"] is True
    assert classify.rerun_decision("infrastructure", "rate_limit", 3, 2)["rerun"] is False
    assert classify.rerun_decision("infrastructure", "auth", 1, 2)["stop_batch"] is True


def test_rate_limit_wait_uses_resets_at():
    rl = {"primary": {"used_percent": 100.0, "resets_at": 1000}, "rate_limit_reached_type": "rate_limit_reached"}
    wait, why = classify.rate_limit_wait_s(rl, 900, now=400)
    assert wait == 630 and "resets_at" in why
    assert classify.rate_limit_wait_s(None, 900, now=0) == (900.0, "default wait (no resets_at recorded)")
