# MCP接続

[English](MCP_SETUP.md) | 日本語

## 実行方式

ユーザーがCLIまたはトレイでDaemonを起動します。Claude CodeとCodexはStreamable HTTPで
`http://127.0.0.1:8765/mcp` に接続するだけです。通常利用でコマンドやSTDIOの子プロセスを
登録しないでください。AIクライアントを終了してもDaemonは停止しません。

既定（`settings.toml` の `mcp_auth = "none"`）では `/mcp` に認証は不要で、Host・Origin検査を通ったこのPC内からの要求を受け付けます。
`/health` は認証不要、`/status` と `/control/stop` は常にWindows DPAPIで保護したローカルトークンで認証します。
`mcp_auth = "oauth"` にすると、`/mcp` はローカルトークンか、DaemonのOAuth（このPC内で完結）のアクセストークンを必要とし、
OAuthの公開情報・登録・同意画面が有効になります。
MCPには起動・停止のツールを公開しません。HTTP／STDIOで共通のツールは
`get_version`、プロジェクト用の `create_project`・`list_projects`・`get_project`
（プロジェクトは `<データ保存先>/db/spriteforge.sqlite3` と `<データ保存先>/projects/<プロジェクトID>/` に保存）、
素材用の次のツールです。

- `load_sprite`: PNG・GIF・WebP・BMPの画像を、内容を変えずに `<プロジェクト>/assets/source/` へ取り込みます。
  `path`（ローカルドライブ上の絶対パス。ネットワーク上のパスとデバイスパスは拒否）か、
  `data_base64`（`max_request_bytes` の範囲内、既定1 MiB）のどちらか一方を指定します。
  上限は1ファイル32 MiB、1辺8192ピクセル、1コマ16,777,216ピクセル、512コマです。取り込み時に全コマを一度展開して確認し、
  同じプロジェクトに同じ内容を取り込んだ場合は既存の素材を返します。
- `list_assets`: プロジェクトの素材を古い順に一覧します。
- `analyze_sprite`: 1コマ目のサイズ、色モード、透過、不透明部分の範囲、透明の割合、半透明ピクセル数、
  色数（4096色を超える場合はnull）、よく使われている色（最大32色）を返します。

生成用のツールは次のとおりです。

