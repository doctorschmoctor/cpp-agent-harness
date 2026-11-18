import pytest

from runlib import config, prompts

STATEMENT = """# Parsing is slow

Loading takes too long. Make this faster. You may change
only `src/parse/`; leave every other file as it is. Leave your final change in the working tree of
this checkout.
"""


def write_task(tmp_path, statement):
    d = tmp_path / "T99"
    d.mkdir()
    (d / "task.json").write_text('{"id": "T99", "statement": "statement.md"}')
    (d / "statement.md").write_text(statement)
    return tmp_path


def test_body_drops_title_and_wrapped_deliverable_sentence():
    body = prompts.statement_body(STATEMENT)
    assert not body.startswith("#")
    assert "Leave your final change" not in body
    assert body.endswith("leave every other file as it is.")


def test_body_without_trailing_sentence_is_unchanged_apart_from_title():
    assert prompts.statement_body("# T\n\nMake it faster.\n") == "Make it faster."


@pytest.mark.parametrize("condition,prefix", [("none", ""), ("cpph", "$cpp-perf "), ("pstack", "$poteto-mode "),
                                              ("superpowers", ""), ("mattpocock-skills", "$diagnosing-bugs ")])
def test_prompt_shape_per_condition(tmp_path, condition, prefix):
    p = prompts.build("T99", condition, tasks_dir=write_task(tmp_path, STATEMENT))
    assert p.text.startswith(prefix + "Loading takes too long.")
    assert p.text.endswith("\n\n" + config.UNATTENDED_CLAUSE)
    assert p.text.count("working tree of this checkout") == 1


def test_prompts_identical_except_prefix(tmp_path):
    root = write_task(tmp_path, STATEMENT)
    texts = {c: prompts.build("T99", c, tasks_dir=root) for c in config.CONDITIONS}
    stripped = {t.text[len(t.prefix):] for t in texts.values()}
    assert len(stripped) == 1
    assert texts["none"].sha256 == texts["superpowers"].sha256


def test_every_existing_task_builds():
    for d in sorted(config.TASKS_DIR.glob("T*")):
        if (d / "task.json").exists():
            p = prompts.build(d.name, "cpph")
            assert "Leave your final change" not in p.text
            assert p.text.count(config.UNATTENDED_CLAUSE) == 1
