# Cloudflare Network, Tunnel & Access

**日本語**　公開モードは合成デモ専用です。起動時に --demo がなければ停止します。Cloudflare 経由では画像タイル、質問、応答がネットワークを通ります。オフライン用途ではトンネルを起動しないでください。許可した利用者全員がそのプロセスの全データとレポートにアクセスできます。患者データを使う前に所属機関の規程、契約、権限、保存・ログ設定を確認し、認可済みのデータだけを隔離してください。

**English**　The public origin requires --demo and refuses to load local cohorts. Traffic including tiles and chat traverses Cloudflare. All allowed users can access the entire dataset and reports served by this process. Check institutional approval, data processing terms, logging and retention before considering any real data. Use an isolated data root. For offline work, leave the tunnel off.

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

ローカルに戻すにはトンネルとサーバーを停止し、環境変数を解除して再起動します。To return to local mode stop both processes, unset all three variables and restart.

## Mac のログイン時に起動 / Start at macOS login

ビルド済みのアプリと .venv、cloudflared が必要です。上記の手動起動の代わりに、手順1と2で準備した Access アプリと名前付き Tunnel を使用します。DNS は手順4の route dns で設定します。下のホスト、チーム、AUD、UUID は実値に置き換えてください。ホスト全体の Access 保護とキャッシュ除外を先に設定してください。許可ポリシーがない場合、ログイン後も拒否されます。

The helper registers two per-user LaunchAgents. It runs a separate synthetic origin on 127.0.0.1 port 8710, checks for HTTP 403 on anonymous requests and starts the connector. It does not configure the Cloudflare account, Access policies, cache rules or DNS. Use only one instance of this helper per user. The existing local app on 8700 remains independent.

```sh
# Optional preflight. Stop the connector and reject all users.
.venv/bin/python mac_cloudflare.py lock --host viewer.example.org
# Install or update both jobs with a configured Access application.
.venv/bin/python mac_cloudflare.py connect --host viewer.example.org --team TEAM_SLUG --aud ACCESS_APP_AUD --tunnel TUNNEL_UUID
# Inspect the jobs. Do not publish the environment or local logs.
launchctl print "gui/$(id -u)/org.titanviewer.pathology.origin"
launchctl print "gui/$(id -u)/org.titanviewer.pathology.tunnel"
curl -I http://127.0.0.1:8710/api/slides
curl -I https://viewer.example.org/api/slides
# Stop both jobs and remove their login items. DNS and Access remain configured.
.venv/bin/python mac_cloudflare.py stop
```

ログアウト、電源オフ、スリープ、ネットワーク断の間は配信できません。ログイン時に再起動します。プロジェクトの移動後は connect を再実行します。設定とログは ~/.cloudflared、起動項目は ~/Library/LaunchAgents に保存します。公開版のチャットは定型回答のみです。ローカル LLM、知識グラフ検索、VectorCraft ZIP、Mac アプリ起動、RNA 解析、Colab、文献調査、翻訳、Open WebUI 連携はローカル版専用です。

The Mac must stay logged in, awake and connected. Re-run connect after moving the project. Public chat uses offline templates. Local models, knowledge graph queries, native apps, VectorCraft ZIP, RNA, Colab, research, translation and Open WebUI are unavailable from the public origin.
