# TITAN WSI Chat

MacのDocker版は `docker compose -f compose.yaml -f compose.mac.yaml up -d --build viewer` で起動し、Mac本体のOllamaを使います。

Linux・Docker Composeでの起動は [Linux導入手順 / Linux deployment](LINUX.md) を参照してください。Linux版は一時アップロードと、事前配置した画像・TITAN結果の読み取り専用マウントに対応します。

On Linux, the viewer supports temporary browser-scoped image uploads and a read-only mount for preloaded images and TITAN results.

[実画像・実機での検証 / Validation](VALIDATION.md) · [候補核の検出 / PanNuke](NUCLEI_VALIDATION.md)

PanNuke の肺80枚で形態候補の F1 は17.65%でした。GigaTIME の公式50ペアで既知の細胞領域を使った評価では CD20 の実測陽性25個が全て陰性予測でした。免疫細胞の定量には使えません。

On 80 PanNuke lung tiles, the morphology screen achieved 17.65% F1 for inflammatory nuclei. In a separate research evaluation of 50 official GigaTIME pairs using reference cell regions, all 25 measured CD20 positives were missed. Do not use these predictions for immune cell counts.

[日本語](#日本語) · [English](#english) · [操作ガイド HTML](public/static/guide.html) · [Cloudflare](CLOUDFLARE.md) · [GigaTIME / RNA-seq 調査](RESEARCH.md)

[実装計画・検証範囲](IMPLEMENTATION.md) · [RNA / CellGemma](#rna-and-cellgemma)

## 日本語

既存の TITAN 解析結果を読み、病理スライドを拡大しながら質問できる研究用アプリです。Astro と Tailwind CSS の画面を Flask / Waitress から配信します。OpenSeadragon で画像を表示します。TITAN の学習や再推論は行いません。

### 最初の起動 / Quick start

macOS または Linux、Python 3.12、Node.js 24 最新版を推奨します。初回の依存関係の取得はオンラインで行います。Use current Node.js 24 and Python 3.12. Install dependencies online once.

```sh
git clone https://github.com/petadimensionlab/titan-wsi-chat.git
cd titan-wsi-chat
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
npm run build
./run_viewer.sh --demo
```

[ビューア](http://127.0.0.1:8700/) で synthetic.svs を選択し、「オフライン（定型）」で「解析結果を要約して」を押します。デモは画像、予測値、マーカーを一時ディレクトリに合成します。実データは同梱しません。「使い方」で初心者向けガイドを開けます。

### 公開サンプルの取得 / Public research examples

```sh
.venv/bin/python -m pip install pyarrow
.venv/bin/python prepare_pannuke.py --download
./run_viewer.sh --demo --pannuke
```

[PanNuke](https://warwick.ac.uk/fac/cross_fac/tia/data/pannuke/) の [RationAI 変換版](https://huggingface.co/datasets/RationAI/PanNuke/tree/1f498f7bd6a85ef5f204c592b41ac881eab61005) fold1（約280 MB）を検証し、炎症性核の多い肺組織タイル3枚を ~/.local/share/titan-viewer/pannuke に抽出します。元の画像座標系は各タイル左上原点、単位はピクセルです。核マスクから重心と輪郭を計算し、炎症性核の重心を最多数含む128角を参照 ROI とします。病理医による腫瘍指定や WSI 上の絶対座標は含みません。選択例のため頻度推定には使えません。画像と派生物は [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)、非商用研究用です。Gamper ほかの [2019年論文、2020年論文](NUCLEI_VALIDATION.md) を引用してください。

「解析ログ」で同一タブの直近500件を CSV / JSON に保存します。画像、会話、ファイル名は記録しません。「改善リクエスト」はサーバー上の ~/Library/Application Support/TITAN Viewer/feedback に保存します。Telegram通知の設定は [運用手順](CLOUDFLARE.md) にあります。

### 機能

- 「チャット」はスライドのパッチ数、対応する予測スコア、組織指標、直近の解析集計を参照します。通常は質問、直近最大 6 メッセージ、許可した指標のみをローカルモデルに渡します。定型モードでは LLM を呼びません。
- 「範囲を指定」で画像を囲み「選択範囲を解析」を押します。「CONCH 腫瘍を解析」は LUAD / LUSC パッチのうち最大 32 枚を座標順の等間隔区間から抽出します。矩形が一辺 4096 px または面積 4,194,304 px を超える場合は「選択範囲をサンプル解析」で最大 16 区画を調べます。候補数と密度は実際に読んだ区画だけを集計します。両軸の画素サイズは 0.1〜1.0 µm/px が必要です。欠けている場合はスキャナーで確認した値を入力できます。
- H&E で固定の色・形状条件に合う 12〜80 µm² の小型濃染核候補を表示します。面積は背景込みです。境界をまたぐ核は除外します。**臨床精度は未検証です。免疫細胞の同定、浸潤の確定、診断には使えません。**
- 「免疫細胞ナレッジベース」では、マーカー記録があれば選択した範囲の GigaTIME の仮想予測や IHC・mIF の実測を出典別に確認できます。ローカル版は [Immune Knowledge Graph](https://github.com/KChen-lab/immune-knowledgegraph.github.io) の data で T・B・NK 細胞の遺伝子・マーカー・経路と出典を検索します。親階層から同名のチェックアウトを探します。別の場所では TITAN_KG_DIR に data の絶対パスを指定します。検索はオフラインで、PMID を開くと PubMed に接続します。[マーカー CSV と研究設計](RESEARCH.md)を参照してください。
- 「解析結果」では選択中のスライドの数値を DOCX、XLSX、CSV、PDF、編集可能な PPTX、ナレーション付き MP4 に保存できます。DOCX と XLSX には同一タブ・同一認証セッションの操作履歴を最大500件、PPTX には履歴の要約と直近12件の核候補解析を収録します。元画像、会話、症例名は含みません。

### ローカルモデル / Local models

Ollama を同じ PC で起動し、使うモデルだけを事前取得してください。例は `ollama pull qwen3-vl:8b` です。画像を囲み、モデルを選び「今回のみ選択画像をローカル LLM に添付」をオンにすると、長辺最大 1024 px の JPEG を送信します。診断性能を検証済みのモデルではありません。

| PC | RAM / unified memory 目安 | [Qwen3-VL](https://ollama.com/library/qwen3-vl) | 用途 / Use |
|---|---|---|---|
| 低 / Low | 8–12 GB | qwen3-vl:2b | 色や配置の短い説明 / Short descriptions |
| 中 / Mid | 16–24 GB | qwen3-vl:8b | 画像と指標の説明 / Image and metric discussion |
| 高 / High | 48 GB+ | qwen3-vl:32b | 詳しい質問 / Detailed questions |

量子化モデルと短い文脈を想定した概算です。GPU、画像サイズ、同時利用で変動します。既定の文章モデルは qwen3:4b、画像は gemma4:e4b です。TITAN_LLM_MODEL は既定の文章モデル、TITAN_LLM_URL は OpenAI 互換の HTTP 接続先（既定 http://127.0.0.1:11434/v1 ）です。ネイティブ版はループバックを使用します。LinuxのCompose版は内部のOllamaサービスに接続します。MacのDocker版はホスト側のOllamaを使用できます。Docker版の既定モデルはLinux導入手順に記載しています。外部転送のないサーバーとローカル重みを使い、Ollama 側で OLLAMA_NO_CLOUD=1 を設定してください。質問に識別情報を含めないでください。

### 手元のデータ / Local data

```sh
TITAN_ROOT=/absolute/path/to/private-root ./run_viewer.sh
```

TITAN_ROOT は既定でリポジトリの親です。リポジトリ外の専用フォルダを推奨します。データを更新したら再起動します。Use a dedicated private root outside Git. Restart after changing files.

研究フォルダの TITAN 結果はブラウザでアップロードせず、読み取り専用でそのまま解析できます。The TITAN results in the research folder load read-only without browser uploads.

```sh
./run_lungcancer.sh            # TITAN_ROOT=~/workspace/research/AIMedGroup3/LungCancer_WSI
LUNG_CANCER_WSI_ROOT=/other ./run_lungcancer.sh
```

Docker 版は `TITAN_DATA_DIR=/absolute/path/to/research-root docker compose -f compose.yaml -f compose.mac.yaml -f compose.data.yaml up -d` で同じフォルダを `/data:ro` にマウントします。

| Relative path | 内容 / Meaning |
|---|---|
| data/ | OpenSlide 対応 NDPI, SVS, TIFF / supported slides |
| results/summary.csv | filename, n_patches, pred, pred_scores (LUAD:0.7\|LUSC:0.3), label, status |
| results/&lt;key&gt;.h5 | coords (N×2 level-0), coords.attrs.patch_size_level0 (default 512), optional features (N×D) for PCA colors |
| results/conch_zeroshot/ | classes.json, slide_metrics.csv (stem key) |
| .viewer_cache/conch_results.npz | stems, counts, labels (class indices in H5 order), optional ids. Also read from the cohort result folder or its conch_zeroshot subfolder |
| results/tissue_analysis/ | cluster_table.json, slide_metrics.csv. Overlay needs .viewer_cache/tissue_clusters.npz |
| results/markers/&lt;key&gt;.csv | Optional aligned cell records / 座標登録済みマーカー |

キーは拡張子を除き空白をアンダースコアに変えた名前です。画像のみ、集計のみでも利用できます。複数コホートではルート直下の cohorts.json に `[{"name":"Study","data_dir":"data/Study","results_dir":"results/Study_TITAN"}]` の形式で指定します。結果フォルダ末尾名は重複を避け、CONCH キャッシュ名は conch_Study_TITAN.npz のように変更します。分類順と H5 座標順は必ず照合してください。組織クラスタは最初の該当コホートのみ対応します。サムネイルや特徴量キャッシュも機密データとして保護してください。

「CONCH 腫瘍を解析」には各パッチの分類が入った NPZ が必要です。TITAN の H5 は座標、CONCH の `slide_metrics.csv` はスライド単位の集計を提供します。 `conch_generate.py` は既定で `--root` に指定した研究ルートの `.viewer_cache` に書き出します。以前リポジトリ内の `.viewer_cache` に作成した NPZ は、同じ研究データに対応することを確認し、稼働サーバーの研究ルートにある `.viewer_cache` に配置します。ファイルは Git の外に置いてください。配置後にスライドを開き直し、「パッチ」の色分けで「CONCH zero-shot」を選びます。CONCH が利用できないスライドも、画像があれば手動の範囲解析を選べます。

CONCH tumor-region analysis requires a patch-level NPZ aligned with the existing H5 coordinates. The generator saves to `.viewer_cache` under the research root. Copy older caches from the repository's cache directory to the matching research root on the server. Reopen the slide and select CONCH zero-shot in the patch overlay menu. The slide-level CSV remains available for summaries and manual ROI analysis remains available for slides with an image.

### Open WebUI（任意 / optional）

同じ PC でネイティブ起動した [Open WebUI](https://docs.openwebui.com/) に、OpenAI 互換の接続を追加できます。信頼できる単一利用者向けです。次のキーはパスワード管理ツール等で生成したランダムな 32 文字以上の値に置き換えてください。

```sh
export TITAN_WEBUI_KEY="$(openssl rand -hex 32)"
./run_viewer.sh --demo
```

起動前に同じシェルでキーを安全にコピーします（macOS なら `printf %s "$TITAN_WEBUI_KEY" | pbcopy`）。管理者設定 → Connections → OpenAI に http://127.0.0.1:8700/v1 と同じキーを設定。「解析結果」にある Open WebUI ID と同じモデルを選びます。スライド単位の保存済み指標だけを扱います。再起動後はモデル一覧を更新してください。キーを持つ利用者は全スライドの集計を照会できます。Open WebUI の会話保存、外部モデル、補助タスクの設定を確認してください。Cloudflare モードではこの API を無効化します。

## English

The optional commands under **Public research examples** verify and extract three 256 px PanNuke lung fields outside the repository. The viewer computes contours, centroids and an example 128 px ROI enriched in inflammatory nuclei from public masks. Coordinates are tile-relative. These are selected research examples, with no tumor boundaries, whole-slide locations or TITAN predictions. Cite Gamper et al. (2019 and 2020). Images and derived annotations are CC BY-NC-SA 4.0 for noncommercial research. The sample ZIP contains the original PNG, JSON, two CSVs and attribution.

Use 解析ログ to export the last 500 actions in this tab to CSV or JSON. The log excludes filenames, messages, search text and gene names. 改善リクエスト saves feedback to the server without attachments. With a Telegram bot configured, feedback is queued for delivery to the administrator's chat.

Research viewer for existing TITAN results. Follow **Quick start** above and open [localhost](http://127.0.0.1:8700/). Select the synthetic slide. The Japanese interface includes an offline metric lookup, local chat, OpenSeadragon zoom, PCA and tissue overlays, ROI screening and exports. No patient files, model weights or graph datasets are bundled. This viewer does not run TITAN inference.

- Use **Local data** above. The key is the filename stem with spaces replaced by underscores. Images and summaries also work independently. Ensure CONCH labels follow exactly the same patch order as the H5. Keep inputs, reports, exports and caches private.
- Run Ollama locally and pull the desired model before disconnecting. The table lists approximate memory targets for quantized vision models. Default text and vision models are qwen3:4b and gemma4:e4b. Use the per-message attachment checkbox to send a selected crop up to 1024 px to the local vision model. Otherwise, only the question, up to six recent messages and selected metrics are sent. Avoid identifiers, disable cloud forwarding and use local weights. Offline lookup makes no model calls.
- Draw a rectangle or screen estimated LUAD/LUSC patches. Up to 32 non-overlapping patches and 4,194,304 pixels are examined. Both axes require 0.1–1.0 µm/px. Use measured scanner calibration when metadata is missing. For a larger rectangle, the labeled sample action screens up to 16 subregions and reports their own counts and density. Fixed color and shape rules flag small dark nuclei. These candidates cannot determine lineage or prove infiltration. Density includes background. No clinical validation. Never use for diagnosis or treatment.
- Set TITAN_KG_DIR to the local immune graph data directory for T, B and NK literature search. Optional aligned marker CSVs have columns x,y,source,markers with level-0 centroids, source GigaTIME, IHC or mIF and pipe-separated marker names. Virtual predictions and measurements are counted separately. GigaTIME inference is not bundled. See the RNA section below for expression analysis.
- Under 解析結果, export slide summaries as DOCX, XLSX, CSV, PDF, editable PPTX, or narrated MP4. DOCX and XLSX include up to 500 recorded actions in the current tab and Access session. PPTX includes activity counts and the latest 12 nucleus candidate analyses.
- For native, local Open WebUI, set a private random TITAN_WEBUI_KEY before startup. Add an OpenAI connection at http://127.0.0.1:8700/v1 using that key. Pick the model ID displayed under 解析結果. Refresh after restarting. All key holders can query all slides' stored metrics. Disable external services and review chat retention. Docker localhost is separate. The adapter is off by default and disabled in Cloudflare mode.
- Use [Cloudflare Tunnel and Access](CLOUDFLARE.md) only for authorized network access. Offline use requires no tunnel. Test with `.venv/bin/python -m unittest`. Rebuild after front-end edits with `npm run build`.

OpenSeadragon 4.1.1 is distributed under its [upstream license](OpenSeadragon-LICENSE.txt).

## RNA and CellGemma

「RNA 解析」または [/rna](http://127.0.0.1:8700/rna) から開始します。ローカル起動時のみ有効です。信頼できる匿名化ファイルを使用します。CSV は 1 ファイル 64 MiB まで、リクエスト全体は 1 GiB までです。共通遺伝子は文字列で照合するため、事前に同じ遺伝子記号に揃えてください。

| Input | 手順 / Method |
|---|---|
| Bulk RNA-seq | 先頭列に遺伝子名、以降は検体別の生カウント。別途、遺伝子 × 細胞種の参照 CSV を指定します。NNLS は RNA 寄与率のみです。BayesPrism は細胞種別の発現も推定します。 / Supply raw gene-by-sample counts and a gene-by-type reference. Only BayesPrism returns a type-specific expression profile. |
| Deconvolved CSV | 先頭列は遺伝子記号、各列は細胞種別の線形発現量。 / Supply linear gene expression per type, never a fraction table. |
| Single-cell h5ad | X に生カウント（dense、CSR、CSC）、var のインデックスに遺伝子記号、obs.cell_type に細胞種。細胞種がなければ全細胞を集計します。 / Raw counts in X, symbols in var index. Counts are pooled by obs.cell_type or across all cells when missing. |

BayesPrism は Rscript と [BayesPrism](https://github.com/Danko-Lab/BayesPrism) が必要です。2.2.3 で確認しました。参照行列を GEP とし、各列を別の細胞種として扱い、選択検体で初期推定を実行します。細胞型別の推定値は実測の単一細胞ではありません。悪性細胞と非免疫系を含む適合した参照を用意してください。非ゼロ値だけで細胞の存在を判定しません。

BayesPrism requires Rscript and the BayesPrism R package. The first-pass GEP fit treats reference types equally. Include malignant and non-immune populations. Do not infer presence from a nonzero contribution or infer spatial infiltration from bulk measurements.

### Optional GPU model

```sh
.venv/bin/python -m pip install -r requirements-cell.txt
export TITAN_CELLGEMMA_DIR="$HOME/models/cellgemma-e4b"
.venv/bin/hf download google/cellgemma-e4b --revision 6212145e0131d3744171739ea5232afc6aaa7c76 --local-dir "$TITAN_CELLGEMMA_DIR" --exclude controls_sample.json
./run_viewer.sh --demo
```

- 重みは約 15.5 GB です。余裕のある GPU または統合メモリを推奨します。ローカルで実行する場合はモデル取得後にオフラインで利用できます。ヒトのタンパク質コード遺伝子に絞り、HGNC 記号を使います。選択した集計を log1p(CP10K) へ変換し、デコーダー固有の平均変化量と上位遺伝子を入力します。正の共通遺伝子が 100 未満なら処理を停止します。
- 過剰発現と発現ゼロの仮定は、基準の正規化係数を固定し指定遺伝子のみ変更します。ゼロの倍率変更はゼロのままです。ゲノム欠失や下流効果を再現する機能ではありません。CellGemma の抑制は Jurkat または K562、活性化は Norman のデコーダーを使用します。活性化プロンプトは公式例にない実験的な形式です。上位変化は抗腫瘍効果の順位を意味しません。
- Use protein-coding HGNC symbols. Local inference uses the [CellGemma model card](https://huggingface.co/google/cellgemma-e4b) workflow, an assay-specific decoder and a log1p(CP10K) difference. Activation is experimental. Knockdown is distinct from genomic deletion. The fold and zero scenarios only change one expression value. Responses extrapolated to patient tissue, bulk-derived profiles or primary immune cells are unvalidated. No treatment benefit is predicted. Adapted prompt and decoder code are covered by the [Apache license](CellGemma-LICENSE.txt).

### macOS で開く / Open on macOS

「Mac のアプリで開く」から WordCraft（DOCX）、GridCraft（XLSX / CSV）、DeckCraft（PPTX）を選べます。ローカル環境専用です。保存先は ~/Downloads/TITAN です。

Use **Mac のアプリで開く** to save reports under ~/Downloads/TITAN and open DOCX in WordCraft XLSX / CSV in GridCraft, or PPTX in DeckCraft. Install the apps first. This option is local only.

### 動画 / Video

ナレーションは [Irodori TTS Server](https://github.com/Aratako/Irodori-TTS-Server) が生成します。OS に合うバックエンドを導入し、同じホストで `--host 127.0.0.1 --port 8088` を指定して起動します。初回は Irodori のモデル取得が必要です。事前に取得と読み込みを済ませるには Irodori に `IRODORI_PRELOAD=true` を設定します。日本語フォントが自動検出されなければ `TITAN_FONT` に指定します。「ナレーション付き MP4」はローカルの FFmpeg で作成します。

Mac の Cloudflare サーバーでは、Irodori の依存関係を入れた後、稼働中のビューアを止めずに読み上げサービスを追加できます。Docker Desktop で Mac 側の Irodori を使うときは `compose.mac.yaml` を重ねます。Irodori をコンテナ内で実行する場合は最後に `compose.tts.yaml` を重ねます。

```sh
.venv/bin/python mac_cloudflare.py start-irodori --irodori-dir /absolute/path/to/Irodori-TTS-Server
curl -fsS http://127.0.0.1:8088/health
```

「Colab で動画を作成」はローカル画面でのみ選べます。ログイン済みの Google Colab CLI を使い、確認後にレポートの文字を描いた画像と Irodori のナレーションを送ります。Colab CPU で MP4 を生成し、取得後にランタイムを停止します。この操作に GPU は不要です。出力素材に含まれる解析指標の送信可否を確認してください。

Run Irodori TTS on the same host at `127.0.0.1:8088`. Use `TITAN_FONT` to set a Japanese font if needed. The normal MP4 button encodes locally with FFmpeg. The Colab button requires a local viewer and an authenticated `colab` CLI. After confirmation, it sends the rendered summary and narration to a Colab CPU runtime and stops the runtime after returning the MP4.

On a native macOS Cloudflare origin, use the command above to add Irodori without restarting the viewer. Append `--irodori-dir /absolute/path/to/Irodori-TTS-Server` to `connect` to start both together. Docker Desktop can use the Mac's Irodori with `compose.mac.yaml`; layer `compose.tts.yaml` last to use the sidecar.

### Colab

[Google Colab CLI](https://github.com/googlecolab/colab-cli) をインストールし、同じユーザーで事前にログインします。CellGemma の操作を選び「ノートブックを準備」でローカル生成します。ダウンロードした ipynb に復元可能な正規化発現データが入ります。送信・料金に同意してから L4、A100 または実験用 T4（4ビット量子化）を選び、最終確認します。実行時は一時 Python スクリプトに変換して colab run に渡します。強制終了時は colab sessions で残存セッションを確認してください。

Preparing a notebook is local. The notebook contains sensitive data. A separate confirmation is required to send code, normalized expression and options to Google, with possible GPU charges. Authenticate the CLI in a terminal first. The app never accepts arbitrary uploaded notebook code. A prepared job expires after 15 minutes and is single-use.

### Research, translation and figures

- 「Deep Research (EN)」は [Google Gemini の deep-research](https://github.com/google-gemini/demolab/blob/main/skills/deep-research/SKILL.md) を読み、3 系統の文献検索、引用選択、英語での解釈を行います。ローカルモデルが利用できない場合は原文抜粋のレポートになります。検索前に表示する語だけを OpenAlex に、論文 ID を Europe PMC に送ります。手動の SearXNG 検索は SEARXNG_URL（既定 http://127.0.0.1:8080 ）で JSON を有効にしてください。OPENALEX_API_KEY は任意です。
- 英語レポートの生成には Ollama を使用できます。SearXNG とポートを分け、TITAN_LLM_MODEL に読み込んだローカルモデル名を設定します。モデルの外部転送を無効にします。
- 原文と日本語訳を並べて表示します。Ollama または [translate-local-webUI](https://github.com/petadimensionlab/translate-local-webUI) の API に接続します。後者のポートは TITAN_PLAMO_PORT（既定 8081）、認証は TITAN_PLAMO_TOKEN です。タイトル、抄録、抜粋、入手できる公開本文、貼り付けた英文に対応します。
- 「Graphical Abstract」は元データの数値を使って編集可能な SVG を生成します。表題は任意でローカル LLM に依頼できます。VectorCraft 一式には vectorcraft-cli が必要です。VECTORCRAFT_CLI で実行ファイルの場所を指定できます。MCP を一時フォルダに限定して AI、PDF、PNG、VectorCraft 形式も生成します。Mac のアプリ連携は Downloads/TITAN に保存してインストール済みの指定アプリで開きます。
- 「浸潤モデル」は画面上で準備中です。実装は [個体ベースの Gillespie 法](https://github.com/petadimensionlab/i-based-gillespe-mojo) を参考にしたブラウザ内の探索用計算です。周辺から腫瘍内への移動、増殖、消失を反復し、中央値と 10–90 パーセンタイルを表示します。パラメーターは手動入力です。

English research reports use three parallel searches, source excerpts and local synthesis. Set a local Ollama model with TITAN_LLM_MODEL. The Compose deployment supplies the internal Ollama endpoint. Only explicitly selected web queries and public article IDs are sent to literature services. Use Ollama or a local PLaMo API for Japanese translation. VectorCraft MCP optionally exports editable diagrams. Native macOS handoff requires the selected application. The infiltration model is marked as in preparation in the viewer. Its browser simulation uses illustrative parameters.
