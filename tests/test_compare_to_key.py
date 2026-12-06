"""compare_to_key.py as a command: it must not leave an empty ledger file behind when there is no ledger yet."""
import json
import sys

import compare_to_key
import ledger


def run(monkeypatch, path, key):
    monkeypatch.setattr(sys, "argv", ["compare_to_key.py", "--ledger", str(path), "--key", str(key)])
    return compare_to_key.main()


def empty_key(tmp_path):
    key = tmp_path / "answer_key.json"
    key.write_text(json.dumps({"invoices": []}), encoding="utf-8")
    return key


def test_compare_to_key_with_a_missing_ledger_exits_2_says_load_first_and_creates_no_file(tmp_path, monkeypatch, capsys):
    path = tmp_path / "ledger.sqlite"
    code = run(monkeypatch, path, empty_key(tmp_path))
    out = capsys.readouterr().out
    assert not path.exists(), "compare_to_key left an empty ledger file behind; load_curator.py then fails on it"
    assert code == 2
    assert str(path) in out and "load_curator.py" in out, out


def test_compare_to_key_still_runs_on_an_existing_ledger(tmp_path, monkeypatch, capsys):
    path = tmp_path / "ledger.sqlite"
    ledger.create(path).close()
    assert run(monkeypatch, path, empty_key(tmp_path)) == 0
    assert "0 invoices in the key" in capsys.readouterr().out
