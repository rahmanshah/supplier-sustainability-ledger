"""Generate synthetic Finnish-style electricity invoices for the demo, plus an answer key.

Fictional customer "Esimerkki Teollisuus Oy", two sites, calendar year 2025, one invoice per site and
month, as text PDFs (no scanning). Every page carries a notice that the invoice is synthetic; all
names, addresses and ids are invented. No personal data.

Two layouts, so extraction cannot rely on one template:
  Site A (retailer 1): consumption headline on page 1, "snt/kWh", dates 05.04.2025.
  Site B (retailer 2): consumption in the line table on page 2, "c/kWh", dates 5.4.2025.

Planted problems (the answer key says where; the checks must find them):
  duplicate          Site A 2025-03: the same invoice saved twice (second file named "... (1).pdf").
  unit_mislabelled   Site A 2025-09: the headline says "MWh" but the figure is kWh (the table rows and the
                     meter readings still say kWh). Implausible as MWh; a person must decide.
  estimated_reading  Site A 2025-11: consumption is an estimate ("arvio"), reading type "Arvio".
  missing_month      Site B 2025-08: no invoice (the meter readings on the next invoice show the gap).
Not an error, but a normalisation case:
  unit_mwh_legit     Site B 2025-05: the whole invoice is in MWh (11,205 MWh = 11 205 kWh).

Deterministic: the same seed gives byte-identical PDFs and the same answer key.

Usage: uv run python src/make_invoices.py [--out data/invoices] [--root .] [--seed 2025]
The answer key (answer_key.json) is written next to the PDFs; file paths in it are relative to --root, so
they can be used as claims' source_file with `check_ledger.py --base <root>`.
"""
from __future__ import annotations

import argparse
import calendar
import json
import math
import os
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

YEAR = 2025
COMPANY = "Esimerkki Teollisuus Oy"
NOTICE = ("SYNTEETTINEN TESTILASKU / SYNTHETIC TEST INVOICE - ei oikea lasku. "
          "Kaikki nimet, osoitteet ja tunnukset on keksitty.")
GRID_FACTOR_G_PER_KWH = 26  # candidate factor from the handoff (Fingrid 2025 average): a labelled assumption
VAT = Decimal("0.255")
TAX_C_PER_KWH = Decimal("0.063")

SITES = {
    "A": dict(name="Site A", place="Tuotantohalli, Vantaa", address="Esimerkkitie 1, 01000 Vantaa",
              retailer="Esimerkkisähkö Oy", retailer_id="0000001-1", gsrn="643999000000000011",
              style=1, base_kwh=46000.0, season=0.12, noise=0.05, transfer_c=Decimal("2.60"),
              fee=Decimal("85.00"), folder="site-a", meter0=1_000_000),
    "B": dict(name="Site B", place="Varasto, Tampere", address="Näytekatu 2, 33100 Tampere",
              retailer="Näytesähkö Oyj", retailer_id="0000002-2", gsrn="643999000000000028",
              style=2, base_kwh=11500.0, season=0.20, noise=0.06, transfer_c=Decimal("3.10"),
              fee=Decimal("32.00"), folder="site-b", meter0=300_000),
}
PLANTS = {("A", 3): "duplicate", ("A", 9): "unit_mislabelled", ("A", 11): "estimated_reading",
          ("B", 5): "unit_mwh_legit", ("B", 8): "missing_month"}


def q2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), ROUND_HALF_UP)


def fi(value, decimals: int = 2) -> str:
    """Finnish number format: space thousands, decimal comma."""
    s = format(Decimal(value), f",.{decimals}f")
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", " ")


