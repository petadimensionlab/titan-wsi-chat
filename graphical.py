"""Editable diagram. LLM proposes a heading, never markup or measurements."""
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

from chat_local import _context
from local_text import complete


def diagram(rec, analysis, demo=False, llm=False):
    data = _context(rec, analysis)
    count = data["TITAN"].get("n_patches")
    tumor = data.get("conch",{}).get("frac_tumor")
    title = "組織パッチと小型濃染核の探索"
    if llm:
        try:
            proposed = complete("研究図の短い日本語の表題を一つだけ書く。20文字以内。数字、記号、診断、推論は禁止。"
                                "入力は組織パッチと小型濃染核候補の集計。", json.dumps(data))
            if not re.fullmatch(r"[a-zA-Zぁ-んァ-ヶ一-龥ー・ 　]{4,22}", proposed):
                raise ValueError
            title = proposed
        except Exception:
            title += "（定型）"
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="840" viewBox="0 0 1600 840">',
             '<rect width="1600" height="840" fill="#fff"/>']
    add = parts.append
    ink, teal, gray = "#15334A","#00796C","#4B6375"
    def text(x,y,s,size,color=ink,bold=False):
        add(f'<text x="{x}" y="{y}" font-family="BIZ UDPGothic, sans-serif" font-size="{size}" '
            f'font-weight="{700 if bold else 400}" fill="{color}">{html.escape(str(s))}</text>')
    def circle(x,y,r,fill):
        add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}"/>')
    text(68,65,"TITAN   /   GRAPHICAL ABSTRACT     •     "+("合成デモ" if demo else "研究用"),23,teal,True)
    text(65,143,title,51,ink,True)
    for i, label in enumerate(["スライドの分割","腫瘍領域の推定","核候補の探索"]):
        x=65+i*505
        add(f'<g id="stage-{i+1}"><rect x="{x}" y="194" width="451" height="513" rx="28" fill="#F2F7F8"/>')
        text(x+32,252,f"0{i+1}",26,teal,True)
        text(x+95,252,label,30,ink,True)
        cx=x+225
        if i == 0:
            add(f'<rect x="{x+53}" y="330" width="344" height="175" rx="9" stroke="#78A7B0" stroke-width="4" fill="#fff"/>')
            for j in range(64):
                a=j*2.4
                circle(cx+math.cos(a)*math.sqrt(j)*14,417+math.sin(a)*math.sqrt(j)*7,15,
                       ["#F4B8CB","#DB8DAE","#AA6B9A"][j%3])
            for j in range(7):
                add(f'<path d="M{x+105+j*40} 337v160" stroke="white" stroke-width="3"/>')
            for j in range(5):
                add(f'<path d="M{x+105} {337+j*40}h240" stroke="white" stroke-width="3"/>')
            primary = f"{count:,} patches" if count is not None else "記録なし"
            detail = "TITAN の解析パッチ数"
        elif i == 1:
            circle(cx,418,105,"#D8E4EA")
            if tumor:
                theta=2*math.pi*tumor
                endx,endy=cx+105*math.sin(theta),418-105*math.cos(theta)
                if tumor==1:
                    circle(cx,418,105,teal)
                else:
                    add(f'<path d="M{cx} 418V313 A105 105 0 {int(tumor>.5)} 1 {endx} {endy}Z" fill="{teal}"/>')
            circle(cx,418,68,"#F2F7F8")
            text(cx-47,426,"CONCH",23,teal,True)
            primary = f"{tumor:.1%}" if tumor is not None else "記録なし"
            detail = "LUAD・LUSC パッチの割合"
        else:
            circle(cx,418,111,"#F8D8E1")
            for j in range(28):
                a=j*2.4
                u,v=cx+math.cos(a)*math.sqrt(j)*17,418+math.sin(a)*math.sqrt(j)*17
                circle(u,v,13,"#DEA5C2")
                circle(u,v,7,"#694573")
                if j%5==0:
                    add(f'<circle cx="{u}" cy="{v}" r="14" fill="none" stroke="#00796C" stroke-width="4"/>')
            primary = f"{analysis['count']:,} 個" if analysis else "未実施"
            detail = "手動指定範囲" if analysis and analysis["mode"]=="roi" else "推定腫瘍パッチ"
            if analysis:
                detail += f"  {analysis['area_mm2']:.3g} mm²"
                if analysis.get("sampled"):
                    detail += "（一部）"
            else:
                detail = "指定した解析範囲で集計"
        text(x+32,606,primary,39,teal,True)
        text(x+32,661,detail,21,gray)
        add("</g>")
        if i<2:
            add(f'<path d="M{x+460} 406h16v-10l19 20-19 20v-10h-16Z" fill="{teal}"/>')
    text(68,777,"模式図   /   各指標は集計範囲が異なります。核の形態だけでは免疫細胞の同定や浸潤の確定はできません。",23,gray)
    return "".join(parts)+"</svg>"


def package(svg):
    cli = os.getenv("VECTORCRAFT_CLI") or shutil.which("vectorcraft-cli") or str(Path.home()/".local/bin/vectorcraft-cli")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        src = root/"abstract.svg"
        src.write_text(svg,encoding="utf-8")
        messages = [
            dict(id=1,method="initialize",params=dict(protocolVersion="2025-03-26",capabilities={},
                                                      clientInfo=dict(name="titan",version="1"))),
            dict(method="notifications/initialized"),
            dict(id=2,method="tools/call",params=dict(name="open_file",arguments=dict(path=str(src))))
        ]
        formats = ("vectorcraft","pdf","png","ai")
        for i,ext in enumerate(formats,3):
            messages.append(dict(id=i,method="tools/call",params=dict(name="export",arguments={
                "path":str(root/("abstract."+ext)), "format":ext})))
        stdin = "".join(json.dumps(dict(jsonrpc="2.0",**m))+"\n" for m in messages)
        try:
            run = subprocess.run([cli,"--safe-mode","mcp","--headless","--automation-read-root",root,
                                  "--automation-write-root",root],input=stdin,text=True,
                                 capture_output=True,check=True,timeout=90)
            replies = [json.loads(line) for line in run.stdout.splitlines()]
            if any("error" in r or r.get("result",{}).get("isError") for r in replies):
                raise OSError
            with zipfile.ZipFile(root/"abstract.zip","w",zipfile.ZIP_DEFLATED) as z:
                for ext in ("svg", *formats):
                    path = root/("abstract."+ext)
                    z.write(path,path.name)
            return (root/"abstract.zip").read_bytes()
        except (OSError, subprocess.SubprocessError, ValueError):
            raise ValueError("VectorCraft MCP を確認してください。SVG 単体でも保存できます。") from None
