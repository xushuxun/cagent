import os
import tempfile
import time
from pathlib import Path
from typing import Any, Protocol

import requests

from cagent.filings.sec import REQUEST_INTERVAL as SEC_REQUEST_INTERVAL
from cagent.filings.sec import USER_AGENT as SEC_USER_AGENT
from cagent.filings.storage import Filing, Kind, key, query_filings, read_index, write_index

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


class DownloadSession(Protocol):
    def get(self, url: str, *, stream: bool, timeout: int) -> Any: ...


def download_filings(
    root: str | Path,
    stock_code: str,
    kind: Kind = "annual",
    market: str = "cn",
) -> list[Filing]:
    stock_dir = Path(root) / market / stock_code
    index_path = stock_dir / "index.jsonl"
    filings = query_filings(root, stock_code, kind, market=market)
    downloaded = []
    session = requests.Session()
    session.headers.update({"User-Agent": SEC_USER_AGENT if market == "us" else USER_AGENT})
    for filing in filings:
        local_file = filing.get("localFile")
        if local_file and (stock_dir / local_file).is_file():
            continue
        filename = f"{filing.get('announcementDate', '')}_{Path(filing['adjunctUrl']).name}"
        expected_prefix = b"%PDF-" if filing["adjunctType"].upper() == "PDF" else None
        if market == "us":
            time.sleep(SEC_REQUEST_INTERVAL)
        _download_file(session, filing["documentUrl"], stock_dir / filename, expected_prefix)
        filing["localFile"] = filename
        announcements = read_index(index_path)
        for index, announcement in enumerate(announcements):
            if key(announcement) == key(filing):
                announcements[index] = filing
                break
        write_index(index_path, announcements)
        downloaded.append(filing)
    return downloaded


def _download_file(session: DownloadSession, url: str, destination: Path, expected_prefix: bytes | None = None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with session.get(url, stream=True, timeout=120) as response:
            response.raise_for_status()
            with tempfile.NamedTemporaryFile("wb", dir=destination.parent, delete=False) as file:
                temporary_path = Path(file.name)
                first_chunk = True
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    if first_chunk:
                        if expected_prefix is not None and not chunk.startswith(expected_prefix):
                            raise ValueError(f"下载内容格式不符: {url}")
                        first_chunk = False
                    file.write(chunk)
                if first_chunk:
                    raise ValueError(f"下载内容为空: {url}")
                file.flush()
                os.fsync(file.fileno())
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
