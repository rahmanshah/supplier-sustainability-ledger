from pathlib import Path

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

import ledger
from claims import Claim


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    c = canvas.Canvas(str(path), pagesize=A4)
    for lines in pages:
        y = 800
        for line in lines:
            c.drawString(50, y, line)
            y -= 18
        c.showPage()
    c.save()
    return path


@pytest.fixture
def invoice_pdf(tmp_path):
    """One two-page electricity invoice for Site A, March 2026."""
    return make_pdf(tmp_path / "site-a-2026-03.pdf", [
        ["Sähkölasku 03/2026", "Käyttöpaikka: Site A", "Sähkön kulutus 12 345,67 kWh", "Laskun loppusumma 1 890,50 EUR"],
        ["Hyvitys -120 kWh", "Edellinen kulutus 112 345,67 kWh"],
    ])


def fact(site="Site A", period="2026-03", quantity="electricity_consumed", value=12345.67, unit="kWh",
         source_file="site-a-2026-03.pdf", page=1, quote="Sähkön kulutus 12 345,67 kWh", **kw) -> Claim:
    return Claim.new(type="fact", method="extracted", method_detail="test", site=site, period=period,
                     quantity=quantity, value=value, unit=unit, source_file=source_file, page=page,
                     quote=quote, **kw)


@pytest.fixture
def con(tmp_path):
    c = ledger.create(tmp_path / "ledger.sqlite")
    yield c
    c.close()
