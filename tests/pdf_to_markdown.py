import sys
from pathlib import Path

import pdf_inspector

if len(sys.argv) > 2:
    raise SystemExit(f"Usage: {Path(sys.argv[0]).name} [PDF_PATH]")

test_pdf_path = Path(sys.argv[1]) if len(sys.argv) == 2 else Path(__file__).with_name("test.pdf")
result = pdf_inspector.process_pdf(str(test_pdf_path))

print(result.pdf_type)
print(result.markdown)
print(result.pages_needing_ocr)