"""Local-only expression exploration. Discard uploads after the request."""
import csv
import json
import secrets
import time
from collections import OrderedDict
import math
from pathlib import Path
import re
import subprocess
import tempfile
import threading

import numpy as np
from flask import Response, jsonify, request

import cell_model
import literature
import local_text
from rna_input import _csv, _select, load_profile


def _prism(path, ref, group, cell):
    genes, samples, bulk = _csv(path)
    ref_genes, types, profiles = _csv(ref)
    idx = _select(samples, group)
    target = _select(types, cell)
    if not (2 <= len(types) <= 64 and np.equal(bulk, np.floor(bulk)).all()):
        raise ValueError("生の整数カウントと 2〜64 種の参照細胞を指定してください。")
    index = {g:i for i,g in enumerate(genes)}
    pairs = [(i,index[g]) for i,g in enumerate(ref_genes) if g in index]
    if len(pairs) < len(types):
        raise ValueError("参照と共通する遺伝子が不足しています。")
    ri,bi = zip(*pairs)
    a, b = profiles[list(ri)], bulk[list(bi), idx:idx+1]
    if min(a.sum(axis=0)) <= 0 or b.sum() <= 0 or np.linalg.matrix_rank(a) < len(types):
        raise ValueError("共通遺伝子の発現量と参照行列の独立性を確認してください。")
    root = path.parent
    for name, data, prefix in (("bulk",b,"S"),("reference",a,"C")):
        with (root / (name+".csv")).open("w",newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["gene"] + [prefix+str(j+1) for j in range(data.shape[1])])
            for i,row in enumerate(data):
                writer.writerow([f"G{i}", *row])
    try:
        subprocess.run(["Rscript","--vanilla",Path(__file__).resolve().with_name("bayes.R"),
                        f"C{target+1}","S1"], cwd=root, check=True, timeout=1800,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _, cols, theta = _csv(root/"fractions.csv")
        names, _, counts = _csv(root/"expression.csv")
        if counts.sum() <= 0:
            raise ValueError
        expr = np.log1p(10000*counts[:,0]/counts.sum())
        return dict(source="bulk", groups=samples, cell_type=types[target], n=1,
                    fractions={types[int(c[1:])-1]:v for c,v in zip(cols,theta[0].tolist())},
                    expression={ref_genes[ri[int(g[1:])]]:v for g,v in zip(names,expr.tolist())})
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        raise ValueError("BayesPrism の処理に失敗しました。Rscript、BayesPrism、参照と入力値を確認してください。") from None


prepared = OrderedDict()
prepared_lock = threading.Lock()


def process(root, files, form):
    source = form.get("source")
    if source not in ("bulk","deconvolved","h5ad"):
        raise ValueError("入力形式を選択してください。")
    def store(field, name):
        upload = files.get(field)
        if not upload or Path(upload.filename).suffix.lower() != Path(name).suffix:
            raise ValueError("指定した形式と拡張子が一致するファイルが必要です。")
        upload.save(root/name)
        return root/name
    path = store("file", "input.h5ad" if source == "h5ad" else "input.csv")
    ref = store("reference","ref.csv") if source == "bulk" else None
    group = form.get("group","").strip()
    if ref and form.get("method") == "bayesprism":
        data = _prism(path,ref,group,form.get("cell_type","").strip())
    else:
        data = load_profile(path,group,ref)
    data["group"] = group or data["groups"][0]
    expression = data.pop("expression")
    data["genes"] = len(expression) if expression else len(_csv(path)[0])
    mode = form.get("mode")
    if not mode:
        return data
    if not expression:
        raise ValueError("RNA 寄与率だけから発現応答を予測することはできません。")
    gene = form.get("gene","").strip().upper()
    if mode in ("overexpression","deletion"):
        values = {g.upper():v for g,v in expression.items()}
        if gene not in values or len(values) != len(expression):
            raise ValueError("入力の遺伝子記号と重複を確認してください。")
        if mode == "overexpression":
            try:
                factor = float(form.get("fold","2"))
                if not 1 <= factor <= 100:
                    raise ValueError
            except ValueError:
                raise ValueError("倍率は 1〜100 にしてください。") from None
        else:
            factor = 0
        before = values[gene]
        data["scenario"] = dict(gene=gene,before=before,after=math.log1p(math.expm1(before)*factor))
    else:
        panel = [s for s in re.split(r"[,、\s]+",form.get("panel","")) if s]
        if form.get("prepare") == "colab":
            from colab_job import make_notebook
            notebook = make_notebook(expression, gene, mode, form.get("dataset"), panel)
            token = secrets.token_urlsafe(32)
            with prepared_lock:
                prepared[token] = (time.monotonic(), notebook, data)
                if len(prepared) > 8:
                    prepared.popitem(last=False)
            return dict(token=token, genes=len(expression), gene=gene, dataset=form.get("dataset"), mode=mode)
        data["prediction"] = cell_model.predict(expression, gene, mode, form.get("dataset"), panel)
    return data


def install(app, access):
    lock = threading.Lock()

    @app.get("/api/rna/status")
    def status():
        return jsonify(local=not access.host, ready=not access.host and cell_model.available())

    @app.post("/api/rna")
    def run():
        if access.host:
            return jsonify(error="RNA 入力はローカル専用です。"), 403
        if not lock.acquire(blocking=False):
            return jsonify(error="別の RNA 解析が実行中です。"), 409
        try:
            request.max_content_length = 1024**3
            with tempfile.TemporaryDirectory() as work:
                return jsonify(process(Path(work), request.files, request.form))
        except (ValueError,RuntimeError) as e:
            return jsonify(error=str(e)),400
        finally:
            lock.release()

    @app.get("/api/colab/<token>/notebook")
    @app.post("/api/colab/<token>/run")
    def colab(token):
        if access.host:
            return jsonify(error="ローカル画面から実行してください。"),403
        execute = request.method == "POST"
        if execute:
            payload = request.get_json(silent=True)
            if (not isinstance(payload,dict) or payload.get("confirm") is not True or
                    payload.get("gpu") not in ("L4","A100","T4") or request.origin != request.host_url.rstrip("/")):
                return jsonify(error="送信先と GPU を再確認してください。"),403
        with prepared_lock:
            entry = prepared.pop(token,None) if execute else prepared.get(token)
            if not entry or time.monotonic() - entry[0] > 900:
                prepared.pop(token,None)
                return jsonify(error="期限切れか使用済みです。再度ノートブックを準備してください。"),410
        _, notebook, summary = entry
        if not execute:
            return Response(json.dumps(notebook, ensure_ascii=False, indent=1), mimetype="application/x-ipynb+json",
                            headers={"Content-Disposition":'attachment; filename="cellgemma.ipynb"'})
        from colab_job import run_notebook
        try:
            return jsonify(**summary,prediction=run_notebook(notebook,payload["gpu"]))
        except (OSError,RuntimeError,ValueError) as e:
            return jsonify(error=str(e)),400

    @app.post("/api/translate")
    @app.post("/api/fulltext")
    @app.post("/api/literature")
    def publications():
        if access.host:
            return jsonify(error="ローカル画面から実行してください。"),403
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="JSON object required"),400
        try:
            if request.path == "/api/translate":
                return jsonify(translation=local_text.translate(body.get("text"),body.get("engine"),body.get("form")))
            if request.path == "/api/fulltext":
                return jsonify(text=literature.fulltext(body.get("pmid")))
            return jsonify(literature.search(body.get("provider"),body.get("gene")))
        except ValueError as e:
            return jsonify(error=str(e)),400
