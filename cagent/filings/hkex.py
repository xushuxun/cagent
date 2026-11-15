import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from cagent.filings.storage import merge_save, sort

HKEX_SEARCH_URL = "https://www1.hkexnews.hk/search/titlesearch.xhtml"
HKEX_API_URL = "https://www1.hkexnews.hk/search/titleSearchServlet.do"
HKEX_BASE_URL = "https://www1.hkexnews.hk"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
CATEGORIES = {"annual": "40100", "quarterly": "40300"}
SEARCH_KEYS = {
    **dict.fromkeys(CATEGORIES, ""),
    "prospectus": "招股",
    "dividend": "派息",
    "rights_issue": "供股",
    "share_placement": "配售",
    "convertible_bond": "可換股",
}


def _clean(value: Any) -> str:
    text = "".join(char if char.isprintable() or char == " " else " " for char in str(value))
    return re.sub(r"\s+", " ", text).strip()


def _stock_code(code: str) -> str:
    return code.lstrip("0").zfill(5)


def _resolve_stock_id(session: requests.Session, stock_code: str) -> str:
    response = session.get(
        f"{HKEX_BASE_URL}/search/prefix.do",
        params={"callback": "callback", "lang": "ZH", "type": "A", "name": stock_code, "market": "SEHK"},
        headers={"Referer": HKEX_SEARCH_URL},
        timeout=30,
    )
    response.raise_for_status()
    text = response.text
    stocks = json.loads(text[text.index("(") + 1 : text.rindex(")")]).get("stockInfo") or []
    target = _stock_code(stock_code)
    stock_id = next(
        (str(item.get("stockId", "")) for item in stocks if _stock_code(str(item.get("code", ""))) == target),
        "",
    )
    if not stock_id:
        raise ValueError(f"未能解析港股代码 {stock_code} 的 stockId")
    return stock_id


def _params(stock_id: str, kind: str, date_from: datetime, date_to: datetime, row_range: int) -> dict[str, str]:
    return {
        "sortDir": "0",
        "sortByOptions": "DateTime",
        "category": "0",
        "market": "SEHK",
        "stockId": stock_id,
        "documentType": "-1",
        "fromDate": date_from.strftime("%Y%m%d"),
        "toDate": date_to.strftime("%Y%m%d"),
        "title": SEARCH_KEYS[kind],
        "searchType": "1",
        "t1code": "40000" if kind in CATEGORIES else "-2",
        "t2Gcode": "-2",
        "t2code": CATEGORIES.get(kind, "-2"),
        "rowRange": str(row_range),
        "lang": "ZH",
    }


def _fetch_rows(session: requests.Session, params: dict[str, str]) -> dict[str, Any]:
    response = session.get(
        HKEX_API_URL,
        params=params,
        headers={"Referer": HKEX_SEARCH_URL, "X-Requested-With": "XMLHttpRequest"},
        timeout=120,
    )
    response.raise_for_status()
    return response.json()


def _announcement(raw: dict[str, Any], kind: str, params: dict[str, str]) -> dict[str, Any]:
    link = raw.get("FILE_LINK", "")
    title = _clean(raw.get("TITLE", "")).replace("&#x3b;", ";").replace("&amp;", "&").replace("&#x2f;", "/").replace("&#x2F;", "/")
    return {
        "announcementId": link,
        "secCode": _stock_code(raw.get("STOCK_CODE", "").split("<br/>")[0].strip()),
        "secName": _clean(raw.get("STOCK_NAME", "").split("<br/>")[0]),
        "title": title,
        "kind": kind,
        "announcementDate": datetime.strptime(raw.get("DATE_TIME", "").split(" ")[0], "%d/%m/%Y").strftime("%Y-%m-%d"),
        "adjunctUrl": link,
        "adjunctType": (raw.get("FILE_TYPE", "") or "").upper(),
        "adjunctSize": (raw.get("FILE_INFO", "") or "").strip(),
        "pdfUrl": f"{HKEX_BASE_URL}{link}" if link.startswith("/") else link,
        "localFile": None,
        "params": params,
        "raw": raw,
    }


def _matches_kind(filing: dict[str, Any], kind: str) -> bool:
    title = filing["title"]
    if filing["adjunctType"].upper() != "PDF":
        return False
    if kind == "annual":
        is_annual = any(word in title for word in ("年報", "年报", "年度報告", "年度报告"))
        return is_annual and not any(word in title for word in ("摘要", "英文", "印刷版", "可持續發展", "可持续发展"))
    if kind == "quarterly":
        return any(word in title for word in ("季度報告", "季度报告")) and not any(word in title for word in ("摘要", "英文"))
    if kind == "prospectus":
        return "招股章程" in title or "招股書" in title or "招股书" in title
    if kind == "dividend":
        return "派息" in title or "股息" in title or "分派" in title
    if kind == "rights_issue":
        return "供股" in title
    if kind == "share_placement":
        return "配售" in title
    if kind == "convertible_bond":
        return "可換股" in title or "可转换" in title or "可轉換" in title
    return False


def fetch_filings(
    root: str | Path,
    stock_code: str,
    kind: str = "annual",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    market: str = "hk",
) -> list[dict[str, Any]]:
    if kind not in SEARCH_KEYS:
        raise ValueError(f"未知公告类型: {kind}")
    today = datetime.now()
    if date_from is None:
        try:
            date_from = today.replace(year=today.year - 5)
        except ValueError:
            date_from = today.replace(year=today.year - 5, day=28)
    date_to = date_to or today
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    stock_id = _resolve_stock_id(session, stock_code)
    filings: list[dict[str, Any]] = []
    fetched = 0
    while True:
        params = _params(stock_id, kind, date_from, date_to, fetched + 5000)
        data = _fetch_rows(session, params)
        result = data.get("result") or "null"
        if result == "null":
            break
        rows = json.loads(result)
        if len(rows) <= fetched:
            break
        filings.extend(_announcement(raw, kind, params) for raw in rows[fetched:])
        fetched = len(rows)
        if not data.get("hasNextRow"):
            break
    filings = [filing for filing in filings if _matches_kind(filing, kind)]
    keep = lambda filing: filing.get("kind") != kind or _matches_kind(filing, kind)
    merge_save(Path(root) / market / stock_code / "index.jsonl", filings, keep)
    sort(filings)
    return filings
