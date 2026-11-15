import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


def key(announcement: dict[str, Any]) -> str:
    return str(announcement.get("announcementId") or announcement.get("adjunctUrl") or "")


def sort(announcements: list[dict[str, Any]]) -> None:
    announcements.sort(key=lambda item: (not item.get("announcementDate"), item.get("announcementDate", ""), key(item)))


def read_index(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_index(index_path: Path, announcements: list[dict[str, Any]]) -> None:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    sort(announcements)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=index_path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            for announcement in announcements:
                file.write(json.dumps(announcement, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())
            temporary.replace(index_path)
        finally:
            temporary.unlink(missing_ok=True)


def merge_save(index_path: Path, filings: list[dict[str, Any]], keep: Callable[[dict[str, Any]], bool]) -> None:
    merged = {key(item): item for item in read_index(index_path) if key(item) and keep(item)}
    for filing in filings:
        filing_key = key(filing)
        if not filing_key or not keep(filing):
            continue
        if filing_key in merged:
            local_file = merged[filing_key].get("localFile")
            merged[filing_key].update(filing)
            merged[filing_key]["localFile"] = local_file
        else:
            merged[filing_key] = filing
    write_index(index_path, list(merged.values()))


def query_filings(
    root: str | Path,
    stock_code: str,
    kind: str | None = None,
    params: dict[str, Any] | None = None,
    market: str = "cn",
) -> list[dict[str, Any]]:
    kinds = {"annual", "quarterly", "prospectus", "dividend", "rights_issue", "share_placement", "convertible_bond"}
    if kind is not None and kind not in kinds:
        raise ValueError(f"未知公告类型: {kind}")
    conditions = {name: str(value) for name, value in (params or {}).items()}
    result = []
    for filing in read_index(Path(root) / market / stock_code / "index.jsonl"):
        if kind is not None and filing.get("kind") != kind:
            continue
        if any(filing.get("params", {}).get(name) != value for name, value in conditions.items()):
            continue
        result.append(filing)
    sort(result)
    return result
