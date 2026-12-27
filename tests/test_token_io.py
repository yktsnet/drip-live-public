import json

import pytest

from lib import token_io


def test_failed_save_keeps_the_previous_token(monkeypatch, tmp_path):
    path = tmp_path / "token.json"
    monkeypatch.setenv("BROKER_TOKEN_FILE", str(path))
    token_io.save_token({"access_token": "old"})
    with pytest.raises(TypeError):
        token_io.save_token({"access_token": "new", "broken": object()})
    assert json.loads(path.read_text())["access_token"] == "old"
