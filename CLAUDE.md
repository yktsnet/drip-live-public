# drip-live

## Identity (One-sentence Definition)

汎用部分 = バックテストで検証した戦略をブローカー OpenAPI + systemd timer で無人運転する実弾実行層（参照実装・clone リファレンス）。
固有部分 = 戦略の実値（config JSON）・接続情報（env ファイル）。すべて `DRIP_LIVE_DATA` 側の外部注入でリポ外。

このリポは非公開の本番リポから仕組みだけを反映した写しである。変更は非公開側で行い、ここでは直接作業しない。

フェーズ: **MVP期**。

## Invariants

- コード・ドキュメント・コミットに実ブローカー名・接続先 URL を書かない。接続先は `BROKER_API_BASE` / `BROKER_AUTH_BASE` の env 必須（コード内デフォルト禁止）。
- 戦略定数（TP/SL・閾値・銘柄 ID・ロット）はリポに置かない。`$BT_DYNAMIC_CONFIG` と env の注入のみ。`examples/` は教科書的ダミー値だけ。
- 状態ファイルの書き込みはすべて atomic（`.tmp` → `os.replace`）。`signal.jsonl` / `sent.jsonl` / `halt_log.jsonl` は追記のみ。
- ブローカー API 呼び出しは `lib/broker_client.py`（発注系）と `lib/chart_client.py`（チャート系）経由のみ。両者は標準ライブラリ（urllib）だけで書く。
- `ENABLE_EXEC_REQUESTS` の既定は dry_run（0）。既定値を変えない。

## コマンド

`shell.nix` が PyPI の bt-dynamic を含む再現環境（pip 不要）。

```bash
# テスト
nix-shell --run "PYTHONPATH=. pytest tests -q"

# dry_run デモ（資格情報不要）
nix-shell --run "
  export DRIP_LIVE_DATA=~/drip_live_data MARKET_DATA=~/market_data \
         BT_DYNAMIC_CONFIG=examples/config.json PYTHONPATH=.
  python examples/generate_bars.py && python core/orchestrator.py"
```

Nix を使わない環境（CI 等）は `pip install -r requirements.txt pytest` で同等。

## アーキテクチャの要点

- 判定（`build_signal`、ブローカー非接続）と発注（`sender_gate`、冪等）を分離。間は `signal.jsonl` の受け渡しのみ。
- フェイルセーフは三層: OCO 自動配置（`oco_manager`）・EOD 強制決済（`eod_close`）・キルスイッチ（`halt_check` + `state/halt_flags.jsonl`）。
- systemd timer（`drip-live-service.nix`）が各スクリプトを oneshot で叩く。常駐プロセスなし。

## データフロー

```
fetch_bars ──▶ MARKET_DATA/bars/*.jsonl（5分足・日別ファイル）
                     │ bar_loader
build_signal ── strategy.decide（classify / resolve_entry, config 注入）
                     │ signal.jsonl（追記）
sender_gate ── time_utc 照合（冪等）→ ENABLE_EXEC_REQUESTS ゲート → broker_client
                     │ sent.jsonl（追記）→ 成功時 oco_manager.ensure()
halt_check / eod_close ──▶ force_close（全決済）──▶ halt_log.jsonl / eod.jsonl
token_refresh ──▶ MARKET_DATA/state/tokens/live_current.json（fetch と発注で共有）
```

`DRIP_LIVE_DATA` = このアプリの state/logs/env、`MARKET_DATA` = バーとトークンの共有ルート。リポ内に状態・秘密は持たない。

## 規約

- 全モジュール冒頭に `from __future__ import annotations`。型ヒントは `str | None` 等 PEP 604 スタイル（Python 3.10+ 前提）。
- モジュール冒頭 docstring には設計意図（そのモジュールが守る安全上の制約）を書く。関数レベルは非自明な場合のみ。
- 状態ファイルへの書き込みは必ず `.tmp` に書いてから `os.replace`。直接書き込み・既存行の書き換えは禁止（`signal.jsonl` / `sent.jsonl` / `eod.jsonl` / `halt_log.jsonl` は追記専用）。
- 冪等性はファイル内のキー照合で担保する: `sender_gate` は `time_utc`、`eod_close` は日付キー、`halt_check` は5分スロットキー。処理前に必ず既存記録を照合する。決済の2つは、成功した記録だけを処理済みとみなす。
- パス解決は `lib/paths.py` に一元化。`DRIP_LIVE_DATA`（state/logs/env）と `MARKET_DATA`(bars/tokens) の2ルート以外を参照しない。ハードコードパス禁止。
- 設定・資格情報は env ファイル（`.env.trade.base` → `.env.drip_live` の順、プロセス環境変数が優先）と `$BT_DYNAMIC_CONFIG` の config JSON から注入する。コード内デフォルトに接続先・戦略値を置かない。
- ブローカー API は `lib/broker_client.py`（発注・ポジション）と `lib/chart_client.py`（チャート）のみが呼ぶ。urllib 標準ライブラリのみ。ペイロードのフィールド名はブローカーの REST スキーマに従う（変えない）。
- ドメイン非依存の抽象名を使う: `ax1` = トレンド強度、`ax2` = ボラティリティ、`direction` = 方向オシレーター（バックテストエンジンの規約を踏襲）。具体指標名（ADX/ATR/RSI）を実行層に書かない。
- 例外方針: 発注経路では例外を握りつぶさず記録して失敗として返す。建玉や注文を照会できないときは「無い」とみなさず例外にする。読み取り経路（jsonl パース・フラグ読み込み）は壊れた行をスキップして継続する。
- テストは `tests/test_{module}.py`。一時ディレクトリ + monkeypatch の env 差し替えで書き、ネットワーク・資格情報に依存させない。浮動小数比較は `pytest.approx`。

## 検証手段

PR 前に `nix-shell --run "PYTHONPATH=. pytest tests -q"` を通す（ネットワーク/資格情報不要）。CI（`.github/workflows/ci.yml`）は pip で同じものを回す。実弾経路・systemd 反映の確認は user が行う。