@dataclass
class Invoice:
    site: str
    month: int
    number: str
    issue: date
    due: date
    start: date
    end: date
    kwh: Decimal             # true consumption
    unit: str                # unit used in the line table: kWh or MWh
    printed: Decimal         # the figure as printed in that unit
    dec: int                 # decimals printed
    head_unit: str           # unit on the consumption headline (differs only when mislabelled)
    reading: str             # measured | estimated
    price_c: Decimal         # energy price, c/kWh
    energy: Decimal
    transfer: Decimal
    fee: Decimal
    tax: Decimal
    net: Decimal
    vat: Decimal
    total: Decimal
    meter_start: Decimal
    meter_end: Decimal
    prev_year: Decimal
    plant: str | None
    path: Path | None = None

    @property
    def period(self) -> str:
        return f"{YEAR}-{self.month:02d}"

    @property
    def qty(self) -> str:
        return f"{fi(self.printed, self.dec)} {self.unit}"

    @property
    def head_qty(self) -> str:
        return f"{fi(self.printed, self.dec)} {self.head_unit}"


def build_invoices(seed: int) -> list[Invoice]:
    rng = random.Random(seed)
    out: list[Invoice] = []
    for key, s in SITES.items():
        meter = Decimal(s["meter0"] + rng.randint(0, 99_999))
        for m in range(1, 13):
            plant = PLANTS.get((key, m))
            f = (1 + s["season"] * math.cos(2 * math.pi * (m - 1) / 12)) * (1 + s["noise"] * rng.uniform(-1, 1))
            kwh = Decimal(f"{s['base_kwh'] * f:.2f}")
            if plant == "unit_mwh_legit":
                kwh = kwh.quantize(Decimal(1), ROUND_HALF_UP)
                unit, printed, dec = "MWh", kwh / 1000, 3
            else:
                unit, printed, dec = "kWh", kwh, 2
            price_c = Decimal(f"{5.0 + 2.5 * math.cos(2 * math.pi * (m - 1) / 12) + rng.uniform(-0.8, 0.8):.2f}")
            energy = q2(kwh * price_c / 100)
            transfer = q2(kwh * s["transfer_c"] / 100)
            tax = q2(kwh * TAX_C_PER_KWH / 100)
            net = energy + transfer + s["fee"] + tax
            vat = q2(net * VAT)
            last = calendar.monthrange(YEAR, m)[1]
            end = date(YEAR, m, last)
            issue = end + timedelta(days=5)
            prev = q2(kwh * Decimal(f"{rng.uniform(0.9, 1.1):.4f}"))
            number = (f"A-{YEAR}-{m:04d}" if s["style"] == 1 else f"SN-{YEAR % 100}{m:02d}-{rng.randint(100, 999)}")
            out.append(Invoice(
                site=key, month=m, number=number, issue=issue, due=issue + timedelta(days=14),
                start=date(YEAR, m, 1), end=end, kwh=kwh, unit=unit, printed=printed, dec=dec,
                head_unit="MWh" if plant == "unit_mislabelled" else unit,
                reading="estimated" if plant == "estimated_reading" else "measured",
                price_c=price_c, energy=energy, transfer=transfer, fee=s["fee"], tax=tax, net=net, vat=vat,
                total=net + vat, meter_start=meter, meter_end=meter + kwh, prev_year=prev, plant=plant))
            meter += kwh  # a missing invoice still moves the meter: the next invoice shows the gap
    return out


class Doc:
    """A tiny PDF writer: lines of text at fixed columns."""

    def __init__(self, path: Path, title: str):
        self.c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
        self.c.setTitle(title)
        self.c.setAuthor("Synthetic data generator (make_invoices.py)")
        self.y = 800.0

    def text(self, x: float, s: str, bold: bool = False, size: float = 10, right: bool = False) -> None:
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        (self.c.drawRightString if right else self.c.drawString)(x, self.y, s)

    def down(self, dy: float) -> None:
        self.y -= dy

    def pair(self, label: str, value: str, vx: float = 200, bold: bool = False) -> None:
        self.text(50, label, bold=bold)
        self.text(vx, value, bold=bold)
        self.down(16)

    def table_row(self, desc: str, qty: str, price: str, amount: str, bold: bool = False,
                  xs=(300, 400, 540)) -> None:
        self.text(50, desc, bold=bold)
        for x, s in zip(xs, (qty, price, amount)):
            if s:
                self.text(x, s, bold=bold, right=True)
        self.down(16)

    def end_page(self) -> None:
        self.y = 40
        self.text(50, NOTICE, size=7)
        self.c.showPage()
        self.y = 800.0

    def save(self) -> None:
        self.c.save()


