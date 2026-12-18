from datetime import datetime
from pathlib import Path

from cagent.filings import cninfo, hkex, sec
from cagent.filings.download import download_filings
from cagent.filings.storage import Filing, Kind, query_filings


def fetch_filings(
    root: str | Path,
    stock_code: str,
    kind: Kind = "annual",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    market: str = "cn",
) -> list[Filing]:
    if market == "cn":
        return cninfo.fetch_filings(root, stock_code, kind, date_from, date_to, market)
    if market == "hk":
        return hkex.fetch_filings(root, stock_code, kind, date_from, date_to, market)
    if market == "us":
        return sec.fetch_filings(root, stock_code, kind, date_from, date_to, market)
    raise ValueError(f"未知市场: {market}，应为 cn、hk 或 us")


__all__ = ["Filing", "Kind", "download_filings", "fetch_filings", "query_filings"]
