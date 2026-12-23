"""Generate a private GPU notebook. Only an explicitly confirmed request may run it."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

import cell_model

_MARKER = "TITAN_CELLGEMMA_RESULT="
_INTRO = """# CellGemma · GPU
このファイルには発現プロファイルが含まれます。Base64 は暗号化ではありません。共有しないでください。
実行時に GPU 環境にデータが渡ります。使用許可と利用料金を確認してください。
Colab で GPU（L4、A100 または実験用 T4・4ビット）を選択し、上から順に実行してください。終了後はランタイムを削除してください。

Private research input is embedded in this notebook. Do not share it.
Run all cells in a fresh L4, A100 or experimental T4 (4-bit) GPU runtime only with permission to process this data.
Packages and model weights download from the internet. GPU charges may apply.
Disconnect and delete the runtime when finished. Research only. No diagnosis.
"""
_INSTALL = """import subprocess, sys, os
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "numpy",
                "transformers>=5.5,<6", "torch>=2.6", "accelerate>=1.1",
                "safetensors>=0.5", "huggingface_hub"], check=True)
import torch
if not torch.cuda.is_available():
    raise RuntimeError("Select a GPU runtime.")
gpu_name = torch.cuda.get_device_name(0)
t4 = "T4" in gpu_name.split()
os.environ["TITAN_CELLGEMMA_T4"] = "1" if t4 else "0"
if t4:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "bitsandbytes>=0.48"], check=True)
elif not torch.cuda.is_bf16_supported():
    raise RuntimeError("Select L4, A100 or T4.")
if torch.cuda.get_device_properties(0).total_memory < (13 if t4 else 21) * 1024**3:
    raise RuntimeError("Insufficient GPU memory.")
print("GPU", gpu_name, "4-bit" if t4 else "BF16", flush=True)
"""
_INPUT = 'job_data = "'
_RUN = '''import base64
from huggingface_hub import snapshot_download
request_data = json.loads(base64.b64decode(job_data, validate=True))
os.environ["TITAN_CELLGEMMA_DIR"] = snapshot_download(
    repo_id="google/cellgemma-e4b",
    revision="6212145e0131d3744171739ea5232afc6aaa7c76",
    allow_patterns=["*.safetensors", "config.json", "generation_config.json",
                    "model.safetensors.index.json", "tokenizer*.json", "kg_sentences.json",
                    "decoders/" + request_data["dataset"] + "/*"],
)
result = predict(**request_data)
if t4:
    result["warning"] += " T4 の4ビット量子化を使用しました。BF16 との予測の一致は未検証です。"
encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
if len(encoded.encode()) > 65536:
    raise RuntimeError("Result exceeds output limit.")
print("\\nTITAN_CELLGEMMA_RESULT=" + encoded, flush=True)
'''


def make_notebook(expression, gene, mode, dataset, panel=None):
    if not isinstance(dataset, str) or cell_model._MODES.get(dataset) != mode or mode is None:
        raise ValueError("データセットと操作の組み合わせが不正です。")
    if panel is None:
        panel = []
    if not isinstance(panel, list) or len(panel) > 200:
        raise ValueError("パネルは200遺伝子以内です。")
    profile = cell_model._profile(expression)
    if sum(x > 0 for x in profile.values()) < 100:
        raise ValueError("正の発現値が100遺伝子以上必要です。")
    data = dict(expression=profile, gene=cell_model._symbol(gene), mode=mode, dataset=dataset,
                panel=[cell_model._symbol(g) for g in panel])
    payload = base64.b64encode(json.dumps(data, allow_nan=False).encode()).decode("ascii")
    source = Path(__file__).with_name("cell_model.py").read_text(encoding="utf-8")
    # The CLI runs all code cells as one Python file.
    source = source.replace("from __future__ import annotations", "")
    cells = [{"cell_type": "markdown", "metadata": {}, "source": _INTRO}]
    for code in (_INSTALL, source, _INPUT + payload + '"', _RUN):
        cells.append({"cell_type": "code", "metadata": {}, "source": code,
                      "outputs": [], "execution_count": None})
    return {"nbformat": 4, "nbformat_minor": 4, "cells": cells,
            "metadata": {"accelerator": "GPU", "kernelspec": {
                "display_name": "Python 3", "language": "python", "name": "python3"}}}


def _script(notebook):
    # Rebuild from data. Never execute code supplied by the caller.
    try:
        source = notebook["cells"][3]["source"]
        data = json.loads(base64.b64decode(source[len(_INPUT):-1], validate=True))
        fresh = make_notebook(**data)
        if fresh != notebook:
            raise ValueError
    except (KeyError, TypeError, AttributeError, IndexError, ValueError, RecursionError) as exc:
        raise ValueError("生成したノートブックの検証に失敗しました。") from exc
    return "\n\n".join(c["source"] for c in fresh["cells"] if c["cell_type"] == "code")


def _parse(stdout):
    lines = [line for line in stdout.splitlines() if line.startswith(_MARKER)]
    if len(lines) == 1 and len(lines[0].encode()) <= 65536 + len(_MARKER):
        try:
            result = json.loads(lines[0][len(_MARKER):])
            if isinstance(result, dict) and isinstance(result.get("changes"), list):
                return result
        except (ValueError, RecursionError):
            pass
    raise ValueError("Colab から有効な計算結果を取得できませんでした。")


def run_notebook(notebook, gpu):
    """Called only after explicit approval to transmit the profile and use GPU time."""
    if gpu not in ("L4", "A100", "T4"):
        raise ValueError("GPU は L4、A100 または T4 を選択してください。")
    script = _script(notebook)
    cli = shutil.which("colab")
    if not cli:
        raise ValueError("google-colab-cli が見つかりません。")
    session = "titan-" + uuid.uuid4().hex
    # CLI 0.5.9 logs both source and outputs. Reserve only our unique job's log.
    history = Path.home() / ".config" / "colab-cli" / "history" / (session + ".jsonl")
    try:
        history.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        history.touch(mode=0o600, exist_ok=False)
    except OSError as exc:
        raise ValueError("Colab の一時履歴を作成できませんでした。") from exc
    try:
        with tempfile.TemporaryDirectory(prefix="titan-") as tmp:
            path = Path(tmp) / "script.py"
            path.write_text(script, encoding="utf-8")
            options = dict(stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                           errors="replace", cwd=tmp, shell=False)
            try:
                # No --keep. The CLI normally tears down the session in its own finally.
                job = subprocess.run(
                    [cli, "run", "--gpu", gpu, "--timeout", "1800", "--session", session, str(path)],
                    timeout=2100, check=True, **options)
            except (subprocess.SubprocessError, OSError) as exc:
                try:
                    subprocess.run([cli, "stop", "-s", session], timeout=60, check=True, **options)
                except (subprocess.SubprocessError, OSError):
                    raise ValueError(f"Colab の終了を確認できません。セッション {session} を確認してください。") from None
                raise ValueError("Colab 実行失敗。ログイン状態、GPU 枠、モデルの取得と入力を確認してください。") from exc
            return _parse(job.stdout)
    except OSError as exc:
        raise ValueError("Colab 実行ファイルを作成できませんでした。") from exc
    finally:
        try:
            history.unlink(missing_ok=True)
        except OSError:
            raise ValueError(f"Colab 履歴 {session}.jsonl の削除を確認してください。") from None
