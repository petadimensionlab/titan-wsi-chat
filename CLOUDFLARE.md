# Cloudflare Network, Tunnel & Access

**日本語**　公開モードのデモは合成データと、明示的に追加した検証済み PanNuke サンプルを扱います。研究フォルダを使う場合は Access 検証と `TITAN_PUBLIC_DATA=1` が必要です。Cloudflare 経由では画像タイル、質問、応答がネットワークを通ります。オフライン用途ではトンネルを起動しないでください。許可した利用者全員がそのプロセスの全データとレポートにアクセスできます。患者データを使う前に所属機関の規程、契約、権限、保存・ログ設定を確認し、認可済みのデータだけを隔離してください。

**English**　The public origin requires either `--demo` or an explicitly enabled research data root with `TITAN_PUBLIC_DATA=1` and Access verification. Traffic including tiles and chat traverses Cloudflare. All allowed users can access the entire dataset and reports served by this process. Check institutional approval, data processing terms, logging and retention before considering any real data. Use an isolated data root. For offline work, leave the tunnel off.

1. Cloudflare 管理のドメインと cloudflared を用意し、Zero Trust → Access で Self-hosted アプリを先に作成。ホスト全体を保護し、指定したメールまたはグループのみ Allow、IdP で MFA を要求。Bypass や Everyone は使わない。Cache Rules でこのホストのキャッシュを常にバイパス。
   Create a [self-hosted Access application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/) covering the entire hostname before routing. Allow only named identities with MFA at the IdP. No bypass. Disable caching for the host.
2. 下記はローカル管理の名前付き Tunnel。設定例の UUID、認証ファイル絶対パス、ホスト、チーム名、アプリ AUD を実値に置換。秘密ファイルはホーム内に保管。
   Create a [locally managed tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/). Replace all placeholders in the copied config. Keep credentials in your home directory.

```sh
cloudflared tunnel login
cloudflared tunnel create titan-viewer
cp cloudflared.example.yml ~/.cloudflared/titan.yml
# Edit ~/.cloudflared/titan.yml before continuing
cloudflared tunnel --config ~/.cloudflared/titan.yml ingress validate
```

3. アプリ側でも Access JWT を検証。TEAM_SLUG はチームのサブドメイン部分。以下を実値に変更。
   Set the matching hostname, team slug and Access application audience. The app verifies signed Access tokens using the team's public keys. Keep the host override in the tunnel config.

```sh
export TITAN_PUBLIC_HOST=viewer.example.org
export TITAN_ACCESS_TEAM=TEAM_SLUG
export TITAN_ACCESS_AUD=ACCESS_APP_AUD
./run_viewer.sh --demo
```

4. 別ターミナルで確認してから接続。未認証で画像や API が見えた場合は直ちに停止。
   In another terminal confirm local rejection, route DNS and run the tunnel. Check that anonymous requests to / and /api/slides require Access, disallowed identities fail and permitted identities see only the demo. Stop with Ctrl+C if any check fails. Never expose Ollama, use a quick tunnel, or forward inbound ports.

```sh
curl -i http://127.0.0.1:8700/api/slides   # expect 403
cloudflared tunnel route dns titan-viewer viewer.example.org
cloudflared tunnel --config ~/.cloudflared/titan.yml run titan-viewer
```

研究フォルダの TITAN 結果を Access 経由で公開する場合、Mac版の `connect` に `--data /absolute/path/to/research-root` を付けます。アプリ側は `TITAN_PUBLIC_DATA=1` の時だけ Access 検証下でローカル cohort を読みます。Access の Allow 対象とメール許可リスト（`TITAN_ACCESS_EMAILS_FILE`）を先に確認してください。
To serve research results behind Access, pass `--data /absolute/path/to/research-root` to the macOS `connect` helper. The app loads local cohorts in public mode only with `TITAN_PUBLIC_DATA=1` and Access verification. Confirm the Access allow list and `TITAN_ACCESS_EMAILS_FILE` first.

ローカルに戻すにはトンネルとサーバーを停止し、環境変数を解除して再起動します。To return to local mode stop both processes, unset all three variables and restart.

