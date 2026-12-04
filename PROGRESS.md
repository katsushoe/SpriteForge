# SpriteForge MCP 進捗

基準日: 2026-12-04（`develop`）
Obsidianに本プロジェクトの `TODO.md`・`STATUS.md` は未作成です。進捗率と算定根拠の正本は `.local/PROGRESS.md`（Git管理外）で、本書はその要約です。

## 残りの作業（優先度順）

1. プロジェクト管理機能: 2026-12-04にSQLite（`db/spriteforge.sqlite3`、WAL・前方のみの移行・新しい版のファイルは拒否）と、MCP Tool `create_project`・`list_projects`・`get_project`、プロジェクトフォルダー作成、`doctor` のDB診断を実装。2026-12-04 09:00台に `spriteforge restart` でDaemonを新コードへ再起動（pid 5344）し、Claude Code（デスクトップ）から新Tool群（`create_project`・`list_projects`・`get_project`）が見え、`list_projects` が `{"projects":[]}` を返すことを確認。同日、素材の取り込み・解析（`load_sprite`・`analyze_sprite`・`list_assets`、ファイル・辺・画素・コマ数の上限、UNC・デバイスパス拒否）を実装し、`uv run pytest -q` 140 passed・`ruff` 合格、稼働中Daemon（pid 30608）がTool公開。**残りはこの変更（`assets.py`・`test_assets.py` ほか未commit）のcommit・push**。
2. 永続ジョブ管理: `jobs_available: false` を解消し、ジョブ登録・状態取得・キャンセルを実装（1に依存）。
3. 画像生成Provider: ピクセルアート・アニメーション生成のMCP Tool群とProvider接続（1・2に依存）。現在の生成系Toolはなし（公開Toolは `get_version`・プロジェクト3種・素材3種）。
4. 画像書き出し: 透明PNG・スプライトシート／アトラス出力（3に依存）。
5. 安全な更新適用: `update download`（検証付き保存）と `update apply`（インストール・復旧）、トレイの更新操作の有効化。
6. ログオン時自動起動の実機確認: 2026-12-03に `spriteforge autostart enable` で登録したが、2026-12-04の確認では `spriteforge autostart status` が `false`（HKCU Run の値なし）。解除の経緯は未確認（トレイの「Windowsログオン時に起動」の操作などが考えられる）。同日 `spriteforge autostart enable` で再度オンにした（HKCU Run の値あり、タスクマネージャー側の無効化設定 StartupApproved なし）。次回サインイン時にトレイ表示とサーバーの `running` を確認する。急ぎではなく、次回Windowsサインイン時についでに、トレイが表示されサーバーが `running` になることを確認する。配布（MSIで自動起動の初期値を設定）の前に確認できていればよい。
7. 配布: WiX ToolsetベースのMSI作成（現状は `dist/` にwheel・sdistのみ）。MSIでログオン時自動起動の初期値を設定する（`spriteforge autostart enable` 相当。HKCU Runの値 `SpriteForgeMCP` は2026-12-03実装済みで、トレイのメニューからもON/OFF可能）。
8. Obsidianへ `TODO.md`・`STATUS.md` を作成し、横断TODOの正本を移す。

経緯（高負荷時の接続。2026-12-03完了の接続確認の前段）: 2026-11-29、Claude Desktopでの401の原因（登録が環境変数 `SPRITEFORGE_MCP_TOKEN` を参照するが、`auth-shell` 外で起動したDesktopには渡らない）を特定し、Claude向け登録を `headersHelper`（接続時に `spriteforge auth-header` がDPAPIからトークンを復号してヘッダーを出力）へ変更。実設定へ再登録後、トークン環境変数なしで `claude mcp get spriteforge-mcp` が `Connected` を確認。残り: 新しいClaude Desktop（Code）セッションから `get_version` を呼び出す確認、Codex（Desktop起動時も環境変数依存のまま）の接続確認。開発環境では登録先が `.venv` 内の実行ファイルのため、インストール後は `configure claude` の再実行が必要。2026-11-29のAI側での確認: 稼働中Daemonへ MCP SDK から `get_version` を呼び出し `{'name': 'SpriteForge MCP', 'version': '0.0.0.0'}` を取得（サーバー側は正常）。Claude CLI（`claude -p`）は未ログイン（`loggedIn: false`）、Codex（`codex exec -m gpt-5.6-sol`）は利用上限（再開 2026-12-03 18:04以降と表示）のため、クライアント経由の呼び出しは未確認。同日、Claude Desktop（Code）からの再接続が `CONNECT_TIMEOUT`（30000ms）で失敗。調査時はCPU使用率100%で、headersHelper（`spriteforge auth-header`）が30秒超でも終わらず、`/health` も約9秒かかった。負荷が下がった時点ではhelperが約3.9秒（うち `spriteforge_mcp.cli`・`clients` のimportが約2.1秒）、`/health` は約1.1秒。高負荷時にhelperの起動が接続の制限時間を超えることが原因と判断（推定。失敗した接続そのものの記録は未取得）。

