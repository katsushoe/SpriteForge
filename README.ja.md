# SpriteForge MCP

[English](README.md) | 日本語

Windows 10/11の通常ユーザーで動作する、ピクセルアート・アニメーション向けMCPサーバーです。
現在はCLIによるDaemon管理、認証付きHTTP接続、診断用STDIO、トレイアプリ、クライアント設定の開発版です。
プロジェクト・素材の管理、永続ジョブ管理、スプライトシートとGIFの書き出しに対応しています。画像生成は、通信せずに仮の図形を描くProviderと、利用者が有効にした場合の有料のPixelLab（1コマのみ）です。

## 開発環境

WindowsのPowerShellで、このリポジトリを開いて実行します。Python 3.11以上とuvが必要です。

```powershell
uv sync --locked
uv run spriteforge --help
uv run ruff check src tests
uv run pytest -q
```

`uv.lock` が直接・間接依存のバージョンを固定します。
初回の `uv sync` はPyPIから依存を取得します。

## 起動・停止

同じPowerShellで次を実行します。管理者権限は不要です。

```powershell
uv run spriteforge start
uv run spriteforge status
uv run spriteforge stop
```

`start` と `status` のJSON出力で `state` が `running`、`stop` で `stopped` なら成功です。
既定のMCP接続先は `http://127.0.0.1:8765/mcp` です。
`start` の再実行は同じPIDを返します。CLI終了後もDaemonは動作を続けます。

Daemonは、ご自身で開いたPowerShellまたはトレイアプリから起動してください。AIクライアントのコマンド実行機能
（例: Claude Codeが実行した `spriteforge start`）から起動したDaemonは、そのクライアントのセッションが再起動したときに、
停止の記録を残さずに終了した例があります。`spriteforge status` が `stopped` を示したら、もう一度起動してください。

## トレイアプリ

```powershell
.\.venv\Scripts\spriteforge-tray.exe
```

`spriteforge-tray.exe` はWindowsのGUI用実行ファイルのため、コンソールウィンドウは開きません
（`uv run spriteforge tray` でも起動できますが、コンソールが残ります）。Daemon自体は常に `pythonw.exe` で、
ウィンドウのないユーザープロセスとして動きます。

メニューは他のローカルMCP製品（Itoguruma、Moyai、Kotodama）と同じ構成で、Windowsの表示言語に合わせて
日本語または英語で表示します。

アイコンの右下のランプは、MCPサーバーの状態を表します（他の製品のトレイと同じ色）。
緑は稼働中、黄は起動中・停止中、赤はエラー、灰色は停止です。最初の状態確認までは表示しません。

| 項目 | 内容 |
|---|---|
| MCPサーバー | 状態（実行中はPID・接続先・稼働時間・ジョブ件数）、状態を確認、起動、停止、再起動 |
| ログを開く／データフォルダーを開く／設定... | Daemonのログ、データフォルダー、`settings.toml` を開く |
| Windowsログオン時に起動 | チェックの付け外しで、Windowsへのログオン時にトレイとサーバーを自動起動するかを切り替え |
| 更新 | 更新を確認、リリースノート、更新をダウンロード（新しい版のMSIが公開されている場合に有効。`SHA256SUMS.txt` と照合して保存し、インストールはしない）。インストールして再起動（検証済みのパッケージを保存すると有効。確認の後、サーバーを停止してWindowsインストーラーでインストールし、再び起動）。起動時と `update_check_hours` ごとに自動で確認 |
| SpriteForgeについて | バージョンとデータフォルダー |
| トレイを終了／終了してサーバーを停止 | 「トレイを終了」はDaemonを止めません。もう一方は先にDaemonを停止します |

Daemonの実行中に「停止」「再起動」「終了してサーバーを停止」を選ぶと、SpriteForgeを使うCodexとClaude Codeの
すべてのセッションが切断されるため、確認のダイアログが表示されます。トレイを二重に起動した場合は、
既に起動している旨を表示して終了します。

「Windowsログオン時に起動」は、タスクスケジューラのタスク `SpriteForgeMCP_Logon-<ユーザーのSID>` を追加・削除します。
タスクは現在のユーザーのログオン時だけ、管理者権限なしで `spriteforge-tray.exe --start-server` を実行し、
サーバーが停止していれば起動します。エクスプローラーには依存しません（0.1.0.0までのレジストリの `Run` への登録は、
サインイン中にエクスプローラーが異常終了すると実行されませんでした）。以前の登録が残っている場合は、
トレイの起動時にタスクへ移します。同じ設定は
`spriteforge autostart enable|disable|status` でも変更できます。
更新は、トレイが新しい版を通知した後、「更新をダウンロード」で検証して保存し、「インストールして再起動」で適用します。

## インストーラー

`packaginguild-msi.ps1` で、管理者権限の要らないユーザー単位のMSI（WiX Toolset 7）と `SHA256SUMS.txt` を
`distelease` に作成します。インストール先は `%LOCALAPPDATA%\Programs\SpriteForgeMCP` で、初回のインストールで
ログオン時の自動起動を有効にしてトレイを起動します。アップグレードとアンインストールでは先にトレイを終了し
サーバーを停止します。アップグレードは自動起動の設定を保持し、アンインストールはプログラムと自分の自動起動の登録を
削除しますが、データフォルダーは残します。

## 文書

- [設定](CONFIG.ja.md)
- [コマンド](COMMANDS.ja.md)
- [MCP接続](MCP_SETUP.ja.md)
- [依存関係](PACKAGES.md)（英語）
- [安全性](SECURITY.md)（英語）

Windows Serviceや管理者権限を必要とする処理はありません。
Claude CodeとCodexは既に起動しているHTTP Daemonへ接続するクライアントとして利用します。
configure／unconfigureは他の設定を保持し、トークンを含まないHTTP接続項目だけを登録します（既定では接続先URLだけで、`/mcp` は認証不要。`mcp_auth = "oauth"` でOAuth認証に切り替え可能）。
auth-shellは手動起動したPowerShellへ認証情報を渡し、平文トークンを保存しません。詳細はMCP接続文書を参照してください。
ユーザー設定への登録は済んでいます。ツール呼び出しはClaude Codeで確認済み、Codexでは未確認です。AIクライアントの設定に、Daemonを起動するコマンドを登録しないでください。
