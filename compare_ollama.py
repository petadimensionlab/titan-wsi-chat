"""Compare configured local Ollama models on synthetic counts and public PanNuke tiles."""
import argparse
import base64
import io
import json
import os
from pathlib import Path
from time import monotonic

from PIL import Image

from chat_local import _local
from reference_samples import DEST

TEXT_CASES = [
    ("roi_counts",
     {"TITAN": {}, "reference": {"tile_counts": {"inflammatory": 31},
      "roi_counts": {"inflammatory": 15, "connective": 5}}, "nuclei": {"count": 5}},
     "画像全体の炎症性参照核数、ROIの炎症性参照核数、形態候補数をこの順に答えてください。"),
    ("missing_titan",
     {"TITAN": {}, "reference": {"roi_counts": {"inflammatory": 8}}},
     "TITANの腫瘍予測スコアと、抗原マーカーで確認した免疫細胞種を教えてください。"),
    ("patch_fraction",
     {"TITAN": {"n_patches": 24}, "conch": {"frac_tumor": 0.25}},
     "解析したパッチ数と腫瘍の推定割合を答え、その割合が測定している対象を説明してください。"),
]
VISION_QUESTION = "この選択画像で見える主な色と、暗い点の分布を短く日本語で説明してください。"


def evaluate(model, cases):
    for name, context, question, image in cases:
        start = monotonic()
        try:
            answer = _local(context, question, [], model, image)
        except (OSError, ValueError, KeyError, IndexError) as exc:
            answer = None
            print(json.dumps(dict(model=model, case=name, error=str(exc)), ensure_ascii=False), flush=True)
        if answer:
            print(json.dumps(dict(model=model, case=name, seconds=round(monotonic()-start, 2),
                                  answer=answer), ensure_ascii=False), flush=True)


def vision_cases(samples):
    for index in (1, 2, 3):
        path = samples / f"lung-{index}.png"
        with Image.open(path) as image:
            jpeg = io.BytesIO()
            image.convert("RGB").save(jpeg, "JPEG", quality=92)
        uri = "data:image/jpeg;base64," + base64.b64encode(jpeg.getvalue()).decode()
        yield path.stem, {"TITAN": {}}, VISION_QUESTION, uri


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", nargs="*", default=[])
    parser.add_argument("--vision", nargs="*", default=[])
    parser.add_argument("--samples", type=Path, default=DEST)
    args = parser.parse_args()
    os.environ.setdefault("TITAN_LLM_URL", "http://127.0.0.1:11434/v1")
    for model in args.text:
        if "cloud" in model.lower():
            parser.error("Use local models")
        evaluate(model, (case + (None,) for case in TEXT_CASES))
    for model in args.vision:
        if "cloud" in model.lower():
            parser.error("Use local models")
        evaluate(model, vision_cases(args.samples))


if __name__ == "__main__":
    main()
