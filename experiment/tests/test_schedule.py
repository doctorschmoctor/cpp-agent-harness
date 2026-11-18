from runlib import config, schedule


def test_deterministic_and_complete():
    a = schedule.build(list(config.FINAL_TASKS), list(config.CONDITIONS), 2, 541)
    b = schedule.build(list(config.FINAL_TASKS), list(config.CONDITIONS), 2, 541)
    assert a == b and len(a) == len(config.FINAL_TASKS) * len(config.CONDITIONS) * 2
    assert {(s.task, s.condition, s.repeat) for s in a} == \
        {(t, c, r) for t in config.FINAL_TASKS for c in config.CONDITIONS for r in (1, 2)}
    assert schedule.build(list(config.FINAL_TASKS), list(config.CONDITIONS), 2, 542) != a


def test_repeats_in_order_and_positions_balanced():
    slots = schedule.build(list(config.FINAL_TASKS), list(config.CONDITIONS), 2, 7)
    assert [s.repeat for s in slots] == sorted(s.repeat for s in slots)
    for counts in schedule.position_balance(slots).values():
        assert max(counts) - min(counts) <= 1   # 16 blocks over 4 positions
