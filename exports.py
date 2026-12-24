"""Generate private per-request reports from allowlisted measurements."""
import http.client
import json
import inspect
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

from chat_local import _context
import report_session

LIMIT = threading.BoundedSemaphore(2)
FORMATS = {"mp4":"video/mp4",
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
    spacing = 58 if len(lines) > 5 else 69
    for j, line in enumerate(lines):
        yield 80, 242+j*spacing, 33, "23465B", line
    yield 78, 635, 22, "526B7C", "研究用資料     •     診断・治療判断には使用できません"


def report_scenes(rec, analysis):
    for title, lines in scenes(rec, analysis):
        yield title, lines
        if title == "小型濃染核の探索":
            details = []
            if roi := analysis.get("roi"):
                details.extend([f"ROI 原点　X {roi[0]:,} / Y {roi[1]:,} px",
                                f"ROI サイズ　幅 {roi[2]:,} / 高さ {roi[3]:,} px"])
            if mpp := analysis.get("mpp"):
                details.append(f"画素サイズ　X {mpp[0]:g} / Y {mpp[1]:g} µm/px")
            details.append(f"処理した区画　{len(analysis['regions']):,} 件")
            if analysis.get("sampled"):
                details.append("候補数と密度は抽出区画の集計です。")
            yield "選択範囲と解析条件", details


def history_scenes(session):
    analyses = [event for event in session if event["event"] == "analyze"]
    lines = report_session.summary(session)
    if analyses:
        lines.append("PPTX は直近12解析、DOCX・XLSX は全記録を収録。")
    yield "タブの操作履歴", lines
    recent = analyses[-12:]
    for start in range(0, len(recent), 2):
        lines = []
        for event in recent[start:start+2]:
            time = event["time"][5:16].replace("T", " ")
            mode = "CONCH" if event.get("mode") == "tumor" else "ROI"
            lines.append(f"{time} UTC　{mode}　スライド {event.get('slide', '—')}")
            count, area, density = (event.get(key) for key in ("candidates", "area_mm2", "density"))
            values = [f"候補 {count:,} 個"] if count is not None else []
            if area is not None:
                values.append(f"{area:.3g} mm²")
            if density is not None:
                values.append(f"{density:.3g} 個/mm²")
            if event.get("sampled"):
                values.append("一部抽出")
            lines.append("　".join(values) or "集計値の記録なし")
            if roi := event.get("roi"):
                lines.append("ROI（x, y, 幅, 高さ） " + ", ".join(map(str, roi)) + " px")
        yield "核候補の解析履歴", lines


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


def tts_host():
    if os.getenv("TITAN_CONTAINER") != "1":
        return "127.0.0.1"
    return "host.docker.internal" if os.getenv("TITAN_TTS_HOST") == "host.docker.internal" else "irodori"


def speak(text, path):
    host = tts_host()
    conn = http.client.HTTPConnection(host, 8088, timeout=90)
    try:
        body = json.dumps(dict(model="irodori-tts", input=text, voice="none", response_format="wav",
                               irodori={"caption":"穏やかで明瞭な日本語で読み上げる。"}))
        conn.request("POST", "/v1/audio/speech", body, {"Content-Type":"application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError(f"Irodori TTS が音声生成を完了できませんでした（HTTP {res.status}）。モデルとサーバーログを確認してください。")
        limit = 32 * 1024 * 1024
        audio = res.read(limit + 1)
        if len(audio) > limit or audio[:4] not in (b"RIFF", b"RF64") or audio[8:12] != b"WAVE":
            raise ValueError("Irodori TTS から有効な WAV を取得できませんでした。")
        path.write_bytes(audio)
    except TimeoutError as exc:
        raise ValueError("Irodori TTS の応答がタイムアウトしました。初回はモデルの取得と読み込みを待って再試行してください。") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError(f"Irodori TTS（{host}:8088）に接続できません。サーバー管理者は Irodori の起動と /health を確認してください。") from exc
    finally:
        conn.close()


def render_frames(pages, work, demo):
    font = os.getenv("TITAN_FONT") or next((p for p in (
        "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "C:/Windows/Fonts/YuGothM.ttc") if Path(p).exists()), None)
    if not font:
        raise ValueError("日本語フォントのパスを TITAN_FONT で指定してください。")
    for i, (title, lines) in enumerate(pages, 1):
        prefix = "合成デモです。" if demo and i == 1 else ""
        text = prefix + title + "。" + "。".join(lines).replace("。。","。")
        speak(text.replace("個 / mm²", "個、毎平方ミリメートル").replace("mm²","平方ミリメートル"),
              work / f"{i}.wav")
        frame = Image.new("RGB", (1280,720), "#F5FAFA")
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0,0,16,720), fill="#08746C")
        for x,y,size,color,line in layout(title, lines, i, len(pages), demo):
            draw.text((x,y), line, font=ImageFont.truetype(font,size), fill="#"+color)
        frame.save(work / f"{i}.png")


def encode_video(path, count):
    ffmpeg = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]
    parts = []
    for i in range(1, count + 1):
        part = path.parent / f"part-{i}.mp4"
        run(*ffmpeg, "-loop","1","-framerate","10","-i",path.parent / f"{i}.png",
            "-i",path.parent / f"{i}.wav", "-c:v","libx264","-preset","veryfast",
            "-pix_fmt","yuv420p","-ar","44100","-ac","1","-c:a","aac","-shortest",part)
        parts.append(f"file '{part.name}'\n")
    listing = path.parent / "list.txt"
    listing.write_text("".join(parts), encoding="utf-8")
    run(*ffmpeg,"-f","concat","-i",listing,"-c","copy","-movflags","+faststart",path)


def colab_video(path, count):
    cli = shutil.which("colab")
    if not cli:
        raise ValueError("google-colab-cli が見つかりません。")
    session = "titan-video-" + uuid4().hex
    bundle = path.parent / "video-input.zip"
    script = path.parent / "encode.py"
    remote_bundle = session + ".zip"
    remote_output = session + ".mp4"
    files = [f"{i}.{ext}" for i in range(1, count+1) for ext in ("png", "wav")]
    with ZipFile(bundle, "w") as archive:
        for name in files:
            archive.write(path.parent / name, name)
    script.write_text(
        "import subprocess, tempfile, shutil\nfrom pathlib import Path\nfrom zipfile import ZipFile\n"
        + inspect.getsource(run) + "\n" + inspect.getsource(encode_video)
        + f"\nwith tempfile.TemporaryDirectory() as folder, ZipFile({remote_bundle!r}) as archive:\n"
          f"    work = Path(folder)\n    archive.extractall(work, {files!r})\n"
          f"    encode_video(work / 'report.mp4', {count})\n"
          f"    shutil.copyfile(work / 'report.mp4', {remote_output!r})\n",
        encoding="utf-8")
    if bundle.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Colab に送信する動画素材が 32 MB を超えています。")

    def call(*args, timeout=120):
        subprocess.run([cli, *args, "-s", session], cwd=path.parent, stdin=subprocess.DEVNULL,
                       capture_output=True, check=True, timeout=timeout)

    try:
        call("new")
        call("upload", str(bundle), remote_bundle)
        call("exec", "--file", str(script), "--timeout", "180", timeout=210)
        call("download", remote_output, str(path))
        with path.open("rb") as video:
            if video.read(8)[4:] != b"ftyp":
                raise ValueError("Colab から MP4 を取得できませんでした。")
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Colab での動画作成に失敗しました。CLI のログインと利用枠を確認してください。") from exc
    finally:
        try:
            call("stop", timeout=45)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(f"Colab の停止を確認できません。セッション名は {session} です。") from exc


def render(kind, rec, analysis, demo, *, colab=False, session=()):
    if kind not in FORMATS:
        raise ValueError("ファイル形式を確認してください。")
    if not LIMIT.acquire(blocking=False):
        raise ValueError("出力処理が混み合っています。しばらくしてから再度お試しください。")
    try:
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / ("report." + kind)
            if kind == "pptx":
                presentation([*report_scenes(rec, analysis), *history_scenes(session)], path, demo)
            else:
                pages = list(scenes(rec, analysis))
                render_frames(pages, path.parent, demo)
                (colab_video if colab else encode_video)(path, len(pages))
            return path.read_bytes()
    except (OSError, subprocess.SubprocessError, http.client.HTTPException):
        raise ValueError("FFmpeg、Irodori TTS、日本語フォントの設定を確認してください。") from None
    finally:
        LIMIT.release()