## 完了済み

- Codexからのツール呼び出し確認（2026-12-04）: `codex exec -m gpt-5.6-sol`（codex-cli 0.148.0）で `spriteforge-mcp/get_version` を呼び出し `{"name":"SpriteForge MCP","version":"0.0.0.0"}` を取得（認証なし方式、`bearer_token_env_var` なし）。Codexの既定モデル `gpt-6.1-sol` は引き続き HTTP 400 `model_not_found`（Codex側の設定の問題で、SpriteForge側の失敗ではない）

- 新しいClaudeセッションからの呼び出し確認（2026-12-04にも別の新規セッションから `get_version` 成功）: 2026-12-03 21:41にDaemonを新コード（認証なし）で再起動（pid 21288）。トークンなしでMCP SDKから `get_version` 成功、`claude mcp get spriteforge-mcp` は `Connected`。残りは新しいClaude Code（デスクトップ）セッションから `get_version` を呼び出すこと。なお今回のDaemon・トレイはAIのツール実行から起動しており、AIセッションの再起動で終了するおそれがある。23:15の再確認: Daemon（pid 21288）は稼働約93分で継続、`claude mcp get spriteforge-mcp` は `Connected`。21:41より前に接続を始めたClaudeセッションでは、`spriteforge-mcp` が認証待ちのまま表示され、ツールを呼び出せない。23:30、方式変更後に起動した新しいClaude Codeセッションでも認証待ちのままで、`get_version` を呼べなかった。原因: Claude Code 2.1.220は、保存済みOAuth情報（`~/.claude/.credentials.json` の `mcpOAuth` の `spriteforge-mcp|…`）に「トークンなし・OAuthの公開情報あり」の記録があると、接続せず認証待ちとして扱う（実装で確認）。12-03 11:16〜11:20のOAuth時代に作られた記録が残っていた。Daemonはトークンなしの `initialize` に200を返しており、サーバー側は正常。23:35〜23:37にこの記録と認証待ちの一時記録（`mcp-needs-auth-cache.json`）が消え（AIは削除していない。確認時点で `mcpOAuth` に `spriteforge-mcp` の項目なし）、その後、新しいClaude Codeセッションから `get_version` が `{'name':'SpriteForge MCP','version':'0.0.0.0'}` を返した。**この項目は完了**。
- CLIによるDaemon管理（start/status/stop、PID再利用）、診断用STDIO、トレイアプリ（a8017cf）
- 認証付きHTTP接続、クライアント設定 configure/unconfigure、auth-shell（d467ba9）
- 設定・コマンド・MCP接続・安全性・依存関係の文書（日英）
- `develop` のGitHubへのpush（2026-12-03、`8577096` までpush済みを確認。同日SpriteForgeをMoyaiへ登録（Provider: githubie、Repository ID `spriteforge`）し、以降のpushはMoyai経由）
- ウィンドウなしDaemonとトレイの再構成（2026-11-30）: Daemonを `pythonw.exe`（GUI用実行ファイル）で起動し、コンソール・ウィンドウなしのユーザープロセスにした（`runtime.windowless_interpreter`。本人確認は同じフォルダーの python.exe／pythonw.exe の組だけを許可）。トレイを `[project.gui-scripts]` の `spriteforge-tray.exe` で起動できるようにし、メニューをItoguruma・Moyai・Kotodamaと同じ構成（「MCPサーバー」サブメニュー: 状態・状態を確認・起動・停止・再起動、ログ／データフォルダー／設定、更新、SpriteForgeについて、トレイを終了／終了してサーバーを停止）、日英切替、停止・再起動の確認ダイアログ、二重起動時の通知に変更。実環境で Daemon の実行ファイルが pythonw.exe・ウィンドウハンドル0、トレイもウィンドウハンドル0、二重起動防止が働くことを確認
- 高負荷時の接続確認（2026-12-01）: CPU使用率100%（2秒間隔3回とも100%、主な消費はMsMpEng約14%ほか分散）の状態で、再起動したClaude Code（デスクトップ）セッションがspriteforge-mcpへ接続し `get_version` が `{"name":"SpriteForge MCP","version":"0.0.0.0"}` を返した。同じ負荷下で軽量headersHelper（`spriteforge-auth-header.exe`）は直接実行で約2.8〜3.8秒、登録コマンド経由で約4.1〜8.5秒（いずれも接続制限30秒以内）、`claude mcp get spriteforge-mcp` は約10.3秒で `Connected`。人為的な負荷生成は行っていない（既存の高負荷状態で確認）。**訂正（同日）**: この確認は1回の成功で、前提の「制限30秒」は接続全体の制限だった。headersHelperの制限は10秒（Claude Code 2.1.220の実装で確認）で、2026-11-29〜12-01にhelper実行96回中21回が10秒超過で失敗し、「Dynamic Client Registration rejected (HTTP 401)」になっていた。対策としてOAuth方式を実装した（「残りの作業」の1）
- トレイのメニュー目視確認（2026-12-01）: 利用者がメニュー表示（日本語）・停止確認ダイアログ・状態表示を目視で確認し「すべて問題なし」。対象はAIのツールから起動したDaemon（pid 19792）とトレイ（pid 16288）で、利用者自身の起動し直しは行わず、利用者判断で完了とした
- テスト分離（2026-11-28）: テスト時だけMutex名前空間を分離（`SPRITEFORGE_TEST_MUTEX_NAMESPACE`、`tests/conftest.py`）。本番の「データ保存先によらずセッションで1つ」の仕様は維持
- Daemonが記録なしで停止する件の調査（2026-11-29）: 停止記録のない終了は pid 20840（11-28 20:27起動）と pid 28236（11-29 17:52起動、最後のログ 18:03:18）の2回。正常停止した pid 22548 はshutdownログあり。同期間のSystem／Applicationログに再起動・スリープ・ログオフ・pythonのクラッシュ記録なし→外部から強制終了されたと判断。28236はAI（Claude Code）のツール実行から起動しており、停止はClaude Codeセッションの再起動（MCP再接続）と同時期。ジョブオブジェクト説は否定（ツール実行のPowerShellはジョブに属さず、`.venv` の起動用プログラムのジョブは子プロセスを自動的に外す `SILENT_BREAKAWAY_OK` 設定）。結論: AIクライアントのセッション終了時に、そのツールから起動したプロセスが終了させられる可能性が高い（推定。強制終了した主体は未特定）。SpriteForge側のコード修正は行わず、READMEに「Daemonは利用者自身のPowerShellまたはトレイから起動する」旨を追記
- Claude向け認証をheadersHelper方式へ変更（2026-11-29、`auth-header` 追加）
- headersHelperの軽量化（2026-11-29）: 標準ライブラリだけを読み込む専用の入口 `spriteforge-auth-header` を追加（`auth_header.py`、DPAPIは `dpapi.py`、保存先は `locations.py` に分離し既存コードと共有）。実行時間は同条件で約0.8秒→約0.27秒（3回計測）。高負荷時に約3.9秒〜30秒超だったのは主にpydantic・tomlkitのimport（計測時約4.9秒）による。実設定のClaude登録を更新し、`claude mcp get spriteforge-mcp` が `Connected`
- 軽量headersHelperでの新規セッション確認（2026-11-30）: headersHelper軽量化後に起動したClaude Code（デスクトップ）セッションから `get_version` を呼び出し `{"name":"SpriteForge MCP","version":"0.0.0.0"}` を取得（Daemon pid 19792）
- Claude Codeからのツール呼び出し（2026-11-29）: Claude Code（デスクトップ）のセッションから `get_version` を呼び出し、`{"name":"SpriteForge MCP","version":"0.0.0.0"}` を取得。なお `claude -p`（CLI単体）はOAuth期限切れで未実行
- 実ユーザー設定への登録確認（2026-11-28）: `~/.claude.json`・`~/.codex/config.toml` に所有情報付きで登録済み（`configure --dry-run` で競合なし）

