# SpriteForge MCP 進捗

基準日: 2026-12-05（`develop`）
Obsidianに本プロジェクトの `TODO.md`・`STATUS.md` は未作成です。進捗率と算定根拠の正本は `.local/PROGRESS.md`（Git管理外）で、本書はその要約です。

## 残りの作業（優先度順）

1. 配布: WiX ToolsetベースのMSI作成（現状は `dist/` にwheel・sdistのみ）。MSIでログオン時自動起動の初期値を設定する（`spriteforge autostart enable` 相当。HKCU Runの値 `SpriteForgeMCP` は2026-12-03実装済みで、トレイのメニューからもON/OFF可能）。更新の適用（`update apply`）は実装済みで、MSIのアップグレード（同じUpgradeCodeでのMajorUpgrade、インストール先を固定）とトレイ・CLIのファイルの置換を、実際のMSIで確認する。
2. CLIの対応方針: プロジェクト・素材・生成・書き出しはMCP Toolだけで、CLIにコマンドがない。共通規則（MCPとCLIの対称）に合わせてCLIを追加するか、例外とするかを利用者が決める。
3. Codexの接続方針: 2026-12-05に `mcp_auth = "oauth"` へ切り替えたため、Codexは環境変数 `SPRITEFORGE_MCP_TOKEN` が必要になり、Codex Desktop（環境変数を受け取れない）からは接続できない。`spriteforge auth-shell` から起動したCodexだけが使える。CodexもOAuthで接続できるか確認するか、この制限を受け入れるかを利用者が決める。
4. Claudeデスクトップ版からのOAuth認証: デスクトップ版は戻り先に `claude://claude.ai/mcp-auth-callback/sdk` を使って登録しようとし、Daemonが「http://localhost・127.0.0.1以外は不可」としてHTTP 400で拒否している（12-03 11:20のClaudeのMCPログで確認）。今はターミナル版で取得したトークンを共用して接続できているが、更新トークン（30日）が切れるとターミナル版での再認証が必要。`claude://` の戻り先を許可するかを利用者が決める。
5. Obsidianへ `TODO.md`・`STATUS.md` を作成し、横断TODOの正本を移す。

経緯（高負荷時の接続。2026-12-03完了の接続確認の前段）: 2026-11-29、Claude Desktopでの401の原因（登録が環境変数 `SPRITEFORGE_MCP_TOKEN` を参照するが、`auth-shell` 外で起動したDesktopには渡らない）を特定し、Claude向け登録を `headersHelper`（接続時に `spriteforge auth-header` がDPAPIからトークンを復号してヘッダーを出力）へ変更。実設定へ再登録後、トークン環境変数なしで `claude mcp get spriteforge-mcp` が `Connected` を確認。残り: 新しいClaude Desktop（Code）セッションから `get_version` を呼び出す確認、Codex（Desktop起動時も環境変数依存のまま）の接続確認。開発環境では登録先が `.venv` 内の実行ファイルのため、インストール後は `configure claude` の再実行が必要。2026-11-29のAI側での確認: 稼働中Daemonへ MCP SDK から `get_version` を呼び出し `{'name': 'SpriteForge MCP', 'version': '0.0.0.0'}` を取得（サーバー側は正常）。Claude CLI（`claude -p`）は未ログイン（`loggedIn: false`）、Codex（`codex exec -m gpt-5.6-sol`）は利用上限（再開 2026-12-03 18:04以降と表示）のため、クライアント経由の呼び出しは未確認。同日、Claude Desktop（Code）からの再接続が `CONNECT_TIMEOUT`（30000ms）で失敗。調査時はCPU使用率100%で、headersHelper（`spriteforge auth-header`）が30秒超でも終わらず、`/health` も約9秒かかった。負荷が下がった時点ではhelperが約3.9秒（うち `spriteforge_mcp.cli`・`clients` のimportが約2.1秒）、`/health` は約1.1秒。高負荷時にhelperの起動が接続の制限時間を超えることが原因と判断（推定。失敗した接続そのものの記録は未取得）。

## 完了済み

