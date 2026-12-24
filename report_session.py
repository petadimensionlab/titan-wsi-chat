"""Accept only structured browser history for private report exports."""
from collections import Counter
from datetime import datetime
import re

EVENTS = {
    "slide": "スライド選択", "roi": "範囲指定", "analyze": "核候補の解析",
    "reference": "参照核", "chat": "チャット", "knowledge": "免疫細胞ナレッジベース",
    "rna": "RNA 解析", "research": "文献調査", "literature": "文献検索", "translation": "翻訳",
    "simulation": "浸潤モデル", "colab": "Colab", "export": "出力",
}
TOKENS = {
    "mode": set("roi tumor demo reference bulk h5ad deconvolved activation knockdown overexpression deletion nnls bayesprism".split()),
    "engine": set("local auto offline strata ollama webui cpu gpu".split()),
    "format": set("docx xlsx csv pptx pdf svg zip mp3 mp4 json ipynb".split()),
}
NUMBERS = {"reference": "参照核", "candidates": "候補数", "inflammatory": "炎症性核",
           "matched": "一致", "total": "総数", "count": "件数", "seed": "乱数シード",
           "regions": "解析区画数"}
MEASUREMENTS = {"area_mm2": "解析面積", "density": "候補密度"}
HEADERS = ("日時（UTC）", "操作", "スライド番号", "方式", "回答方式", "形式",
           "ROI x", "ROI y", "ROI 幅", "ROI 高さ", "候補数", "解析面積（mm²）",
           "候補密度（個/mm²）", "解析区画数", "一部抽出", "補足")


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", value, re.ASCII):
        return None
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return None
    return value


def _uint(value, limit=0xffffffff):
    return type(value) is int and 0 <= value <= limit


def parse_session(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        return ()
    events = []
    for row in payload["events"][-500:]:
        if not isinstance(row, dict):
            continue
        event, instant = row.get("event"), _time(row.get("time"))
        if not instant or not isinstance(event, str) or event not in EVENTS:
            continue
        clean = {"time": instant, "event": event}
        for key in NUMBERS:
            if _uint(row.get(key)):
                clean[key] = row[key]
        if _uint(row.get("slide"), limit=2**53-1):
            clean["slide"] = row["slide"]
        roi = row.get("roi")
        if isinstance(roi, list) and len(roi) == 4 and all(_uint(n) for n in roi) and all(roi[2:]):
            clean["roi"] = roi
        for key, allowed in TOKENS.items():
            value = row.get(key)
            if isinstance(value, str) and value in allowed:
                clean[key] = value
        for key in MEASUREMENTS:
            value = row.get(key)
            if type(value) in (int, float) and 0 <= value <= 1e12:
                clean[key] = value
        if type(row.get("sampled")) is bool:
            clean["sampled"] = row["sampled"]
        events.append(clean)
    return sorted(events, key=lambda row: row["time"])


def summary(events):
    if not events:
        return ["このタブの解析履歴はありません。"]
    counts = Counter(row["event"] for row in events)
    slides = {row["slide"] for row in events if row["event"] == "slide" and "slide" in row}
    start, end = (events[i]["time"][:16].replace("T", " ") for i in (0, -1))
    return [
        f"記録期間（UTC） {start} 〜 {end}",
        f"記録 {len(events)} 件、選択したスライド {len(slides)} 件",
        f"核候補の解析 {counts['analyze']} 件、チャット {counts['chat']} 件",
        f"知識ベース検索 {counts['knowledge']} 件、RNA解析 {counts['rna']} 件",
    ]


def rows(events):
    for e in events:
        extra = "、".join(f"{label} {e[k]}" for k, label in NUMBERS.items()
                         if k in e and k not in ("candidates", "regions"))
        slide = str(e["slide"]) if "slide" in e else None
        yield (e["time"], EVENTS[e["event"]], slide, e.get("mode"), e.get("engine"),
               e.get("format"), *e.get("roi", [None]*4), e.get("candidates"), e.get("area_mm2"),
               e.get("density"), e.get("regions"), e.get("sampled"), extra)


def detail(event):
    roi = event.get("roi")
    if event["event"] == "analyze":
        mode = "CONCH推定腫瘍" if event.get("mode") == "tumor" else "ROI"
        result = [mode]
        if roi:
            result.append(f"ROI {', '.join(map(str, roi))} px")
        if "candidates" in event:
            result.append(f"候補 {event['candidates']} 個")
        if "area_mm2" in event:
            result.append(f"面積 {event['area_mm2']:.4g} mm²")
        if "density" in event:
            result.append(f"密度 {event['density']:.4g} 個/mm²")
        if event.get("sampled"):
            result.append("一部抽出")
        return " / ".join(result)
    parts = [event[k] for k in ("mode", "engine", "format") if k in event]
    if roi:
        parts.append(f"ROI {', '.join(map(str, roi))} px")
    parts.extend(f"{label} {event[k]}" for k, label in NUMBERS.items() if k in event)
    return " / ".join(parts)