def fmt1(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def fmt2(d: date) -> str:
    return f"{d.day}.{d.month}.{d.year}"


def draw_style1(inv: Invoice, d: Doc) -> dict:
    s = SITES[inv.site]
    est = inv.reading == "estimated"
    d.text(50, s["retailer"], bold=True, size=14); d.down(16)
    d.text(50, f"Y-tunnus {s['retailer_id']}"); d.down(34)
    d.text(50, "SÄHKÖLASKU", bold=True, size=16); d.down(28)
    d.pair("Laskun numero", inv.number)
    d.pair("Laskun päiväys", fmt1(inv.issue))
    d.pair("Eräpäivä", fmt1(inv.due))
    d.pair("Asiakas", COMPANY)
    d.pair("Käyttöpaikka", f"{s['place']} ({s['address']})")
    d.pair("Käyttöpaikan tunnus", s["gsrn"])
    d.pair("Laskutuskausi", f"{fmt1(inv.start)} - {fmt1(inv.end)}")
    d.down(12)
    label = "Sähkön kulutus (arvio)" if est else "Sähkön kulutus"
    d.text(50, label, bold=True); d.text(300, inv.head_qty, bold=True, right=True); d.down(16)
    cons_quote = f"{label} {inv.head_qty}"
    if est:
        d.text(50, "Laskutus perustuu arvioituun kulutukseen. Tasaus tehdään myöhemmällä laskulla.", size=9)
        d.down(14)
    d.down(10)
    d.table_row("Kuvaus", "Määrä", "Hinta", "Summa EUR", bold=True)
    d.table_row("Sähköenergia", inv.qty, f"{fi(inv.price_c)} snt/kWh", fi(inv.energy))
    d.table_row("Sähkönsiirto", inv.qty, f"{fi(s['transfer_c'])} snt/kWh", fi(inv.transfer))
    d.table_row("Siirron perusmaksu", "1 kk", f"{fi(inv.fee)} EUR/kk", fi(inv.fee))
    d.table_row("Sähkövero (veroluokka II)", inv.qty, f"{fi(TAX_C_PER_KWH, 3)} snt/kWh", fi(inv.tax))
    d.down(10)
    d.text(50, "Veroton yhteensä"); d.text(540, f"{fi(inv.net)} EUR", right=True); d.down(16)
    d.text(50, "ALV 25,5 %"); d.text(540, f"{fi(inv.vat)} EUR", right=True); d.down(16)
    total_label = "Laskun loppusumma"
    d.text(50, total_label, bold=True); d.text(540, f"{fi(inv.total)} EUR", bold=True, right=True)
    total_quote = f"{total_label} {fi(inv.total)} EUR"
    d.end_page()
    # page 2
    d.text(50, "Laskun erittely - mittaustiedot", bold=True, size=14); d.down(30)
    d.pair("Mittauspaikan tunnus", s["gsrn"], vx=300)
    d.pair("Lukema jakson alussa", f"{fi(inv.meter_start)} kWh", vx=300)
    d.pair("Lukema jakson lopussa", f"{fi(inv.meter_end)} kWh", vx=300)
    d.pair("Lukematyyppi", "Arvio" if est else "Mitattu", vx=300)
    d.pair("Kulutus jaksolla", f"{fi(inv.kwh)} kWh", vx=300)
    d.pair("Vertailu: sama jakso edellisenä vuonna", f"{fi(inv.prev_year)} kWh", vx=300)
    d.down(20)
    d.text(50, "Maksutiedot", bold=True); d.down(18)
    d.pair("Saaja", s["retailer"], vx=300)
    d.pair("Tilinumero", "FI00 0000 0000 0000 00", vx=300)
    d.pair("Viitenumero", f"1234 {inv.month:02d}67 89", vx=300)
    d.pair("Eräpäivä", fmt1(inv.due), vx=300)
    d.end_page()
    return dict(consumption_page=1, consumption_quote=cons_quote, total_page=1, total_quote=total_quote)


def unit_price(c_per_kwh: Decimal, unit: str, decimals: int = 2) -> str:
    if unit == "kWh":
        return f"{fi(c_per_kwh, decimals)} c/kWh"
    return f"{fi(c_per_kwh * 10, 2)} EUR/MWh"


def draw_style2(inv: Invoice, d: Doc) -> dict:
    s = SITES[inv.site]
    d.text(50, s["retailer"], bold=True, size=14); d.down(16)
    d.text(50, f"Y-tunnus {s['retailer_id']}"); d.down(34)
    d.text(50, "LASKU", bold=True, size=16); d.down(28)
    d.pair("Laskunro", inv.number, vx=220)
    d.pair("Päivämäärä", fmt2(inv.issue), vx=220)
    d.pair("Eräpäivä", fmt2(inv.due), vx=220)
    d.pair("Asiakas", COMPANY, vx=220)
    d.pair("Toimituspiste", f"{s['place']}, {s['address']}", vx=220)
    d.pair("Mittauspisteen tunnus", s["gsrn"], vx=220)
    d.pair("Laskutuskausi", f"{fmt2(inv.start)} - {fmt2(inv.end)}", vx=220)
    d.down(20)
    total_label = "Maksettava yhteensä"
    d.text(50, total_label, bold=True, size=12); d.text(540, f"{fi(inv.total)} EUR", bold=True, size=12, right=True)
    d.down(18)
    total_quote = f"{total_label} {fi(inv.total)} EUR"
    d.text(50, "Josta arvonlisäveroa"); d.text(540, f"{fi(inv.vat)} EUR", right=True); d.down(24)
    d.text(50, "Laskun rivit ja mittaustiedot ovat seuraavalla sivulla.", size=9)
    d.end_page()
    # page 2
    d.text(50, "Laskun rivit", bold=True, size=14); d.down(30)
    d.table_row("Kuvaus", "Määrä", "Yksikköhinta", "Summa EUR", bold=True, xs=(280, 400, 540))
    cons_label = "Sähköenergia"
    d.table_row(cons_label, inv.qty, unit_price(inv.price_c, inv.unit), fi(inv.energy), xs=(280, 400, 540))
    cons_quote = f"{cons_label} {inv.qty}"
    d.table_row("Sähkönsiirto", inv.qty, unit_price(s["transfer_c"], inv.unit), fi(inv.transfer), xs=(280, 400, 540))
    d.table_row("Perusmaksu", "1 kk", f"{fi(inv.fee)} EUR/kk", fi(inv.fee), xs=(280, 400, 540))
    d.table_row("Sähkövero lk II", inv.qty, unit_price(TAX_C_PER_KWH, inv.unit, 3), fi(inv.tax), xs=(280, 400, 540))
    d.down(8)
    d.text(50, "Yhteensä (alv 0 %)"); d.text(540, f"{fi(inv.net)} EUR", right=True); d.down(16)
    d.text(50, "ALV 25,5 %"); d.text(540, f"{fi(inv.vat)} EUR", right=True); d.down(30)
    d.text(50, "Mittaustiedot", bold=True); d.down(18)
    d.pair("Lukema alku", f"{fi(inv.meter_start)} kWh", vx=300)
    d.pair("Lukema loppu", f"{fi(inv.meter_end)} kWh", vx=300)
    d.pair("Lukematyyppi", "Mitattu", vx=300)
    d.pair("Edellisen vuoden vastaava jakso", f"{fi(inv.prev_year)} kWh", vx=300)
    d.end_page()
    return dict(consumption_page=2, consumption_quote=cons_quote, total_page=1, total_quote=total_quote)


def file_name(inv: Invoice, copy: bool = False) -> str:
    stem = f"A_Sahkolasku_{inv.period}" if inv.site == "A" else f"B_Lasku_{inv.period}"
    return f"{stem} (1).pdf" if copy else f"{stem}.pdf"


def write_invoice(inv: Invoice, path: Path) -> dict:
    d = Doc(path, f"Synthetic test invoice {inv.number}")
    info = (draw_style1 if SITES[inv.site]["style"] == 1 else draw_style2)(inv, d)
    d.save()
    return info


def generate(out_dir: Path, root: Path = Path("."), seed: int = 2025) -> dict:
    """Write the PDFs and answer_key.json into out_dir. Returns the answer key."""
    out_dir, root = Path(out_dir), Path(root)
    invoices = build_invoices(seed)
    entries, planted = [], []
    for inv in invoices:
        if inv.plant == "missing_month":
            planted.append(dict(kind="missing_month", site=SITES[inv.site]["name"], period=inv.period, file=None,
                                note="No invoice exists for this month. The next invoice's opening meter "
                                     "reading is higher than this month's missing closing reading would be."))
            continue
        folder = out_dir / SITES[inv.site]["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        copies = [False, True] if inv.plant == "duplicate" else [False]
        for copy in copies:
            path = folder / file_name(inv, copy)
            info = write_invoice(inv, path)
            rel = Path(os.path.relpath(path, root)).as_posix()
            kind = ("duplicate" if copy else None) if inv.plant == "duplicate" else inv.plant
            entries.append(dict(
                file=rel, site=SITES[inv.site]["name"], period=inv.period, invoice_number=inv.number,
                consumption=dict(page=info["consumption_page"], quote=info["consumption_quote"],
                                 printed_value=float(inv.printed), printed_unit=inv.head_unit,
                                 true_kwh=float(inv.kwh)),
                invoice_total=dict(page=info["total_page"], quote=info["total_quote"],
                                   value=float(inv.total), unit="EUR"),
                reading_type=inv.reading, planted=kind))
            if inv.plant in ("unit_mislabelled", "estimated_reading", "unit_mwh_legit") or copy:
                note = {
                    "unit_mislabelled": "Headline says MWh but the figure is kWh (table rows and meter readings say kWh). "
                                        "Implausible as MWh; flag for a person.",
                    "estimated_reading": "Estimated consumption ('arvio'), reading type 'Arvio'. Flag; it is still counted.",
                    "unit_mwh_legit": "Legitimately printed in MWh. Normalise to kWh (x1000); not an error.",
                }.get(inv.plant, "Second copy of the same invoice (same site, period, number and amount). Exclude it.")
                planted.append(dict(kind="duplicate" if copy else inv.plant, site=SITES[inv.site]["name"],
                                    period=inv.period, file=rel, note=note))
    expected = {}
    for key, s in SITES.items():
        uniq = [i for i in invoices if i.site == key and i.plant != "missing_month"]
        kwh = sum((i.kwh for i in uniq), Decimal(0))
        expected[s["name"]] = dict(
            months_covered=len(uniq), months_missing=[i.period for i in invoices
                                                      if i.site == key and i.plant == "missing_month"],
            total_kwh=float(kwh), total_mwh=float(kwh / 1000),
            scope2_tco2e=float(kwh * GRID_FACTOR_G_PER_KWH / 1_000_000))
    key = dict(
        note="Synthetic test data. Not real invoices, companies or people.", generated_by="src/make_invoices.py",
        seed=seed, year=YEAR, company=COMPANY, grid_factor_g_per_kwh_assumed=GRID_FACTOR_G_PER_KWH,
        expected_if_every_problem_is_handled_correctly=dict(
            note="Sums of true consumption over unique invoices, in true units. A site with a missing month is "
                 "incomplete: the sum covers only the months that have an invoice. Scope 2 uses the assumed factor.",
            sites=expected),
        planted=planted, invoices=entries)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "answer_key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return key


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="data/invoices")
    ap.add_argument("--root", default=".")
    ap.add_argument("--seed", type=int, default=2025)
    args = ap.parse_args()
    key = generate(Path(args.out), Path(args.root), args.seed)
    print(f"Wrote {len(key['invoices'])} invoices and answer_key.json to {args.out}")
    for p in key["planted"]:
        print(f"  {p['kind']:<18} {p['site']} {p['period']}")
    for site, e in key["expected_if_every_problem_is_handled_correctly"]["sites"].items():
        print(f"  {site}: {e['months_covered']} months, {e['total_mwh']:.3f} MWh, {e['scope2_tco2e']:.3f} tCO2e"
              + (f" (missing {', '.join(e['months_missing'])})" if e["months_missing"] else ""))


if __name__ == "__main__":
    main()
