# 公開 H&E 画像での候補核検出の評価

評価対象は `analysis.py` の `analyze` が返す小型濃染円形核の中心点です。比較対象には PanNuke の炎症性細胞（Inflammatory）の核を使用しました。評価対象に GigaTIME、CONCH の腫瘍領域選択、TITAN の分類は含みません。

## 結果

**肺では炎症性細胞の参照核 94 個のうち 18 個だけに一致しました。** 既存の候補数をそのまま免疫細胞数や浸潤密度として扱うことはできません。

| 集計対象 | 画像数 | 参照核を含む画像数 | 候補 | 参照核 | TP | FP | FN | 適合率 | 再現率 | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 肺 | 80 | 24 | 110 | 94 | 18 | 92 | 76 | 16.36% | 19.15% | 17.65% |
| 全組織（肺を含む） | 2,656 | 1,386 | 5,640 | 10,820 | 2,278 | 3,362 | 8,542 | 40.39% | 21.05% | 27.68% |

肺の誤検出 92 個の中心点は、腫瘍性細胞の核 66 個、結合組織の核 24 個、死細胞の核 2 個に重なりました。全組織での誤検出 3,362 個の内訳は、腫瘍性 1,479、結合組織 782、上皮 884、死細胞 23、核マスク外 194 です。

## 数え方と限界

- [RationAI/PanNuke](https://huggingface.co/datasets/RationAI/PanNuke/tree/1f498f7bd6a85ef5f204c592b41ac881eab61005) の fold1 全 2,656 枚を使用しました。データカードの記載に従い、原寸の 256 × 256 px、0.25 µm/px として各タイル全体を指定しました。染色補正、モデル学習、しきい値の調整は行っていません。
- 画像ごとに候補中心点が炎症性細胞の核マスク内に入る組だけを許し、最大二部マッチングで一対一に割り当てました。対応した数が TP、残った候補が FP、残った参照核が FN です。領域の重なり率や中心間距離を使う別の評価法とは直接比較できません。
- 参照核のない画像も含めて合計し、適合率 = TP / (TP + FP)、再現率 = TP / (TP + FN)、F1 = 2TP / (2TP + FP + FN) を計算しました。背景の正解点を定義できないため、正解率（accuracy）は算出していません。
- 検出器は画像端に接する成分を除きますが、参照核は端の部分核も含めました。核の一部しか見えない場合は見落としに計上されることがあります。参照は半自動の形態ラベルであり、対応する実測 mIF はありません。
- 同じ患者から複数タイルが切り出されている可能性があります。患者単位の独立検証や施設間の汎化性能、腫瘍内浸潤の有無、T・B・NK の識別はこの評価では判断できません。

## ローカルでの再現

Python 3.12.9、NumPy 2.5.5、SciPy 1.18.1、Pillow 13.0.0、PyArrow 27.0.0 で確認しました。既存のアプリ環境に加えて評価専用の PyArrow を一時領域へ入れます。データは約 280 MB です。スクリプトは入力の SHA-256 を照合し、ローカルで集計だけを標準出力に表示します。

```sh
work=$(mktemp -d)
uv pip install --python .venv/bin/python --target "$work/packages" pyarrow==27.0.0
curl -fL 'https://huggingface.co/datasets/RationAI/PanNuke/resolve/1f498f7bd6a85ef5f204c592b41ac881eab61005/data/fold1-00000-of-00001.parquet' -o "$work/fold1.parquet"
PYTHONPATH="$work/packages" .venv/bin/python validate_nuclei.py "$work/fold1.parquet"
```

データ出典は Gamper ほか [PanNuke (2019)](https://warwick.ac.uk/fac/cross_fac/tia/data/pannuke/) と [PanNuke Dataset Extension, Insights and Baselines (2020)](https://arxiv.org/abs/2003.10778) です。配布元が示すデータの利用条件は [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) です。画像やマスクはリポジトリに含みません。
