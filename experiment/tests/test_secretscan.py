import json

from runlib import secretscan


def test_redacts_needles_and_generic_tokens_and_deletes_credential_files(tmp_path):
    auth = tmp_path / "auth.json"
    secret = "rt_" + "A" * 40
    auth.write_text(json.dumps({"tokens": {"refresh_token": secret, "account_id": "short"}}))
    run = tmp_path / "run"
    (run / "codex-home").mkdir(parents=True)
    (run / "codex-home" / "auth.json").write_text("{}")
    (run / "agent.stdout").write_text(f'{{"cmd": "cat auth.json", "out": "{secret}"}}\n')
    jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlc2lnbmF0dXJl"
    (run / "log.txt").write_text(f"Authorization: Bearer {jwt}\nOPENAI_API_KEY=sk-proj-{'x' * 30}\n")
    (run / "clean.txt").write_text("nothing here\n")
    needles = secretscan.needles_from_auth(auth)
    assert secret.encode() in needles and b"short" not in needles
    rep = secretscan.scan_and_redact(run, needles)
    assert rep["deleted_credential_files"] == ["codex-home/auth.json"]
    assert rep["needle_hits"] == ["agent.stdout"]
    assert {h["detector"] for h in rep["generic_hits"]} >= {"jwt", "env_key"}
    assert rep["clean_after_redaction"] is True
    assert secret not in (run / "agent.stdout").read_text()
    assert jwt not in (run / "log.txt").read_text()
    assert secretscan.scan_only(run, needles) == []


def test_missing_auth_file_gives_no_needles(tmp_path):
    assert secretscan.needles_from_auth(tmp_path / "nope.json") == []
    assert secretscan.needles_from_auth(None) == []
