import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from cagent.filings.storage import Filing, Kind, merge_save, sort

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions"
SEC_ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data"
USER_AGENT = os.environ.get("SEC_USER_AGENT", "cagent/0.1 (personal investment research)")
REQUEST_INTERVAL = 2
ANNUAL_FORMS = {"10-K", "20-F"}


def _get_json(session: requests.Session, url: str) -> dict[str, Any]:
    response = session.get(url, timeout=120)
    response.raise_for_status()
    return response.json()


def _resolve_cik(session: requests.Session, stock_code: str) -> str:
    companies = _get_json(session, SEC_TICKERS_URL)
    ticker = stock_code.upper()
    for company in companies.values():
        if company.get("ticker", "").upper() == ticker:
            return str(company["cik_str"]).zfill(10)
    raise ValueError(f"未能解析美股代码 {stock_code} 的 CIK")


def _date_from(value: datetime | None) -> datetime:
    if value is not None:
        return value
    today = datetime.now()
    try:
        return today.replace(year=today.year - 5)
    except ValueError:
        return today.replace(year=today.year - 5, day=28)


def _history_columns(session: requests.Session, submissions: dict[str, Any], date_from: datetime, date_to: datetime) -> list[dict[str, Any]]:
    filings = submissions.get("filings", {})
    columns = [filings.get("recent", {})]
    start = date_from.strftime("%Y-%m-%d")
    end = date_to.strftime("%Y-%m-%d")
    for history in filings.get("files", []):
        if history.get("filingTo", "") < start or history.get("filingFrom", "") > end:
            continue
        time.sleep(REQUEST_INTERVAL)
        columns.append(_get_json(session, f"{SEC_SUBMISSIONS_URL}/{history['name']}"))
    return columns


def _raw_filing(columns: dict[str, Any], index: int) -> dict[str, Any]:
    return {name: values[index] for name, values in columns.items() if isinstance(values, list) and index < len(values)}


def _announcement(raw: dict[str, Any], cik: str, stock_code: str, sec_name: str, params: dict[str, str]) -> Filing:
    accession_number = raw["accessionNumber"]
    primary_document = raw["primaryDocument"]
    archive_path = f"{cik.lstrip('0') or '0'}/{accession_number.replace('-', '')}/{primary_document}"
    return {
        "announcementId": accession_number,
        "secCode": stock_code.upper(),
        "secName": sec_name,
        "title": raw.get("primaryDocDescription") or f"Form {raw['form']}",
        "kind": "annual",
        "announcementDate": raw.get("filingDate", ""),
        "adjunctUrl": archive_path,
        "adjunctType": Path(primary_document).suffix.lstrip(".").upper(),
        "adjunctSize": raw.get("size", 0),
        "documentUrl": f"{SEC_ARCHIVES_URL}/{archive_path}",
        "localFile": None,
        "params": params,
        "raw": raw,
    }


def fetch_filings(
    root: str | Path,
    stock_code: str,
    kind: Kind = "annual",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    market: str = "us",
) -> list[Filing]:
    if kind != "annual":
        raise ValueError("SEC 模块只支持 annual（10-K 或 20-F）")
    date_from = _date_from(date_from)
    date_to = date_to or datetime.now()
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    cik = _resolve_cik(session, stock_code)
    time.sleep(REQUEST_INTERVAL)
    submissions = _get_json(session, f"{SEC_SUBMISSIONS_URL}/CIK{cik}.json")
    params = {
        "cik": cik,
        "forms": ",".join(sorted(ANNUAL_FORMS)),
        "dateFrom": date_from.strftime("%Y-%m-%d"),
        "dateTo": date_to.strftime("%Y-%m-%d"),
    }
    filings = []
    for columns in _history_columns(session, submissions, date_from, date_to):
        for index, form in enumerate(columns.get("form", [])):
            raw = _raw_filing(columns, index)
            filing_date = raw.get("filingDate", "")
            if form not in ANNUAL_FORMS or not params["dateFrom"] <= filing_date <= params["dateTo"]:
                continue
            if not raw.get("accessionNumber") or not raw.get("primaryDocument"):
                continue
            filings.append(_announcement(raw, cik, stock_code, submissions.get("name", ""), params))
    keep = lambda filing: filing.get("kind") != kind or filing.get("raw", {}).get("form") in ANNUAL_FORMS
    merge_save(Path(root) / market / stock_code.upper() / "index.jsonl", filings, keep)
    sort(filings)
    return filings
