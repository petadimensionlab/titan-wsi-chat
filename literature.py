"""Opt-in gene-only literature lookup. No slide context, redirects, or proxies."""
import http.client
import json
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlencode, urlsplit


def _http_url(url):
    if (not isinstance(url, str) or len(url) > 4096
            or re.search(r"[\s\x00-\x1f\x7f\\]", url)):
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme in ("http", "https") and bool(parsed.hostname)
                and parsed.username is None and parsed.port != 0)
    except ValueError:
        return False


def _read(endpoint, params, *, limit=2_000_000, accept="application/json"):
    parsed = urlsplit(endpoint)
    client = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = client(parsed.hostname, parsed.port, timeout=12)
    try:
        conn.request("GET", parsed.path + ("?" + urlencode(params) if params else ""),
                     headers={"Accept": accept, "User-Agent": "TITAN-Viewer/1.0"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError
        payload = response.read(limit + 1)
        if len(payload) > limit:
            raise ValueError
        return payload
    finally:
        conn.close()


def _fetch(endpoint, params):
    results = json.loads(_read(endpoint, params))["results"]
    if not isinstance(results, list):
        raise ValueError
    return results


def _abstract(index):
    if not isinstance(index, dict):
        return ""
    words = {}
    length = 0
    for word, positions in index.items():
        if not isinstance(positions, list):
            return ""
        length += (1 + len(word)) * len(positions)
        if length > 100_000:
            return ""
        for pos in positions:
            if type(pos) is not int or pos < 0 or pos in words:
                return ""
            words[pos] = word
    return " ".join(words[i] for i in sorted(words))


def search(provider, gene):
    """Return at most ten titles, web links and publication years."""
    if not isinstance(gene, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,31}", gene):
        raise ValueError("検索には英数字で始まる32文字以内の遺伝子記号を指定してください。")
    query = gene + " tumor immunity"
    return _results(provider, query)


def _results(provider, query, articles_only=False):
    if provider == "openalex":
        endpoint = "https://api.openalex.org/works"
        params = {"search": query, "per_page": 10, "select": "title,doi,id,publication_year,abstract_inverted_index,ids"}
        if articles_only:
            params["filter"] = "is_retracted:false,type:article"
        key = os.getenv("OPENALEX_API_KEY")
        if key:
            params["api_key"] = key
        error = "OpenAlex 検索に失敗しました。接続・API キー・利用制限を確認してください。"
    elif provider == "searxng":
        base = os.getenv("SEARXNG_URL", "http://127.0.0.1:8080").rstrip("/")
        if not _http_url(base) or "?" in base or "#" in base:
            raise ValueError("SEARXNG_URL の設定を確認してください。")
        endpoint = base if base.endswith("/search") else base + "/search"
        params = {"q": query, "format": "json"}
        error = "SearXNG 検索に失敗しました。接続先と JSON 出力の設定を確認してください。"
    else:
        raise ValueError("検索先は openalex または searxng を指定してください。")
    try:
        results = _fetch(endpoint, params)
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, RecursionError):
        raise ValueError(error) from None

    items = []
    for row in results:
        if not isinstance(row, dict):
            continue
        title = row.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        if provider == "openalex":
            url = row.get("doi")
            if not _http_url(url):
                url = row.get("id")
            date = row.get("publication_year")
        else:
            url = row.get("url")
            date = row.get("publishedDate")
        if not _http_url(url):
            continue
        match = re.match(r"([0-9]{4})(?:-|$)", str(date))
        items.append({"title": title.strip()[:600], "url": url,
                      "year": int(match[1]) if match else None})
        if provider == "openalex":
            ids = row.get("ids")
            value = ids.get("pmid") if isinstance(ids, dict) else None
            pmid = re.fullmatch(r"(?:https?://pubmed\.ncbi\.nlm\.nih\.gov/)?([1-9][0-9]{0,8})/?", str(value))
            items[-1].update(abstract=_abstract(row.get("abstract_inverted_index")),
                             pmid=pmid[1] if pmid else "")
        else:
            snippet = row.get("content")
            items[-1]["snippet"] = snippet[:2000] if isinstance(snippet, str) else ""
        if len(items) == 10:
            break
    return {"items": items, "query": query}


_EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/"


def fulltext(pmid: str) -> str:
    """Read only the body of a Europe PMC open-access article identified by PMID."""
    if not isinstance(pmid, str) or not re.fullmatch(r"[1-9][0-9]{0,8}", pmid):
        raise ValueError("PMID は半角数字で指定してください。")
    try:
        params = {"query": f"EXT_ID:{pmid} AND SRC:MED", "format": "json", "pageSize": 1}
        rows = json.loads(_read(_EPMC + "search", params))["resultList"]["result"]
        row = rows[0] if rows else {}
        pmcid = row.get("pmcid")
        if (row.get("isOpenAccess") != "Y" or row.get("pmid") != pmid
                or not isinstance(pmcid, str) or not re.fullmatch(r"PMC[0-9]{1,10}", pmcid)):
            raise ValueError
        xml = _read(_EPMC + pmcid + "/fullTextXML", {}, limit=6_000_000, accept="application/xml")
        if b"<!ENTITY" in xml or b"\x00" in xml:
            raise ValueError
        article = ET.fromstring(xml)
        body = article.find("body")
        if body is None:
            raise ValueError
        lines = []
        pending = [body]
        while pending:
            node = pending.pop()
            if node.tag in ("title", "p"):
                lines.append(" ".join("".join(node.itertext()).split()))
            else:
                pending.extend(reversed(node))
        text = "\n\n".join(lines).strip()
        if not text:
            raise ValueError
        return text
    except (OSError, http.client.HTTPException, KeyError, ValueError, IndexError, AttributeError,
            TypeError, RecursionError, ET.ParseError, LookupError):
        raise ValueError("Europe PMC の公開本文を取得できません。PMID、公開状況、接続を確認してください。") from None