- 更新の適用と定期確認（2026-12-06）: `spriteforge update apply` とトレイの「インストールして再起動」（検証済みのパッケージを保存すると有効。確認ダイアログあり）。保存済みMSIのSHA-256を再確認し、Daemonを停止（実行中のジョブは `interrupted`）してから、`<データ保存先>/updates/apply-update.ps1` （固定内容のPowerShellの補助スクリプト）を切り離して起動する。補助スクリプトは呼び出し元（CLI・トレイ）の終了を待ち、もう一度SHA-256を確認し、`%SystemRoot%\System32\msiexec.exe /i <MSI> /passive /norestart` を詳細ログ付きで実行し、結果を `apply-result.json` に記録して、トレイを `--start-server` 付きで再起動する。失敗・取消時はWindowsインストーラーが元の版に戻し、トレイが次の起動時に一度だけ失敗を知らせる。CLIはトレイの起動中は拒否する（ファイルが使用中のため）。トレイは起動時と `update_check_hours`（既定24時間、0で停止）ごとに更新を確認し、新しい版を一度だけ通知する（自動のダウンロード・インストールはしない）。Windows PowerShell 5.1がPowerShell 7のモジュールを読み込んで`Get-FileHash` が失敗する問題をテストで見つけ、.NETで直接ハッシュを計算し、起動時に `PSModulePath` を外すよう修正。`uv run pytest -q` 全件合格・ruff合格（補助スクリプトは偽のインストーラーで成功・失敗1603・ハッシュ不一致を実行して確認）。MSIがまだないため、実際のインストールは未確認
- 更新の検証付き保存（2026-12-06）: Windowsの配布規則（WiX MSI）に合わせ、更新パッケージ名を `SpriteForge-<版>-windows-x64.msi` に変更。`spriteforge update download` とトレイの「更新をダウンロード」（更新の確認で新しい版のMSIと `SHA256SUMS.txt` が公式リリースにある場合だけ有効）が、公式リリースの `/releases/download/<タグ>/` からMSIとSHA-256一覧を取得し、リダイレクトは手動で最大5回・HTTPSのみ・`github.com` とGitHubのリリース保存先だけ許可、一覧は64KiB・MSIは300MiBまで。書き込みながらハッシュを計算し、一覧の値と一致した場合だけ `<データ保存先>/updates/` に保存して `staged.json` を記録（不一致・制限超過・許可外の転送先では何も残さない）。`update status` は保存済みファイルのSHA-256を再確認する。インストール（`update apply`）はMSIがまだないため明示的に失敗する。SHA-256一覧は同じリリースにあるため、通信・保存中の破損や差し替えは検出できるが、リリース自体の改ざんは検出できない（署名は2で扱う）。`uv run pytest -q` 全件合格・ruff合格（MockTransportで成功・ハッシュ不一致・許可外の転送先・サイズ超過・一覧の不備・一覧なし・非公式URL・古い版・トレイ操作を検証）。実リリースがないため実ダウンロードは未確認
- コマの検査（2026-12-06）: MCP Tool `inspect_frames`（読み取りのみ）。全コマの表示時間、見えている範囲、不透明・半透明のピクセル数、色数、最初の空でないコマにない色の数、重複（`duplicate_of`）、中央値からの横の中心・下端のずれを返し、`issues` に空のコマ・重複・位置ずれ（`tolerance_px` 0〜64、既定1）・色の追加・半透明を挙げる。途中だった実装のテスト2件の失敗は、テストの画像の余分な1ピクセルが端にあり範囲の中心・下端を実際に動かしていたためで、検出は正しかった（テストの画像を修正）。`uv run pytest -q` 221 passed・ruff合格。Daemonを再起動（pid 25624）し、Claude Code（デスクトップ）から検証用プロジェクトのMock 4コマ素材を検査: 4コマ各100ms、位置ずれなし（1ピクセルの上下は許容範囲内）、コマごとに色相を変える仕様どおり `palette_drift` [1,2,3]
- 実画像Provider（PixelLab）とOAuthの修正（2026-12-05、463985c・9c28a67、Moyai経由でpush済み）: 利用には `mcp_auth = "oauth"` と、利用者によるAPIトークンの保存（`spriteforge provider set-key pixellab`）が必要。現在の設定は認証なし。OAuthのサインイン失敗は2026-12-05に原因を特定して修正済み（9c28a67、Moyai経由でpush済み）: 同意画面の `Referrer-Policy: no-referrer` により、ブラウザーが「許可」の送信に `Origin: null` を付け、Daemonの送信元検査が403で拒否していた（12-02・12-03に動的登録だけ記録されトークン発行がなかったのはこのため）。`same-origin` へ変更し、OAuth有効の検証用Daemon（ポート8799、別のデータ保存先）で、内蔵ブラウザーから同意→コード受領→トークン発行200→トークン付き `/mcp` 200（トークンなしは401）を確認。`uv run pytest -q` 215 passed。同日、本番の設定に `mcp_auth = "oauth"` を追加し（変更前の設定はAIのscratchpadに保存）、`spriteforge configure claude`・`configure codex` を再実行（ClaudeはURLのみ、Codexは `bearer_token_env_var = "SPRITEFORGE_MCP_TOKEN"`）、Daemonを再起動（pid 10616）。トークンなしの `/mcp` は401、`claude mcp get spriteforge-mcp` は「! Needs authentication」。デスクトップ版の `/mcp` 画面ではブラウザーが開かず認証できなかった（接続ログは「Redirection handling is disabled, skipping redirect」）。10:13、利用者がターミナル版Claude Code（2.1.220、`E:\Workspace\Projects\SpriteForge` で起動）の `/mcp` から認証し、Daemonログに「OAuth consent granted: Claude Code」、`claude mcp get spriteforge-mcp` は `Connected`。同日、利用者が `spriteforge provider set-key pixellab` でAPIトークンを保存（`provider status` は `available: ["mock","pixellab"]`）。稼働中Daemonへローカルトークン付きのMCP SDKから、検証用プロジェクト「動作確認（Mock生成）」に `generate_sprite`（`provider: pixellab`、64×64、seed 1234、「small knight with a blue cape, side view」）を1回実行し、ジョブ `succeeded`。`analyze_sprite` で64×64 RGBA・透過あり（透明の割合約76%、不透明範囲 [13,7,47,57)、21色）、画像も目視で青いマントの騎士を確認。**PixelLabでの実生成は確認済み**。19:59以降の新しいClaude Code（デスクトップ）セッションからOAuthで `get_version` が `{"name":"SpriteForge MCP","version":"0.0.0.0"}` を返すことを確認。注意: Codex Desktopは環境変数を受け取れないため、OAuth方式では `auth-shell` から起動したCodex以外は接続できない。
- ログオン時自動起動の実機確認（2026-12-05）: Windowsを19:42に起動しサインイン後、19:58:43にHKCU Runの登録コマンド（`spriteforge-tray.exe --start-server`）でトレイが起動し、19:59:36にサーバー（pid 17928）が起動して `running`。手動起動なし
- PixelLab対応（2026-12-05）: 有料の画像生成サービスPixelLabのProvider（1ジョブ1コマ、背景透過）と、APIトークンを管理する `spriteforge provider`。公開API仕様（`/v2/openapi.json`）と、リクエスト・寸法・応答・エラー番号の一致を確認
- トレイの確認ボタン修正（2026-12-05、6458e7f、Moyai経由でpush済み）: 確認ダイアログのボタンがクリックに反応しない不具合を修正し、テストを追加。同日、利用者がトレイの「MCPサーバー」→「停止」の確認ダイアログで「いいえ」がクリックに反応することを目視で確認し、その後もDaemon（pid 20288）は `running`
- 画像書き出し（2026-12-05、1e16563、Moyai経由でpush済み）: MCP Tool `export_spritesheet`（透明PNGとコマ位置・表示時間のJSON）と `export_gif`。保存先は `<プロジェクト>/assets/exports/`。同日 `spriteforge restart` でDaemonを再起動（pid 20288）し、Claude Code（デスクトップ）から検証用プロジェクト「動作確認（Mock生成）」の4コマ素材を書き出し、Pillowで検証: シート 131×32 RGBA（padding 1）・JSON 4コマ各100ms、GIF 64×64（scale 2）・4コマ・無限ループ
- Mock Providerと生成Tool（2026-12-04）: MCP Tool `generate_sprite`（ジョブ種別 `generate_sprite`、1辺8〜256、1〜16コマ、seed省略時は登録時に決定して保存）、通信なしで決定的な左右対称のドット絵を描く `mock` Provider、2コマ以上はAPNGで素材へ登録、`doctor` の `providers`。Daemon再起動（pid 25384）後、Claude Code（デスクトップ）から検証用プロジェクト「動作確認（Mock生成）」で4コマ生成ジョブが `succeeded`、`analyze_sprite` で4コマ・RGBA・4色を確認。範囲外の `width` はエラーで拒否
- 永続ジョブ管理（2026-12-04、1b54625、Moyai経由でpush済み。同日 `spriteforge restart` でDaemonを再起動（pid 8296）し、`/status` が `jobs_available: true`、Claude Code（デスクトップ）から `get_job`・`list_jobs`・`cancel_job`・`retry_job` が見え、`list_jobs` が `{"jobs":[]}` を返すことを確認）: SQLiteのスキーマ3、状態遷移、待機上限100件、進捗、取消、再登録、Daemon再起動後の復旧、MCP Tool `get_job`・`list_jobs`・`cancel_job`・`retry_job`、`/status` の実件数と `jobs_available`
- プロジェクト・素材管理（2026-12-04、64ee763・e5cf2fd、Moyai経由でpush済み）: SQLite（`db/spriteforge.sqlite3`、WAL・前方のみの移行・新しい版のファイルは拒否）、MCP Tool `create_project`・`list_projects`・`get_project`、`doctor` のDB診断、素材の取り込み・解析 `load_sprite`・`analyze_sprite`・`list_assets`（ファイル・辺・画素・コマ数の上限、UNC・デバイスパス拒否）。`uv run pytest -q` 140 passed・`ruff` 合格、稼働中Daemon（pid 30608）が7つのToolを公開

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

