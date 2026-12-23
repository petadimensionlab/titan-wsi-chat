"""Local, research-only CellGemma inference on a human pseudobulk profile.

Prompt and decoder adapted from Google's CellGemma E4B model card
https://huggingface.co/google/cellgemma-e4b (Apache-2.0).
No patient identifiers, files or network requests are needed from the caller.
"""
from __future__ import annotations

from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import threading

import numpy as np

_PREAMBLE = (
    "Examine how the single-cell sample, captured in 'Source:', responds "
    "transcriptionally to the perturbation under the stated experimental "
    "conditions. You are given the dataset-wide average prediction in 'Mean "
    "Global prediction:' and you need to predict the residual from that mean "
    "to the true final expression."
)
_MODES = {"norman": "activation", "jurkat": "knockdown", "k562": "knockdown"}
_LOCK = threading.Lock()


def _symbol(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,63}", value.strip()):
        raise ValueError("HGNC 遺伝子記号を指定してください。")
    return value.strip().upper()


def _profile(expression):
    if not isinstance(expression, dict) or not 1 <= len(expression) <= 60000:
        raise ValueError("ヒトの遺伝子発現プロファイルが必要です。")
    profile = {}
    for key, value in expression.items():
        symbol = _symbol(key)
        if symbol in profile:
            raise ValueError("遺伝子記号が重複しています。")
        if (type(value) not in (int, float) or not 0 <= value <= 9.211):
            raise ValueError("発現量には非負の log1p(CP10K) 値を指定してください。")
        profile[symbol] = float(value)
    return profile


def _read(path):
    if not path.is_file():
        raise RuntimeError(f"CellGemma のローカルファイル {path.name} がありません。")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _knowledge(root):
    return _read(root / "kg_sentences.json")


@lru_cache(maxsize=1)
def _model(root):
    from transformers import AutoModelForCausalLM, AutoTokenizer
    import torch

    tokenizer = AutoTokenizer.from_pretrained(root, local_files_only=True, trust_remote_code=False)
    options = {"dtype": torch.bfloat16}
    if os.getenv("TITAN_CELLGEMMA_T4") == "1":
        from transformers import BitsAndBytesConfig
        options = {"dtype": torch.bfloat16, "quantization_config": BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_compute_dtype=torch.float32)}
    model = AutoModelForCausalLM.from_pretrained(
        root, device_map="auto", **options, use_safetensors=True,
        local_files_only=True, trust_remote_code=False,
    ).eval()
    return tokenizer, model


def _prompt(genes, control, baseline, mode, sentence):
    def top(values):
        return " ".join(genes[i] for i in np.argsort(values)[::-1][:1000] if values[i] > 0)

    return (
        f"<bos><|turn>user\n{_PREAMBLE}\n\nGene {mode}: {sentence}\n\n"
        f"Source: {top(control)}\n\nMean Global prediction: {top(baseline)}\n"
        "Target: <turn|>\n<|turn>model\n"
    )


def _generate(root, prompt):
    import torch

    tokenizer, model = _model(root)
    batch = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
    stops = [tokenizer.eos_token_id, tokenizer.convert_tokens_to_ids("<turn|>")]
    start = batch["input_ids"].shape[1]
    limit = min(8192, int(os.getenv("TITAN_CELLGEMMA_TOKENS", "8192")), 16384 - start)
    if limit < 1:
        raise ValueError("入力が長すぎるか、生成トークン数が不正です。")
    with torch.inference_mode():
        generated = model.generate(
            **batch, max_new_tokens=limit, temperature=0.7, do_sample=True,
            pad_token_id=tokenizer.pad_token_id, eos_token_id=stops,
        )[0, start:]
    text = tokenizer.decode(generated, skip_special_tokens=True)
    return text, len(generated) >= limit and int(generated[-1]) not in stops


def _decode(folder, features, controls):
    import torch
    from torch import nn
    from safetensors.torch import load_file

    config = _read(folder / "config.json")

    class ExpressionDecoder(nn.Module):
        def __init__(self):
            super().__init__()
            width = config["input_dim"] + 1
            self.bn0 = nn.BatchNorm1d(width)
            layers = [self.bn0]
            for hidden in config["hidden_dims"]:
                layers.extend([nn.Linear(width, hidden), nn.ReLU()])
                width = hidden
            self.mlp = nn.Sequential(*layers, nn.Linear(width, 1))

        def forward(self, x, ctrl):
            raw = self.mlp(torch.cat([x, ctrl], dim=1))
            scale = ctrl - torch.where(raw >= 0, 1e-6, -1e-6)
            negative = scale * (torch.exp((raw / scale).clamp(max=88.0)) - 1.0)
            return torch.where(raw > 0, raw, negative) + 1e-6

    decoder = ExpressionDecoder()
    decoder.load_state_dict(load_file(str(folder / "model.safetensors")))
    with torch.inference_mode():
        delta = decoder.eval()(torch.tensor(features, dtype=torch.float32),
                               torch.from_numpy(controls).reshape(-1, 1))
        return delta.numpy().ravel()


