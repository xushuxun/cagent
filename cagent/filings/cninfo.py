import re
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import requests

from cagent.filings.storage import merge_save, sort

CNINFO_SEARCH_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
CNINFO_STOCK_URL = "https://www.cninfo.com.cn/new/data/szse_stock.json"
CNINFO_PDF_BASE = "https://static.cninfo.com.cn/"
PAGE_SIZE = 30
REQUEST_INTERVAL = 1.5
CATEGORIES = {
    "annual": "category_ndbg_szsh",
    "quarterly": "category_yjdbg_szsh;category_bndbg_szsh;category_sjdbg_szsh",
}
SEARCH_KEYS = {
    **dict.fromkeys(CATEGORIES, ""),
    "prospectus": "招股说明书",
    "dividend": "权益分派",
    "rights_issue": "配股",
    "share_placement": "发行股票",
    "convertible_bond": "可转换公司债券",
}
DEFAULT_HEADERS = {
    "Accept": "*/*",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Origin": "https://www.cninfo.com.cn",
    "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
}


@lru_cache(maxsize=1)
def _stocks() -> dict[str, dict[str, Any]]:
    response = requests.get(
        CNINFO_STOCK_URL,
        timeout=30,
        headers={"User-Agent": DEFAULT_HEADERS["User-Agent"], "Referer": "https://www.cninfo.com.cn/"},
    )
    response.raise_for_status()
    return {stock["code"].strip(): stock for stock in response.json().get("stockList", []) if stock.get("code", "").strip()}


def _stock_param(stock_code: str) -> str:
    stock = _stocks().get(stock_code, {})
    return f"{stock_code},{stock['orgId']}" if stock.get("orgId") else stock_code


def _params(stock_code: str, kind: str, date_from: datetime, date_to: datetime) -> dict[str, str]:
    return {
        "column": "szse",
        "tabName": "fulltext",
        "plate": "",
        "stock": _stock_param(stock_code),
        "searchkey": SEARCH_KEYS[kind],
        "secid": "",
        "category": CATEGORIES.get(kind, ""),
        "trade": "",
        "seDate": f"{date_from:%Y-%m-%d}~{date_to:%Y-%m-%d}",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }


def _fetch_page(params: dict[str, str], page_num: int) -> dict[str, Any]:
    response = requests.post(
        CNINFO_SEARCH_URL,
        data={**params, "pageNum": str(page_num), "pageSize": str(PAGE_SIZE)},
        headers=DEFAULT_HEADERS,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def _announcement(raw: dict[str, Any], kind: str, params: dict[str, str]) -> dict[str, Any]:
    timestamp = raw.get("announcementTime", 0)
    adjunct_url = raw.get("adjunctUrl", "")
    announcement_id = raw.get("announcementId")
    return {
        "announcementId": str(announcement_id) if announcement_id is not None else "",
        "secCode": raw.get("secCode", "").strip(),
        "secName": re.sub(r"</?em>", "", raw.get("secName", "")).strip(),
        "title": re.sub(r"</?em>", "", raw.get("announcementTitle", "")).strip(),
        "kind": kind,
        "announcementDate": datetime.fromtimestamp(timestamp / 1000).strftime("%Y-%m-%d") if timestamp else "",
        "adjunctUrl": adjunct_url,
        "adjunctType": raw.get("adjunctType", ""),
        "adjunctSize": raw.get("adjunctSize", 0),
        "pdfUrl": f"{CNINFO_PDF_BASE}{adjunct_url}" if adjunct_url else "",
        "localFile": None,
        "params": params,
        "raw": raw,
    }


def _matches_kind(filing: dict[str, Any], kind: str) -> bool:
    title = filing["title"]
    if filing["adjunctType"].upper() != "PDF":
        return False
    if kind == "annual":
        return "年度报告" in title and not any(word in title for word in ("摘要", "英文", "印刷版", "可持续发展"))
    if kind == "quarterly":
        return "季度报告" in title and not any(word in title for word in ("摘要", "英文"))
    if kind == "prospectus":
        return "招股说明书" in title
    if kind == "dividend":
        return "权益分派" in title or "利润分配" in title
    if kind == "rights_issue":
        return "配股" in title
    if kind == "share_placement":
        return "向特定对象发行" in title or "增发" in title
    if kind == "convertible_bond":
        return "可转换公司债券" in title or "可转债" in title
    return False


def fetch_filings(
    root: str | Path,
    stock_code: str,
    kind: str = "annual",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    market: str = "cn",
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
    params = _params(stock_code, kind, date_from, date_to)
    filings: list[dict[str, Any]] = []
    page_num = 1
    total_pages = 1
    while page_num <= total_pages:
        page = _fetch_page(params, page_num)
        filings.extend(_announcement(raw, kind, params) for raw in page.get("announcements") or [])
        total_pages = page.get("totalpages", 1) or 1
        page_num += 1
        if page_num <= total_pages:
            time.sleep(REQUEST_INTERVAL)
    filings = [filing for filing in filings if _matches_kind(filing, kind)]
    keep = lambda filing: filing.get("kind") != kind or _matches_kind(filing, kind)
    merge_save(Path(root) / market / stock_code / "index.jsonl", filings, keep)
    sort(filings)
    return filings
