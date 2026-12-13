"""Reproducible reports for synthetic data, with no external fonts or services."""

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas


def csv_report(run: dict[str, Any]) -> bytes:
    result = run["result"]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "start_utc",
            "price_eur_mwh",
            "start_kwh",
            "end_kwh",
            "charge_kw",
            "discharge_kw",
            "margin_eur",
        ]
    )
    for row in result["intervals"]:
        # Timestamp starts with a digit. Numeric values are parsed as Decimal,
        # which preserves negative numbers while excluding spreadsheet formulas.
        timestamp = datetime.fromisoformat(row["time"])
        if timestamp.utcoffset() is None:
            raise ValueError("timestamp must include an offset")
        writer.writerow(
            [timestamp.astimezone(UTC).isoformat()]
            + [
                str(Decimal(row[key]))
                for key in (
                    "price_eur_mwh",
                    "start_kwh",
                    "end_kwh",
                    "charge_kw",
                    "discharge_kw",
                    "margin_eur",
                )
            ]
        )
    return output.getvalue().encode("utf-8-sig")


def pdf_report(
    run: dict[str, Any], day: str, source: str, config: dict[str, str], snapshot_checksum: str
) -> bytes:
    result = run["result"]
    out = io.BytesIO()
    doc = Canvas(out, pagesize=A4)
    doc.setTitle("SpeicherWerk Simulationsbericht")
    doc.setFont("Helvetica-Bold", 19)
    doc.drawString(48, 790, "SpeicherWerk")
    doc.setFont("Helvetica", 12)
    doc.drawString(48, 768, "Simulationsbericht")
    doc.setFont("Helvetica", 10)
    lines = [
        f"Berechnung: {run['id']}",
        f"Markttag: {day} (Europe/Berlin)",
        f"Datenquelle: {source}",
        f"Snapshot: {run['snapshot_id']}",
        f"Checksum: {snapshot_checksum}",
        f"Asset-Revision: {run['asset_revision_id']}",
        f"Strategie: {run['strategy']}",
        f"Reserve: {Decimal(run['reserve_soc']) * 100} %",
        f"Verkauf: {Decimal(result['sales_eur']):.2f} EUR",
        f"Einkauf: {Decimal(result['purchase_eur']):.2f} EUR",
        f"Degradation: {Decimal(result['degradation_eur']):.2f} EUR",
        f"Simulierte Marge: {Decimal(result['margin_eur']):.2f} EUR",
        f"Solver SciPy: {result.get('solver_version') or 'nicht verwendet'}",
        f"Intervalle: {len(result['intervals'])}",
        "Vollstaendige Preisreihe bekannt. Keine realisierten Erloese.",
        "Ohne Netzgebuehren, Steuern und Kapitalkosten.",
    ]
    lines.extend(
        f"{name}: {value}" for name, value in sorted(config.items()) if name != "reserve_soc"
    )
    for index, line in enumerate(lines):
        doc.drawString(48, 732 - index * 19, line[:110])
    doc.showPage()
    doc.save()
    return out.getvalue()