## Mac のログイン時に起動 / Start at macOS login

ビルド済みのアプリと .venv、cloudflared が必要です。上記の手動起動の代わりに、手順1と2で準備した Access アプリと名前付き Tunnel を使用します。DNS は手順4の route dns で設定します。下のホスト、チーム、AUD、UUID は実値に置き換えてください。ホスト全体の Access 保護とキャッシュ除外を先に設定してください。許可ポリシーがない場合、ログイン後も拒否されます。

The helper registers per-user LaunchAgents for the origin and tunnel, with optional Strata and Irodori TTS jobs. It runs an origin on 127.0.0.1 port 8710, checks for HTTP 403 on anonymous requests and starts the connector. Configure the Cloudflare account, Access policies, cache rules and DNS separately. Use only one instance of this helper per user. The existing local app on 8700 remains independent.

```sh
# Optional preflight. Stop the connector and reject all users.
.venv/bin/python mac_cloudflare.py lock --host viewer.example.org
# Install or update both jobs with a configured Access application.
.venv/bin/python mac_cloudflare.py connect --host viewer.example.org --team TEAM_SLUG --aud ACCESS_APP_AUD --tunnel TUNNEL_UUID
# Optional narration service. The existing origin and connector keep running.
.venv/bin/python mac_cloudflare.py start-irodori --irodori-dir /absolute/path/to/Irodori-TTS-Server
# Inspect the jobs. Do not publish the environment or local logs.
launchctl print "gui/$(id -u)/org.titanviewer.pathology.origin"
launchctl print "gui/$(id -u)/org.titanviewer.pathology.tunnel"
curl -I http://127.0.0.1:8710/api/slides
curl -I https://viewer.example.org/api/slides
# Stop all managed jobs and remove their login items. DNS and Access remain configured.
.venv/bin/python mac_cloudflare.py stop
```

ログアウト、電源オフ、スリープ、ネットワーク断の間は配信できません。ログイン時に再起動します。プロジェクトの移動後は connect を再実行します。設定とログは ~/.cloudflared、起動項目は ~/Library/LaunchAgents に保存します。公開版は既定では定型回答のみです。下記の設定で Ollama を選べます。知識グラフ検索、VectorCraft ZIP、Mac アプリ起動、RNA 解析、Colab、文献調査、翻訳、Open WebUI 連携はローカル版専用です。

The Mac must stay logged in, awake and connected. Re-run connect after moving the project. Public chat uses templates unless a local model option below is enabled. Knowledge graph queries, native apps, VectorCraft ZIP, RNA, Colab, research, translation and Open WebUI are unavailable from the public origin.

## Ollama をサーバー側で呼び出す / Server-side Ollama

