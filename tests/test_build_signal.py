from core import build_signal


def test_missing_bars_is_failure(broker, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MARKET_DATA", str(tmp_path))
    assert build_signal.main() == 1
    assert "bars data not found" in capsys.readouterr().err
