# コマンド

[English](COMMANDS.md) | 日本語

WindowsのPowerShellで、リポジトリ内から `uv sync --locked` を実行した後に使用します。
ソースから実行する場合、各コマンドの先頭へ `uv run` を付けます。
`--data-root <パス>` はサブコマンドより前へ指定します。

| コマンド | 動作 |
| --- | --- |
| `spriteforge start` | 通常ユーザーの独立プロセスを起動、または認証済みの既存Daemonを報告 |
| `spriteforge stop` | 認証付きの正常停止を要求。PIDによる強制終了は実施しない |
| `spriteforge restart` | 停止と多重起動防止の解放を待ち、再起動 |
| `spriteforge status` | 停止・稼働・エラーと、検証した実行情報を返す |
| `spriteforge serve` | 開発用にHTTPを前面実行 |
| `spriteforge stdio` | 明示的な独立STDIO MCP。HTTP Daemonは操作しない |
| `spriteforge logs [--lines 50] [--follow]` | Daemonの直近ログを表示、または追記を監視 |
| `spriteforge doctor` | 設定・保存先・トークン・ポートとDB（スキーマ版・簡易整合性検査。読み取り専用で作成しない）を診断。利用できる画像Providerと、`pixellab` を使えない場合はその理由を表示 |
| `spriteforge provider status\|set-key\|clear-key [pixellab]` | Providerの準備状況を表示、PixelLabのAPIトークンを非表示の入力欄から保存（現在のユーザーのDPAPIで暗号化）、または削除 |
| `spriteforge tray` | Windows通知領域のアプリを起動（コンソールが残る） |
| `spriteforge-tray [--data-root <フォルダー>] [--start-server]` | 同じトレイを、ウィンドウなしのGUI用起動ファイルから起動。`--start-server` は停止中のサーバーも起動（ログオン時に使用） |
| `spriteforge autostart enable\|disable\|status` | 現在のユーザーのログオン時自動起動（タスクスケジューラのタスク）を登録・解除・表示。`disable --only-this-installation`（アンインストーラーが使用）は、このインストール先のトレイを起動する登録だけを削除 |
| `spriteforge tray-exit` | 起動中のトレイに終了を依頼（サーバーは動作を継続。インストーラーが使用） |
| `spriteforge update check` | 公式リリースを取得。既定は安定版のみ |
| `spriteforge update status` | 保存済みの更新パッケージをSHA-256を再確認して表示し、前回のインストール結果も表示 |
| `spriteforge update configure` | 設定ファイルの場所とプレリリース設定を表示 |
| `spriteforge update download` | 新しい版のMSIを公式リリースからダウンロードし、`SHA256SUMS.txt` と照合して `<データ保存先>/updates/` に保存（インストールはしない） |
| `spriteforge update apply` | サーバーを停止し、このコマンドの終了後に保存済みのMSIをインストール（Windowsインストーラーが進行状況を表示し、完了後にトレイが再び起動）。トレイが起動していれば先に終了を依頼（終了しなければ拒否） |
| `spriteforge --version` | 製品のバージョンを表示（MCP: `get_version`） |
| `spriteforge project create <名前> [--description <説明>]`・`project list`・`project get <プロジェクトID>` | プロジェクトの作成・一覧・表示（MCP: `create_project`・`list_projects`・`get_project`） |
| `spriteforge asset load <プロジェクトID> <パス>\|- [--name <名前>]` | ローカルドライブ上の絶対パス、または `-` で標準入力から画像をそのまま取り込む（MCP: `load_sprite` の `path`・`data_base64`） |
| `spriteforge asset list <プロジェクトID>`・`asset analyze <プロジェクトID> <素材ID>` | 素材の一覧、1コマ目の分析（MCP: `list_assets`・`analyze_sprite`） |
| `spriteforge generate <プロジェクトID> <prompt> [--width] [--height] [--frames] [--frame-duration-ms] [--seed] [--provider mock\|pixellab] [--name]` | 生成ジョブを登録。実行は起動中のDaemonが行う（MCP: `generate_sprite`） |
| `spriteforge job get <ジョブID>`・`job list [--project-id] [--state] [--limit]`・`job cancel <ジョブID>`・`job retry <ジョブID>` | ジョブの表示・一覧・取消・再登録（MCP: `get_job`・`list_jobs`・`cancel_job`・`retry_job`） |
| `spriteforge export spritesheet <プロジェクトID> <素材ID>... [--columns] [--padding] [--scale]`・`export gif <プロジェクトID> <素材ID> [--scale]` | JSON付きのPNGシート、または繰り返し再生するGIFを書き出す（MCP: `export_spritesheet`・`export_gif`） |
| `spriteforge inspect <プロジェクトID> <素材ID> [--tolerance-px]` | 全コマを調べる（MCP: `inspect_frames`） |
| `spriteforge configure codex\|claude [--dry-run] [--config-path <ファイル>]` | 他の設定を保持してHTTP接続項目を登録 |
| `spriteforge unconfigure codex\|claude [--dry-run] [--config-path <ファイル>]` | この環境で登録した、変更されていない項目だけを解除 |
| `spriteforge auth-header` | `{"Authorization": "Bearer ..."}` を出力。トークン未作成なら何も出力せず失敗 |
| `spriteforge-auth-header [--data-root <フォルダー>]` | 同じ出力を、標準ライブラリだけを読み込む軽量な入口で行う。ヘッダー出力用コマンドに対応するクライアント向け。`configure claude` は登録しない（ClaudeはOAuthを使う） |
| `spriteforge auth-shell` | DPAPIトークンをそのプロセスの環境変数にだけ渡したPowerShellを明示起動 |

通常の結果は標準出力へJSONで返します。エラーは安全なJSONで標準エラー出力へ返し、終了コード1にします。
内容を扱うコマンド（`project`・`asset`・`generate`・`job`・`export`・`inspect`）は、MCP Toolと同じ処理を同じ上限・エラーメッセージで、
データ保存先に対して直接実行します。Daemonが必要なのは、登録したジョブを実行するときだけです。
Ctrl+Cは130、引数の誤りは2です。STDIOの標準出力はMCP通信専用です。
`logs` はテキスト、`--version` はバージョン文字列を表示します。

稼働状況にはPID、接続先、起動ごとの識別子、稼働時間、ジョブ件数を含みます。
`active_jobs` は実行中、`queued_jobs` は待機中のジョブ件数です。`jobs_available: false` は、ジョブ管理を開始できなかったことを示します（ログを参照）。
サーバーを停止すると実行中のジョブは中断され、待機中のジョブは次回の起動後に実行されます。
起動済みなら再度の `start` は同じPIDと `already_running: true` を返します。
Daemon不在は `stopped`、ポートの占有や認証・識別の失敗は `error` です。無関係なプロセスは終了しません。

`spriteforge start` はDaemonを `pythonw.exe`（WindowsのGUI用実行ファイル）で起動するため、
コンソールや画面上のウィンドウは表示されません。トレイの更新操作は「更新」にまとめています。ソースアーカイブと対応パッケージのないリリースは
ダウンロード・インストールできません。

登録にはクライアントの実行ファイルがPATH上に必要です。解除はクライアント削除後も実行できます。
`--dry-run` は書き込みません。競合、不正形式、登録後に変更された設定は上書きせず失敗します。
設定は原子的に保存し、管理情報の保存に失敗したら元の設定へ戻します。
認証用PowerShellには既存トークンが必要で、Daemonは起動しません。
ユーザー環境変数として永続化せず、PowerShell終了時にその環境を破棄します。
実際のクライアント設定変更は、これらのコマンドの実装とは別の明示的な操作です。