Linuxは [Docker Compose の Cloudflare 手順](LINUX.md#cloudflare-access) を使用します。macOSの既存環境では connect コマンドに `--ollama MODEL` を追加します。先にローカルOllamaにモデルを取得します。公開用ビューアは同じホスト内のOllamaを使用し、サーバーで指定したモデルでテキストのみ受け付けます。公開サーバーでモデルの指定がない場合は、チャット欄から記録済み指標の定型回答を利用できます。ブラウザーにはOllamaを公開しません。Strataを使用する既存手順には `--strata MODEL` も残しています。

For Linux, see [Docker deployment](LINUX.md#cloudflare-access). For the legacy macOS helper, append `--ollama MODEL` to `connect`. Pull the local model first. Access authenticates the viewer, which sends text to the fixed model. Keep Ollama off the public network.

## 許可する利用者 / Allowed users

利用後はビューアの右上にある「ログアウト」を押してください。Cloudflare Accessのセッションを終了します。ボタンが見えない場合は、ビューアと同じホストの `/cdn-cgi/access/logout` を開くとログアウトできます。

Cloudflare Zero Trustの **Access → Applications → 対象アプリ → Policies** で、Allowポリシーの **Include → Emails** に管理者が承認したアドレスを個別に追加します。ドメイン全体やEveryoneの許可は使いません。ログイン方法にOne-time PINを有効にすると、初回の利用者も自分のメールに届くコードでログインできます。

利用者が自分でパスワードを設定する構成では、Cloudflare Accessにメール確認付きのOIDC IDプロバイダーを接続し、IDプロバイダーで登録とパスワード再設定を管理します。Access側のメール許可リストはその場合も適用します。

アプリでも署名検証済みのJWTのメールを照合する場合は、公開ビューアに `TITAN_ACCESS_EMAILS_FILE` を指定できます。UTF-8のファイルに1行1アドレスを書き、Gitの外に保管します。Dockerではファイルを読み取り専用でマウントします。この設定を使う場合は、Accessとアプリの両方で同じアドレスを許可し、変更後は許可済みと未許可のアカウントで確認します。

Add approved addresses individually under **Access → Applications → Policies → Allow → Include → Emails**. The built-in One-time PIN provider sends a login code to the verified address. For password-based self-registration, connect an OIDC provider with verified email and keep the same Access policy. Optionally mount a local line-by-line allowlist via `TITAN_ACCESS_EMAILS_FILE` for the viewer's signed-token check.

## 参照画像と改善リクエスト / Samples and feedback

[README](README.md) の手順で参照画像を準備し、connect に `--pannuke` を追加すると、固定 SHA-256 に一致する画像3枚と注釈が読み込まれます。通常の患者データは探索しません。利用者は ZIP 形式で取得できるため、非商用研究とデータの利用条件を確認してください。

改善リクエストはサーバーの `~/Library/Application Support/TITAN Viewer/feedback` に保管されます。Telegram通知には、BotFatherで管理するボットのトークンファイルと、管理者が指定した数値チャットIDを設定します。既存のHermesボットも使用できます。個人チャットに送る場合は受信者がボットの「開始」を押します。グループならボットを追加し、投稿権限を確認します。

```sh
export TITAN_TELEGRAM_BOT_TOKEN_FILE="$HOME/.cloudflared/titan-telegram-token"
export TITAN_TELEGRAM_CHAT_ID=123456789
```

トークンだけを書いた非公開ファイルを用意し、パスと通知先を設定してビューアを再起動します。既存のMac公開版を `mac_cloudflare.py connect` で起動する場合は、その前に設定します。Macのネイティブ起動では、専用ファイルに代えて `TITAN_TELEGRAM_HERMES_ENV_FILE` にHermesの `.env` のパスを指定できます。読み取る設定項目は `TELEGRAM_BOT_TOKEN` です。Dockerでは専用のトークンファイルを用意し、`compose.telegram.yaml` を追加し、コンテナのユーザー（UID 10001）が読み取れるよう、ホストで必要最小限の権限を付けます。Telegram Bot APIへ受付番号・分類・入力本文を送ります。失敗時は約30秒ごとに再試行します。通信断などで送達結果が不明な場合は同じ受付番号が再送されることがあります。過去の保存済みリクエストは自動送信されません。

### Hermesが設定済みの別のMacで起動する場合

リポジトリを更新し、次の設定を行ったシェルからビューアを起動します。下のチャットIDは例です。通知を受ける管理者のチャットIDに置き換えてください。

```sh
git pull --ff-only
export TITAN_TELEGRAM_HERMES_ENV_FILE="$HOME/.hermes/.env"
export TITAN_TELEGRAM_CHAT_ID=123456789
./run_viewer.sh --demo
```

Cloudflare公開版を起動する場合は、同じ環境変数を設定したシェルから、この文書の `mac_cloudflare.py connect` 手順を実行します。専用のトークンファイルも設定している場合は、`TITAN_TELEGRAM_BOT_TOKEN_FILE` の設定が優先されます。

Keep the bot token in a dedicated secret file outside Git. Set the file path and numeric chat ID, then restart the viewer. Use the optional Compose overlay to mount the file read-only. The receiver needs to have started the bot or authorized it to post in the group. Hermes can share the same Telegram bot, and the viewer sends plain text to the Telegram Bot API directly. The inbox retries queued requests without attaching slides, analysis logs or chat.
