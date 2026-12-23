# 実装計画と検証範囲 / Implementation plan and validation

各工程は、入力をローカルで扱う機能から外部連携へと順に統合します。Astra が仕様・データ境界・最終検証を担当し、Sol がモデル接続、GPU 実行制御、出力、確率シミュレーションを担当します。Terra は画像・RNA・検索データの照合、Luna は画面と初心者向け説明を担当します。担当名は開発上の役割です。実行時にこれらのクラウドモデルは必要ありません。

| 工程 | 実装 | 確認方法と限界 |
|---|---|---|
| 1. 画像と質問 | Astro、Tailwind、OpenSlide、TITAN 結果、Ollama、Open WebUI 互換 API | 合成 WSI で矩形・CONCH・質問を検証。PanNuke の肺組織3視野で核の参照情報、矩形解析、ZIP 保存を確認。Open WebUI 本体の実地試験は未実施 |
| 2. 免疫細胞の探索 | 候補核、マーカー別集計、T/B/NK 文献グラフ | 仮想染色と実測を分離。Web UI は GigaTIME を実行しません。[別途公式50ペアで検証](VALIDATION.md)し、[形態候補は PanNuke で評価](NUCLEI_VALIDATION.md)しました |
| 3. RNA と摂動 | NNLS、BayesPrism、h5ad、CellGemma、Colab ノートブック | 合成入力と公式重みで検証。Colab T4 で合成入力の短縮推論を確認。実データは未送信。一次免疫細胞や抗腫瘍効果の予測妥当性は未検証 |
| 4. 文献と解釈 | OpenAlex、SearXNG、Europe PMC、ローカル翻訳、英語 Deep Research | 取得と翻訳を分離。根拠の引用位置と原文を確認。臨床判断に使用しない |
| 5. 説明資料 | DeckCraft 用 PPTX、DOCX、XLSX、CSV、PDF、Irodori TTS 付き MP4、VectorCraft MCP | 実データを含まないデモで形式を検証。[WordCraft、GridCraft 等で9通りの表示を確認](VALIDATION.md) |
| 6. 浸潤モデル | 周辺・腫瘍内の 2 区画で個体ベースの Gillespie 法を実行 | 乱数シード、収容力、境界条件、CSV をテスト。個人の将来予測や画像からの自動較正は行わない |
| 7. 公開 | 入力を除外したソース公開、任意の Cloudflare Tunnel と Access | 外部サイトは別途ホスト、認証、利用者規程の確認が必要 |

## テスト / Reproduce the checks

```sh
npm ci
npm run build
.venv/bin/python -m unittest
node --test test_simulation.mjs
./run_viewer.sh --demo
```

標準テストは合成データと模擬応答を使います。prepare_pannuke.py で公開画像を準備済みの場合は、実画像と参照核を使うテストも実行します。実際のクラウド GPU や外部 API は呼び出しません。対話テストでは、デモスライドの 24 パッチ、推定腫瘍の 8 パッチ、選択範囲の変更、スライドの切り替え、結果の保存を順に確認します。

## 情報の流れ

- ローカル専用の RNA 入力はリクエスト処理用の一時領域で扱います。Colab 用に準備したノートブックは直近 8 件をメモリに置き、15 分後は取得不可、実行要求時に 1 回で失効します。不要なデータをメモリからすべて消すにはサーバーを終了します。
- 外部への通信は、文献検索、公開本文の取得、PMID リンク、Colab 実行、Cloudflare の利用に伴って発生します。初回インストールと重み取得にも接続が必要です。機密入力を検索語に含めないでください。
- Cloudflare モードではサーバーが JWT を検証します。RNA、Colab、外部文献 API、翻訳、Deep Research、Open WebUI 接続を無効にします。スライドへのアクセスをユーザー別に分離する機能はありません。
- 解析結果・資料・モデル・キャッシュ・履歴・鍵は配布対象外です。研究データを公開フォルダやリポジトリに置かないでください。

## 今後検証が必要な点

同一切片の実測染色を使ったマーカー別検証、ドナー分離による RNA 参照の検証、対照群を使った摂動予測の評価、外部接続先ごとの認証・費用・データ保存条件の監査が必要です。各データの出所と測定単位が一致しない場合は独立した観察結果として取り扱います。
