import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cagent.filings.download import _download_pdf, download_filings
from cagent.filings.storage import read_index, write_index


class FakeResponse:
    def __init__(self, chunks):
        self.chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size):
        return iter(self.chunks)


class FakeSession:
    def __init__(self, chunks):
        self.chunks = chunks
        self.headers = {}
        self.calls = 0

    def get(self, url, stream, timeout):
        self.calls += 1
        return FakeResponse(self.chunks)


class DownloadPdfTests(unittest.TestCase):
    def test_download_pdf_writes_valid_content_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "report.pdf"
            session = FakeSession([b"%PDF-1.7\n", b"content"])
            _download_pdf(session, "https://example.com/report.pdf", destination)
            self.assertEqual(destination.read_bytes(), b"%PDF-1.7\ncontent")
            self.assertEqual(list(destination.parent.iterdir()), [destination])

    def test_download_pdf_rejects_non_pdf_and_empty_content(self):
        for chunks in ([b"<html>"], []):
            with self.subTest(chunks=chunks), tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / "report.pdf"
                with self.assertRaises(ValueError):
                    _download_pdf(FakeSession(chunks), "https://example.com/report.pdf", destination)
                self.assertFalse(destination.exists())
                self.assertEqual(list(destination.parent.iterdir()), [])

    def test_download_filings_updates_index_and_skips_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index_path = root / "cn" / "002594" / "index.jsonl"
            filing = {
                "announcementId": "1",
                "announcementDate": "2025-03-01",
                "title": "2024年年度报告",
                "kind": "annual",
                "adjunctUrl": "finalpage/report.pdf",
                "pdfUrl": "https://example.com/report.pdf",
                "localFile": None,
            }
            write_index(index_path, [filing])
            session = FakeSession([b"%PDF-1.7\ncontent"])
            with patch("cagent.filings.download.requests.Session", return_value=session):
                first = download_filings(root, "002594")
                second = download_filings(root, "002594")
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])
            self.assertEqual(session.calls, 1)
            saved = read_index(index_path)[0]
            self.assertEqual(saved["localFile"], "2025-03-01_report.pdf")
            self.assertEqual(saved["title"], filing["title"])
            self.assertTrue((index_path.parent / saved["localFile"]).is_file())


if __name__ == "__main__":
    unittest.main()