def _reconstruct(folder, genes, baseline, generated):
    lookup = {g: i for i, g in enumerate(genes)}
    up, down = [], []
    for token in generated.split():
        gene = token[1:].upper()
        if gene in lookup and token[0] in "+-":
            (up if token[0] == "+" else down).append(lookup[gene])
    if not up and not down:
        raise RuntimeError("モデルから有効な残差遺伝子が得られませんでした。生成上限と入力を確認してください。")
    features = [[direction, rank, len(up), len(down)] + [0] * 7 + [1]
                for direction, ids in ((1, up), (0, down)) for rank in range(len(ids))]
    indices = up + down
    residual = np.zeros_like(baseline)
    residual[indices] = _decode(folder, features, baseline[indices])
    return baseline + residual, len(set(indices))


def _run(root, profile, gene, mode, dataset, panel):
    sentence = _knowledge(root).get(gene)
    if not sentence or not sentence.strip():
        raise ValueError("指定遺伝子は CellGemma の kg_sentences.json にありません。")
    folder = root / "decoders" / dataset
    mean = {g.upper(): float(v) for g, v in _read(folder / "mean_delta_global.json").items()}
    genes = list(mean)
    control = np.array([profile.get(g, 0.0) for g in genes], dtype=np.float32)
    positive = int(np.count_nonzero(control))
    if positive < 100:
        raise ValueError("選択したデコーダーと一致する正の発現値が100遺伝子未満です。全体の発現表を指定してください。")
    baseline = np.maximum(0, control + np.array(list(mean.values()), dtype=np.float32))
    prompt = _prompt(genes, control, baseline, mode, sentence.strip())
    text, truncated = _generate(root, prompt)
    predicted, count = _reconstruct(folder, genes, baseline, text)
    lfc = predicted - control
    if not np.isfinite(lfc).all():
        raise RuntimeError("デコーダーの出力が不正です。")
    changes = {g: {"gene": g, "lfc": float(v)} for g, v in zip(genes, lfc)}
    warnings = [
        "研究用の確率的予測です。LFC は予測値と入力値の log1p(CP10K) 差です。"
        "細胞株と測定条件が異なる組織への外挿は未検証です。入力にない遺伝子は発現ゼロと仮定します。"
    ]
    if mode == "activation":
        warnings.append("Norman は K562 の活性化データです。Gene activation: は公式例にない実験的な入力形式です。")
    else:
        warnings.append("発現抑制を想定しており、遺伝子欠失を示しません。")
    if positive < 1000:
        warnings.append("入力の正の発現遺伝子が推奨の1,000件に満たないため、解釈に注意してください。")
    if truncated:
        warnings.append("生成上限に達し、残差リストが不完全です。順位と変化量は参考値です。")
    return {
        "gene": gene, "mode": mode, "dataset": dataset,
        "changes": [changes[genes[i]] for i in np.argsort(-np.abs(lfc))[:30]],
        "panel": [changes[g] for g in panel if g in changes],
        "missing_panel": [g for g in panel if g not in changes],
        "matched_genes": positive, "residual_genes": count,
        "truncated": truncated, "warning": " ".join(warnings),
    }


def predict(expression: dict[str, float], gene: str, mode: str, dataset: str, panel=None) -> dict:
    """Predict one human cell-line response using only locally installed files."""
    if not isinstance(dataset, str) or dataset not in _MODES or _MODES[dataset] != mode:
        raise ValueError("活性化は norman、発現抑制は jurkat または k562 を指定してください。")
    gene = _symbol(gene)
    if panel is None:
        panel = []
    if not isinstance(panel, list) or len(panel) > 200:
        raise ValueError("パネルは200遺伝子以内のリストを指定してください。")
    panel = list(dict.fromkeys([gene, *map(_symbol, panel)]))
    profile = _profile(expression)
    path = os.getenv("TITAN_CELLGEMMA_DIR")
    if not path or not Path(path).expanduser().is_dir():
        raise RuntimeError("TITAN_CELLGEMMA_DIR にローカルの CellGemma モデルフォルダを指定してください。")
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("CellGemma が実行中です。終了後に再試行してください。")
    try:
        return _run(Path(path).expanduser().resolve(), profile, gene, mode, dataset, panel)
    except ImportError as error:
        raise RuntimeError("CellGemma の追加依存関係 requirements-cell.txt をインストールしてください。") from error
    except (OSError, KeyError, json.JSONDecodeError) as error:
        raise RuntimeError("CellGemma のモデルとデコーダーファイルを確認してください。") from error
    finally:
        _LOCK.release()


def available() -> bool:
    """Check local files and libraries without loading the model into memory."""
    from importlib.util import find_spec

    path = os.getenv("TITAN_CELLGEMMA_DIR")
    if not path or not all(find_spec(p) for p in ("torch", "transformers", "accelerate", "safetensors")):
        return False
    root = Path(path).expanduser()
    required = ["config.json", "tokenizer.json", "kg_sentences.json"]
    index = root / "model.safetensors.index.json"
    if index.is_file():
        try:
            shards = set(_read(index)["weight_map"].values())
            if not shards:
                return False
            required.extend(shards)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False
    else:
        required.append("model.safetensors")
    required.extend(f"decoders/{dataset}/{name}" for dataset in _MODES
                    for name in ("config.json", "mean_delta_global.json", "model.safetensors"))
    return all((root / name).is_file() for name in required)