## 検証状況（2026-12-04）

- 素材の取り込み・解析（未commit）: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 140 passed（61秒）

- OAuth方式の実装commit前（2026-12-01）: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 84 passed（113秒）

- `uv run pytest -q`: 69 passed（2026-11-30。pythonwで起動したDaemonの起動・接続・停止、トレイのメニュー構成（日英）、停止確認、本人確認の実行ファイル判定を含む）
- `uv run ruff check src tests`: All checks passed
- 再起動後のClaude Code（デスクトップ）セッションから `get_version` 呼び出し成功（2026-11-30）: `{"name":"SpriteForge MCP","version":"0.0.0.0"}`。このときDaemon（pid 19792）は稼働約66分で、AIセッションの再起動後も停止していなかった
- headersHelper登録後、トークン環境変数なしで `claude mcp get spriteforge-mcp` が `Connected`
- `codex mcp get spriteforge-mcp`: Streamable HTTPの登録内容を表示（接続自体の確認は未了）
- 稼働中Daemonへの MCP SDK 直接呼び出し: ツール一覧 `get_version`、呼び出し成功（isError: False）

## 進捗率

62%（2026-12-04時点の8機能の単純平均。`.local/PROGRESS.md` の履歴表と同じ値。12-01は52%）。
「基盤・接続確立」フェーズ: 100%（算定項目21件と算定外の接続確認2件がすべて完了。23/23）。
現在フェーズ「プロジェクト・画像処理」: 80%（SQLite・プロジェクト・画像取込・検査・書出しの5項目中、書出し以外の4件が実装・自動テスト済み。取込・検査は未commit）。
算定根拠: 構成・文書、CLI・HTTP・STDIO、トレイ、AIクライアント設定が各100%、プロジェクト・画像処理80%（4/5）、更新機能17%（1/6）、ジョブ・Provider、Windows配布が各0%。(100×4+80+17+0+0)÷8≒62%。
