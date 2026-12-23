"""Generate private per-request reports from allowlisted measurements."""
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

from chat_local import _context

LIMIT = threading.BoundedSemaphore(2)
FORMATS = {"mp3":"audio/mpeg", "mp4":"video/mp4",
           "pptx":"application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def scenes(rec, analysis):
    ctx = _context(rec, analysis)
    t = ctx["TITAN"]
    lines = []
    if "n_patches" in t:
        lines.append(f"解析パッチ数　{t['n_patches']:,} 枚")
    if "pred" in t:
        lines.append("予測クラス　" + t["pred"])
    for name, value in list(t.get("scores", {}).items())[:3]:
        lines.append(f"{name} の予測スコア　{value:.3g}")
    if ref := ctx.get("reference"):
        yield "PanNuke 公開画像", [
            f"肺組織　fold 1　行 {ref['row']}（0始まり）",
            "Gamper et al. 2019, 2020 / RationAI",
            "CC BY-NC-SA 4.0　非商用研究用",
            "TITAN・CONCH の予測記録はありません。"]
        for key, scope in (("tile_counts","画像全体"),("roi_counts","選択範囲")):
            if key in ref:
                c = ref[key]
                yield scope + "の参照核", [
                    f"参照核 {sum(c.values())} 個（炎症性核 {c['inflammatory']} 個）",
                    f"腫瘍性 {c['neoplastic']} 個、結合組織 {c['connective']} 個",
                    f"死細胞 {c['dead']} 個、上皮 {c['epithelial']} 個",
                    "重心による集計。候補核の検出結果とは別です。"]
    else:
        yield "TITAN の記録", lines or ["表示できる予測値がありません。"]
    for key, title in (("conch","CONCH の組織推定"), ("tissue","組織クラスタの構成")):
        fields = ctx.get(key, {})
        labels = {"frac_tumor":"腫瘍" if key == "conch" else "腫瘍・上皮",
                  "frac_LYMPH":"リンパ球・炎症", "frac_lymphoid":"リンパ球濃厚",
                  "frac_STROMA":"間質", "frac_stroma":"線維間質",
                  "tumor_adj_lymph":"リンパ球領域に隣接する腫瘍パッチ"}
        lines = [f"{label} の割合　{fields[k]:.1%}" for k,label in labels.items() if k in fields]
        if lines:
            yield title, lines[:4] + ["パッチ単位の推定値です。"]
    if analysis:
        scope = "指定した範囲"
        if analysis["mode"] == "tumor":
            scope = f"推定腫瘍パッチ {analysis['total_patches']} 枚中 {len(analysis['regions'])} 枚"
        yield "小型濃染核の探索", [
            scope, f"候補数　{analysis['count']:,} 個",
            f"背景を含む面積　{analysis['area_mm2']:.4g} mm²",
            f"候補密度　{analysis['density']:,.1f} 個 / mm²"]
    yield "結果を読むときの注意", [
        "小型濃染核には腫瘍細胞なども含まれます。",
        "免疫細胞の種類や浸潤は確定できません。",
        "元画像と照合し、診断には使用しないでください。"]


def layout(title, lines, i, n, demo):
    yield 78, 54, 24, "08746C", f"TITAN    /    {'合成デモ' if demo else '研究用'}                                     {i:02}  /  {n:02}"
    yield 78, 125, 52, "102D41", title
    for j, line in enumerate(lines):
        yield 80, 242+j*69, 33, "23465B", line
    yield 78, 635, 22, "526B7C", "研究用資料     •     診断・治療判断には使用できません"


def presentation(pages, path, demo):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(40/3), Inches(7.5)
    for i, (title, lines) in enumerate(pages, 1):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        for x,y,size,color,text in layout(title, lines, i, len(pages), demo):
            frame = slide.shapes.add_textbox(Inches(x/96), Inches(y/96), Inches(12), Inches(.65)).text_frame
            frame.word_wrap = True
            para = frame.paragraphs[0]
            para.text = text
            para.font.name = "Yu Gothic"
            para.font.size = Pt(size*.75)
            para.font.bold = size >= 50
            para.font.color.rgb = RGBColor.from_string(color)
    deck.save(path)


def run(*args):
    subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.PIPE, check=True, timeout=90)


def speak(text, path):
    if os.getenv("TITAN_TTS", "say" if shutil.which("say") else "irodori") == "say":
        run("say", "-v", "Kyoko", "-o", path, text)
        return
    conn = http.client.HTTPConnection("127.0.0.1", 8088, timeout=90)
    try:
        body = json.dumps(dict(model="irodori-tts", input=text, voice="none", response_format="wav",
                               irodori={"caption":"穏やかで明瞭な日本語で読み上げる。"}))
        conn.request("POST", "/v1/audio/speech", body, {"Content-Type":"application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError("Irodori の音声生成に失敗しました。")
        path.write_bytes(res.read(32*1024*1024))
    finally:
        conn.close()


def media(pages, path, demo):
    font = os.getenv("TITAN_FONT") or next((p for p in (
        "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc") if Path(p).exists()), None)
    video = path.suffix == ".mp4"
    if video and not font:
        raise ValueError("日本語フォントのパスを TITAN_FONT で指定してください。")
    ffmpeg = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]
    parts = []
    for i, (title, lines) in enumerate(pages, 1):
        audio = path.parent / f"{i}.aiff"
        part = path.parent / f"{i}{path.suffix}"
        prefix = "合成デモです。" if demo and i == 1 else ""
        text = prefix + title + "。" + "。".join(lines).replace("。。","。")
        speak(text.replace("個 / mm²", "個、毎平方ミリメートル").replace("mm²","平方ミリメートル"), audio)
        if video:
            frame = Image.new("RGB", (1280,720), "#F5FAFA")
            draw = ImageDraw.Draw(frame)
            draw.rectangle((0,0,16,720), fill="#08746C")
            for x,y,size,color,line in layout(title, lines, i, len(pages), demo):
                draw.text((x,y), line, font=ImageFont.truetype(font,size), fill="#"+color)
            png = path.parent / f"{i}.png"
            frame.save(png)
            run(*ffmpeg, "-loop","1","-framerate","10","-i",png,"-i",audio,
                "-c:v","libx264","-preset","veryfast","-tune","zerolatency","-pix_fmt","yuv420p",
                "-ar","44100","-ac","1","-c:a","aac","-shortest",part)
        else:
            run(*ffmpeg,"-i",audio,"-ac","1","-ar","44100","-b:a","96k",part)
        parts.append(f"file '{part.name}'\n")
    listing = path.parent / "list.txt"
    listing.write_text("".join(parts))
    run(*ffmpeg,"-f","concat","-i",listing,"-c","copy",path)


def render(kind, rec, analysis, demo):
    if kind not in FORMATS:
        raise ValueError("ファイル形式を確認してください。")
    if not LIMIT.acquire(blocking=False):
        raise ValueError("出力処理が混み合っています。しばらくしてから再度お試しください。")
    try:
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / ("report." + kind)
            pages = list(scenes(rec, analysis))
            (presentation if kind == "pptx" else media)(pages, path, demo)
            return path.read_bytes()
    except (OSError, subprocess.SubprocessError, http.client.HTTPException):
        raise ValueError("FFmpeg、音声エンジン、日本語フォントの設定を確認してください。") from None
    finally:
        LIMIT.release()
