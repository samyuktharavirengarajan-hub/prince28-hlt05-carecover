import json

from carecover.api.deps import get_manifest


def test_get_manifest_keeps_all_manual_workbooks(tmp_path):
    pdf = tmp_path / "guide.pdf"
    pdf.write_bytes(b"sample pdf")

    workbooks = [
        tmp_path / "open.xlsx",
        tmp_path / "without_pay.xlsx",
        tmp_path / "with_pay.xlsx",
    ]

    for path in workbooks:
        path.write_bytes(b"sample workbook " + path.name.encode())

    main_manifest = tmp_path / "manifest.jsonl"
    manual_manifest = tmp_path / "manual_manifest.jsonl"

    pdf_record = {
        "url": "https://example.com/guide.pdf",
        "source": "PMJAY",
        "status": "downloaded",
        "file_path": str(pdf),
    }

    manual_records = [
        {
            "url": "https://example.com/packages",
            "source": "CMCHIS",
            "title": path.stem,
            "status": "downloaded",
            "path": str(path),
        }
        for path in workbooks
    ]

    main_manifest.write_text(json.dumps(pdf_record), encoding="utf-8")
    manual_manifest.write_text(
        "\n".join(json.dumps(record) for record in manual_records),
        encoding="utf-8",
    )

    class SettingsStub:
        manifest_file = main_manifest

    class StateStub:
        settings = SettingsStub()

    class RequestStub:
        app = type("AppStub", (), {"state": StateStub()})()

    records = get_manifest(RequestStub())

    assert len(records) == 4
    assert {record.get("file_path") or record.get("path") for record in records} == {
        str(pdf),
        *(str(path) for path in workbooks),
    }
