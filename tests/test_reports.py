from decimal import InvalidOperation

import pytest

from speicherwerk.reports import csv_report, pdf_report


def example():
    return {
        "id": "test-id",
        "asset_revision_id": "asset-1",
        "snapshot_id": "snapshot-1",
        "strategy": "milp",
        "reserve_soc": "0.10",
        "result": {
            "sales_eur": "3.75",
            "purchase_eur": "0.75",
            "degradation_eur": "0.25",
            "margin_eur": "2.75",
            "solver_version": "1.17.1",
            "intervals": [
                {
                    "time": "2026-12-12T23:00:00+00:00",
                    "price_eur_mwh": "-20",
                    "start_kwh": "50",
                    "end_kwh": "40",
                    "charge_kw": "0",
                    "discharge_kw": "40",
                    "margin_eur": "-0.5",
                }
            ],
        },
    }


def test_csv_preserves_numeric_negative_and_rejects_formulas():
    run = example()
    data = csv_report(run).decode("utf-8-sig")
    assert ",-20," in data
    assert ",-0.5" in data
    run["result"]["intervals"][0]["price_eur_mwh"] = "=1+1"
    with pytest.raises(InvalidOperation):
        csv_report(run)


def test_pdf_contains_metadata_and_valid_header():
    run = example()
    data = pdf_report(run, "2026-12-13", "Synthetische Preise", {"capacity_kwh": "100"}, "abc")
    assert data.startswith(b"%PDF-")
    assert b"%%EOF" in data[-20:]