## 検証状況（2026-12-05）

- PixelLab対応: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 214 passed（827秒。通信は模擬）
- push前（6458e7f）: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 183 passed（177秒）

- 画像書き出し: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 181 passed（211秒）
- Mock Provider・`generate_sprite`: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 175 passed（90秒）
- 永続ジョブ管理: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 152 passed（542秒。テスト用の一時フォルダーがあるE:のディスク同期が約162msと遅い。C:は約6ms）
- 素材の取り込み・解析（commit e5cf2fd前）: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 140 passed（61秒）

- OAuth方式の実装commit前（2026-12-01）: `uv run ruff check src tests` All checks passed、`uv run pytest -q` 84 passed（113秒）

- `uv run pytest -q`: 69 passed（2026-11-30。pythonwで起動したDaemonの起動・接続・停止、トレイのメニュー構成（日英）、停止確認、本人確認の実行ファイル判定を含む）
- `uv run ruff check src tests`: All checks passed
- 再起動後のClaude Code（デスクトップ）セッションから `get_version` 呼び出し成功（2026-11-30）: `{"name":"SpriteForge MCP","version":"0.0.0.0"}`。このときDaemon（pid 19792）は稼働約66分で、AIセッションの再起動後も停止していなかった
- headersHelper登録後、トークン環境変数なしで `claude mcp get spriteforge-mcp` が `Connected`
- `codex mcp get spriteforge-mcp`: Streamable HTTPの登録内容を表示（接続自体の確認は未了）
- 稼働中Daemonへの MCP SDK 直接呼び出し: ツール一覧 `get_version`、呼び出し成功（isError: False）

## 進捗率

83%（2026-12-06時点の8機能の単純平均。`.local/PROGRESS.md` の12-04の履歴は77%、12-01は52%）。
「基盤・接続確立」フェーズ: 100%（算定項目21件と算定外の接続確認2件がすべて完了。23/23）。
「プロジェクト・画像処理」フェーズ: 100%（SQLite・プロジェクト・画像取込・検査・書出しの5/5）。
現在フェーズ「更新・配布」: 40%（更新機能4/6とWindows配布0/4の計4/10）。
算定根拠: 構成・文書、CLI・HTTP・STDIO、トレイ、AIクライアント設定が各100%、プロジェクト・画像処理100%（5/5）、ジョブ・Provider100%（5/5）、更新機能67%（公式情報取得・分類、検証保存、helper、定期確認の4/6。残りの切替と復旧は、Windowsインストーラーの動作に任せる実装まで済んでおり、実MSIでの確認が必要）、Windows配布0%。(100×6+67+0)÷8≒83%。
