import sys
from pathlib import Path
from typing import cast

from rapid_doc.backend.pipeline.pipeline_middle_json_mkcontent import union_make
from rapid_doc.main import RapidDoc, RapidDocOutput
from rapid_doc.utils.enum_class import MakeMode


def main() -> None:
    if len(sys.argv) > 2:
        raise SystemExit(f"Usage: {Path(sys.argv[0]).name} [PDF_PATH]")
    test_pdf_path = Path(sys.argv[1]) if len(sys.argv) == 2 else Path(__file__).with_name("test.pdf")
    result = cast(RapidDocOutput, RapidDoc()(test_pdf_path, f_dump_middle_json=False, f_dump_content_list=False))
    assert result.middle_json is not None
    for page in result.middle_json["pdf_info"]:
        print(f"\n<!-- page {page['page_idx'] + 1} -->")
        print(union_make([page], MakeMode.MM_MD, "images"))


if __name__ == "__main__":
    main()