- `generate_sprite`: ドット絵のスプライトを描いてプロジェクトの素材に加える `generate_sprite` ジョブを登録します
  （PNG。2コマ以上はアニメーションPNG）。`prompt` は改行なしの1000文字まで、1辺8〜256ピクセル、
  1〜16コマ、1コマの表示時間 `frame_duration_ms` は20〜1000です。`seed`（0〜2147483647）を省略すると登録時に決めてジョブに保存するため、
  `retry_job` でも同じ画像になります。Providerは `mock`（既定。通信せずに、seedとpromptから左右対称の仮の図形を毎回同じに描く）と
  `pixellab`（[PixelLab](https://www.pixellab.ai) のドット絵生成。`POST /v2/create-image-pixflux` を背景透過で呼び出す）です。
  `pixellab` はpromptをPixelLabへ送信し、利用者のPixelLabアカウントに課金されるため、`mcp_auth = "oauth"`（または `allow_billed_without_auth = true`）で、
  かつ `spriteforge provider set-key pixellab` でAPIトークンを保存した場合だけ受け付けます。1ジョブ1コマで、1辺16ピクセル以上・32×32以上の面積が必要です。
  成功するとジョブの結果に `asset_id`・`provider`・`seed`・`width`・`height`・`frames` が入ります。
  同じプロジェクトで同じ画像になった場合は既存の素材を返します。

書き出し用のツールは次のとおりです（`<プロジェクト>/assets/exports/` に保存し、同じ書き出しを繰り返すと同じファイルを返します）。

- `export_spritesheet`: 1〜64個の素材を1枚の透明PNGに並べ、各コマの位置と表示時間を書いたJSON（Asepriteの配列形式）も出力します。
  `columns`（列数）、`padding`（コマの間隔、0〜64）、`scale`（拡大率、1〜16、ぼかしなし）を指定できます。
  上限は1辺8192ピクセル、合計16,777,216ピクセルです。
- `export_gif`: 1つの素材を、繰り返し再生するGIFで出力します。拡大率を指定できます。1コマ255色までで、
  不透明度が128未満のピクセルは透明になります。
- `inspect_frames`: 素材の全コマを調べます（読み取りのみ）。コマごとに表示時間、見えているピクセルの範囲、
  不透明・半透明のピクセル数、色数、最初の空でないコマにない色の数、同じ内容の前のコマ（`duplicate_of`）、
  全コマの中央値からの横の中心と下端のずれ（`anchor_dx`・`baseline_dy`）を返します。`issues` には
  空のコマ（`empty_frame`）、重複（`duplicate_frame`）、`tolerance_px`（0〜64、既定1）を超える位置ずれ
  （`anchor_drift`・`baseline_drift`）、色の追加（`palette_drift`）、半透明（`semi_transparency`）を挙げます。
  ピクセルの比較だけで、同じキャラクターを描いているかどうかは判定できません。

ジョブ用のツールは次のとおりです。

- `get_job`・`list_jobs`: 状態、進捗、結果、エラーを返します。状態は `queued`、`running`、`succeeded`、`failed`、
  `cancel_requested`、`cancelled`、`interrupted`（サーバーの停止による中断）です。
- `cancel_job`: 待機中のジョブはすぐに取り消します。実行中のジョブは次の確認箇所で止まります。
- `retry_job`: 失敗・取消・中断したジョブを、新しいジョブとして再登録します。

ジョブを実行するのはHTTPのDaemonだけです。STDIOでは確認・取消・再登録ができます。

どのツールにも、同じ動作のCLIコマンドがあります（例: `spriteforge project list`、`spriteforge generate`）。[コマンド](COMMANDS.ja.md) を参照してください。

## クライアント対応状況

2026-11-28時点で、`~/.claude.json` と `~/.codex/config.toml` にユーザー単位の項目を所有情報付きで登録済みです。
configure／unconfigureは、他の項目を保持するユーザー単位のHTTP登録・解除に対応しました。
Codexの既定は `$CODEX_HOME/config.toml` または `~/.codex/config.toml`、Claudeは
`~/.claude.json`（`CLAUDE_CONFIG_DIR` 指定時はその中の `.claude.json`）です。
`--config-path` で明示的に変更できます。
`codex mcp get` ではStreamable HTTPの登録内容を確認できます。
Claude Code（デスクトップ、2026-11-29・2026-12-04）とCodex（`codex exec`、2026-12-04）から `get_version` を呼び出せることを確認しました。
暗号化したトークンファイルをクライアント設定へコピーしたり、トークンを公開したりしないでください。

既定の方式では、どちらのクライアントも接続先URLだけを登録し、許可の操作は不要です。
`mcp_auth` を変えた後は `spriteforge configure codex`（と `configure claude`）を再実行して登録内容を合わせてください。
`oauth` 方式では、Codexは `bearer_token_env_var` で `SPRITEFORGE_MCP_TOKEN` を参照し、ClaudeはOAuthで認証します。初回はClaude Codeの `/mcp` 画面で `spriteforge-mcp` の「Authenticate」を選ぶとブラウザーで
SpriteForgeの同意画面が開くので、自分で始めた接続であることを確認して「許可」を押します。以後はClaudeが
トークンを保存・更新するため、接続のたびにプログラムを起動しません。どちらも実トークンを設定ファイルへ書きません。
以前の版（`headersHelper` 方式）で登録した場合は `spriteforge configure claude` を再実行してください。
以前の方式では接続のたびに `spriteforge-auth-header` を起動しており、Claudeはこれを10秒で打ち切るため、
複数のセッションが同時に起動する高負荷時に「Dynamic Client Registration rejected (HTTP 401)」で失敗していました。
同意画面で「拒否」した場合や同意が10分以内に完了しない場合は、`/mcp` から認証をやり直します。
TOMLのコメントと他の接続項目を保持し、所有元不明または変更済みの競合項目は上書きしません。
所有情報は `<データ保存先>/config/client-registrations.json` に保存します。
登録と解除では同じデータ保存先を使います。対応する所有情報がなければ項目を削除しません。

開発用CLI接続では `spriteforge auth-shell` がDPAPIから復号したトークンを引き継ぐ前面のPowerShellを開きます。
そのPowerShellでクライアントを手動起動します。Daemonは先に起動する必要があり、クライアントは起動しません。
トークンをWindowsのユーザー環境変数へ保存せず、プロセス引数にも含めません。
PowerShellを閉じると、この認証用環境も終了します。起動済みのデスクトップクライアントには、
後から開いたPowerShellの環境変数は引き継がれません。デスクトップへの認証設定と対話接続は未確認です。

形式の根拠：[Codex MCP設定](https://learn.chatgpt.com/docs/extend/mcp) と
[Claude Code MCP設定](https://code.claude.com/docs/en/mcp)（英語）。

SDK統合テストでは2クライアントの同時接続、初期化、ツール一覧、構造化したバージョンの出力、
不明ツールのエラーを検証します。実際のAIアプリ内での検証済みという意味ではありません。

## 問題が起きた場合

WindowsのPowerShellでリポジトリを開き、`uv run spriteforge status`、
`uv run spriteforge doctor`、`uv run spriteforge logs` を使用します。
`running` では検証済みDaemonのPIDと接続先を表示します。`stopped` なら明示的に起動します。
`error` ならログと設定を確認します。CLIはポートを占有するプロセスを強制終了しません。

プロトコルの診断時だけ `uv run spriteforge stdio` を手動実行できます。
この操作はHTTPを起動・停止しません。標準出力はMCP通信専用で、ログは標準エラー出力とファイルです。
