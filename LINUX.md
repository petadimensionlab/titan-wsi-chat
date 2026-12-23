# Linux での導入 / Linux deployment

Docker Engine と Docker Compose v2 を使います。ビューアは非rootで動き、OllamaはCompose内の専用サービスです。ビューアはホストのループバックで開けます。Ollamaのポートはホストに公開しません。初回にインターネット接続が必要です。

## ビューアとモデルを起動 / Start the viewer and pull models

```sh
docker compose up -d --build viewer
docker compose exec ollama ollama pull gemma4:e4b
```

[ローカル画面 / Local viewer](http://localhost:8700) を開きます。Ollamaのキャッシュは名前付きボリュームに残ります。低メモリ向け比較には `qwen3:1.7b` を追加し、チャットのモデル欄で選択します。画像説明の軽量候補は `qwen3-vl:2b` です。既定を変える場合は `TITAN_LLM_MODEL` と `TITAN_VISION_MODEL` をComposeの環境に設定して再起動します。

NVIDIA GPUを利用する場合は、LinuxにNVIDIA Container Toolkitを設定してから `docker compose -f compose.yaml -f compose.gpu.yaml up -d --build viewer` を使用します。

Use Docker Engine and Compose v2. On Docker Desktop for Mac, add `-f compose.mac.yaml` after `-f compose.yaml` to reach the existing macOS Ollama server. The default viewer is a loopback-only demo. Ollama is reachable only inside the Compose network. The commands above download local model weights into a named volume. The GPU overlay expects NVIDIA Container Toolkit on Linux.

## 非公開の研究データ / Private research data

```sh
TITAN_DATA_DIR=/absolute/path/to/private-data docker compose -f compose.yaml -f compose.data.yaml up -d --build viewer
```

`data/` と `results/` が入ったディレクトリを読み取り専用でマウントします。イメージにデータは含めません。公開版にはこのマウントがありません。WordCraft、GridCraft、DeckCraft で編集する資料はファイルをダウンロードして、対応端末で開きます。

The data overlay mounts existing results and images read-only into the local viewer. It does not mount them in the Cloudflare viewer. Download editable files and open them on a compatible device.

## 一時アップロード / Temporary slide upload

画面の「解析する画像をアップロード」からファイルを選びます。単一ファイルのSVS・NDPI・TIFF、PNG・JPEGを対象にします。アップロード用の作業領域はLinuxの `tmpfs` に限定し、リクエストが大きい場合の一時バッファも同じ領域を使います。画像はそのブラウザーだけに表示し、置き換え・削除ボタン・30分の有効期限・コンテナ終了で破棄します。既知の画素サイズがない通常画像は閲覧できます。核候補解析では対応する画素サイズが必要です。アップロード画像から新規のTITAN結果は生成しません。

既定のアップロード上限はローカルで512 MiBです。公開版は初期状態でアップロードを無効にしています。運用者が患者データの送信先として承認した環境でのみ、`TITAN_PUBLIC_UPLOADS=1` を設定できます。公開側の上限は95 MiBです。認証済みでも他アカウントや別ブラウザーの一時画像は取得できません。Dockerではメモリ上限とスワップ込みの上限を同じ値にします。起動時にtmpfsとスワップ禁止を確認できない場合、アップロードを有効にしません。

The upload panel puts files and transport buffers on non-swapping Linux tmpfs. Each browser sees only its own active upload. Replacement, removal, expiration after 30 minutes or shutting down the container releases it. Browsing works without physical pixel size, while morphology measurements require valid MPP. The public profile disables uploads unless the operator enables them explicitly.

## Irodori TTS

Irodori TTS Serverのソースを別フォルダーに取得し、`IRODORI_SOURCE` に指定します。CPU版をビルドし、モデルを取得してからMP4を作成します。FFmpegと日本語フォントはビューアのイメージに同梱しています。

```sh
IRODORI_SOURCE=/absolute/path/to/Irodori-TTS-Server docker compose -f compose.yaml -f compose.tts.yaml up -d --build viewer irodori
```

The optional overlay builds the upstream CPU server and downloads its model into a named volume. Colab jobs also require an authenticated CLI. Build with `WITH_COLAB_CLI=1 docker compose build viewer` to add the CLI. Authenticate inside the local container with your own OAuth configuration. The image does not include OAuth credentials. BayesPrism and local CellGemma need their own optional R or Python dependencies and private reference mounts. They are outside the default image.

## Cloudflare Access

先にCloudflare Accessでホスト全体を保護し、許可するメールを登録します。既存の名前付きTunnel設定を `TITAN_TUNNEL_DIR/config.yml` に置き、認証情報と同じローカルディレクトリを使います。設定のサービス名を `http://viewer-public:8700` にし、`httpHostHeader: localhost` とAccess JWTの検証設定を維持します。CLIから管理する名前付きTunnelを想定しています。

```sh
export TITAN_PUBLIC_HOST=viewer.example.org
export TITAN_ACCESS_TEAM=your-team-slug
export TITAN_ACCESS_AUD=your-access-application-aud
export TITAN_TUNNEL_DIR=/absolute/path/to/your-tunnel-config
docker compose --profile cloudflare up -d --build cloudflared
docker compose exec ollama ollama pull gemma4:e4b
```

Start the Access application and allowlist before routing DNS. The public viewer shares the local Ollama service, fixes the text model on the server and uses demo data. See [Cloudflare setup](CLOUDFLARE.md) for access policy and account management.

## 軽量モデルの確認 / Small-model check

Ollama 0.40.25を使用し、Apple M3 Max上で合成の文章3問と公開PanNuke肺組織3視野を同じビューア用プロンプトで比較しました。再現用の `compare_ollama.py` はローカルのOllamaだけを呼び出します。下記の時間はLinux機の測定値ではありません。

| モデル | 確認結果 |
|---|---|
| Qwen3 1.7B（1.4 GB） | 画像全体、ROI、形態候補の核数を区別。割合の問題では25%を答えた一方で、CONCHの腫瘍パッチ比率をリンパ組織への隣接率と誤認 |
| Qwen3-VL 2B（1.9 GB） | 推論枠を増やすと3画像で主な色と暗い点を説明。1画像で暗い点の偏りを捉えず、核と断定する傾向。11〜19秒 |
| Gemma 4 E4B（9.6 GB） | 文章3問で数値、単位と対象、記録されていない項目を区別。画像3視野を説明し、観察範囲の限界を明記。画像の応答は4秒前後 |

軽量モデルも選べますが、この比較では同等と判断できないため、既定はGemma 4 E4Bです。実機の速度や診断精度を保証する評価ではありません。

```sh
.venv/bin/python compare_ollama.py --text qwen3:1.7b gemma4:e4b --vision qwen3-vl:2b gemma4:e4b
```
