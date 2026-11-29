# SpriteForge MCP 進捗

基準日: 2026-11-29（`develop`）
Obsidianに本プロジェクトの `TODO.md`・`STATUS.md` は未作成のため、現時点では本書を進捗正本とします。

## 残りの作業（優先度順）

1. Codexからのツール呼び出し確認（着手中）: Claude Code（デスクトップ）からの呼び出しは2026-11-29に確認済み（完了済み欄参照）。Codexは `auth-shell` 経由の `codex exec`（設定モデル `gpt-6.1-sol`）が、ChatGPTアカウントで利用不可（HTTP 400 `model_not_found`）のためツール呼び出し前に失敗（2026-11-29再確認。SpriteForge側の失敗ではない）。利用可能なモデルで、利用上限の解除後に再確認する。以下は経緯: 2026-11-29、Claude Desktopでの401の原因（登録が環境変数 `SPRITEFORGE_MCP_TOKEN` を参照するが、`auth-shell` 外で起動したDesktopには渡らない）を特定し、Claude向け登録を `headersHelper`（接続時に `spriteforge auth-header` がDPAPIからトークンを復号してヘッダーを出力）へ変更。実設定へ再登録後、トークン環境変数なしで `claude mcp get spriteforge-mcp` が `Connected` を確認。残り: 新しいClaude Desktop（Code）セッションから `get_version` を呼び出す確認、Codex（Desktop起動時も環境変数依存のまま）の接続確認。開発環境では登録先が `.venv` 内の実行ファイルのため、インストール後は `configure claude` の再実行が必要。2026-11-29のAI側での確認: 稼働中Daemonへ MCP SDK から `get_version` を呼び出し `{'name': 'SpriteForge MCP', 'version': '0.0.0.0'}` を取得（サーバー側は正常）。Claude CLI（`claude -p`）は未ログイン（`loggedIn: false`）、Codex（`codex exec -m gpt-5.6-sol`）は利用上限（再開 2026-12-03 18:04以降と表示）のため、クライアント経由の呼び出しは未確認。同日、Claude Desktop（Code）からの再接続が `CONNECT_TIMEOUT`（30000ms）で失敗。調査時はCPU使用率100%で、headersHelper（`spriteforge auth-header`）が30秒超でも終わらず、`/health` も約9秒かかった。負荷が下がった時点ではhelperが約3.9秒（うち `spriteforge_mcp.cli`・`clients` のimportが約2.1秒）、`/health` は約1.1秒。高負荷時にhelperの起動が接続の制限時間を超えることが原因と判断（推定。失敗した接続そのものの記録は未取得）。
2. プロジェクト管理機能: DB（永続ストア）の導入。`doctor` のDB項目が未実装表示。
3. 永続ジョブ管理: `jobs_available: false` を解消し、ジョブ登録・状態取得・キャンセルを実装（2に依存）。
4. 画像生成Provider: ピクセルアート・アニメーション生成のMCP Tool群とProvider接続（2・3に依存）。現在のToolは `get_version` のみ。
5. 画像書き出し: 透明PNG・スプライトシート／アトラス出力（4に依存）。
6. 安全な更新適用: `update download`（検証付き保存）と `update apply`（インストール・復旧）、トレイの更新操作の有効化。
7. 配布: WiX ToolsetベースのMSI作成（現状は `dist/` にwheel・sdistのみ）。
8. Obsidianへ `TODO.md`・`STATUS.md` を作成し、横断TODOの正本を移す。

## 完了済み

- CLIによるDaemon管理（start/status/stop、PID再利用）、診断用STDIO、トレイアプリ（a8017cf）
- 認証付きHTTP接続、クライアント設定 configure/unconfigure、auth-shell（d467ba9）
- 設定・コマンド・MCP接続・安全性・依存関係の文書（日英）
- `develop` のGitHubへのpush（2026-11-28、最新 1498d77。Githubie経由。ローカルgitの追跡ブランチは未設定）
- テスト分離（2026-11-28）: テスト時だけMutex名前空間を分離（`SPRITEFORGE_TEST_MUTEX_NAMESPACE`、`tests/conftest.py`）。本番の「データ保存先によらずセッションで1つ」の仕様は維持
- Claude向け認証をheadersHelper方式へ変更（2026-11-29、`auth-header` 追加）
- Claude Codeからのツール呼び出し（2026-11-29）: Claude Code（デスクトップ）のセッションから `get_version` を呼び出し、`{"name":"SpriteForge MCP","version":"0.0.0.0"}` を取得。なお `claude -p`（CLI単体）はOAuth期限切れで未実行
- 実ユーザー設定への登録確認（2026-11-28）: `~/.claude.json`・`~/.codex/config.toml` に所有情報付きで登録済み（`configure --dry-run` で競合なし）

## 検証状況（2026-11-29）

- `uv run pytest -q`: 54 passed（実Daemon稼働中に実行）
- `uv run ruff check src tests`: All checks passed
- headersHelper登録後、トークン環境変数なしで `claude mcp get spriteforge-mcp` が `Connected`
- `codex mcp get spriteforge-mcp`: Streamable HTTPの登録内容を表示（接続自体の確認は未了）
- 稼働中Daemonへの MCP SDK 直接呼び出し: ツール一覧 `get_version`、呼び出し成功（isError: False）

## 進捗率

約20%（基盤：Daemon・認証・クライアント設定・HTTP接続は完了。中核機能のDB・ジョブ・画像生成・書き出し、更新、配布が未着手）。
現在フェーズ「基盤・接続確立」: 約98%（Claude Codeからのツール呼び出しは確認済み。残りはCodexの確認のみ）。
算定根拠: 上記残作業1〜7に対し、基盤部分の完了を工数比で概算した推測値です。
