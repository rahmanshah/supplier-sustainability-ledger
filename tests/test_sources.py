import numfmt
import sources
from conftest import make_pdf


def pages(*texts):
    return [sources.normalise(t) for t in texts]


def test_quote_found_across_line_breaks_and_nbsp():
    p = pages("Sähkön kulutus\n12 345,67   kWh")
    assert sources.find_pages(p, "Sähkön kulutus 12 345,67 kWh") == [1]


def test_quote_is_case_sensitive_and_verbatim():
    p = pages("Sähkön kulutus 12 345,67 kWh")
    assert sources.find_pages(p, "sähkön kulutus 12 345,67 kWh") == []
    assert sources.find_pages(p, "Sähkön kulutus 12 345,68 kWh") == []


def test_quote_cannot_start_inside_a_larger_number():
    p = pages("Edellinen kulutus 112 345,67 kWh")
    assert sources.find_pages(p, "12 345,67 kWh") == []
    assert sources.find_pages(pages("kulutus 1,234 kWh"), "234 kWh") == []


def test_minus_sign_is_kept():
    p = pages("Hyvitys -120 kWh")
    assert sources.find_pages(p, "Hyvitys -120 kWh") == [1]
    assert sources.find_pages(p, "120 kWh") == []  # the positive part of a credit is not a match
    assert sources.find_pages(pages("Hyvitys −120 kWh"), "Hyvitys -120 kWh") == [1]  # Unicode minus
    assert sources.find_pages(pages("Jakso 2026-03 120 kWh"), "120 kWh") == [1]  # a date hyphen is not a minus


def test_fragments_must_share_a_page():
    p = pages("Sähkön kulutus 12 345,67 kWh", "Laskun loppusumma 1 890,50 EUR")
    assert sources.find_pages(p, "Sähkön … 12 345,67 kWh") == [1]
    assert sources.find_pages(p, "Sähkön … 1 890,50 EUR") == []


def test_pdf_pages_roundtrip(tmp_path):
    f = make_pdf(tmp_path / "x.pdf", [["Sähkön kulutus 1 000 kWh"], ["Toinen sivu"]])
    got = sources.pdf_pages(f)
    assert len(got) == 2 and "Sähkön kulutus 1 000 kWh" in got[0]
    assert sources.pdf_pages(tmp_path / "missing.pdf") is None


def test_value_in_text_formats():
    assert numfmt.value_in_text(12345.67, "Sähkön kulutus 12 345,67 kWh")
    assert numfmt.value_in_text(12345.67, "Consumption 12,345.67 kWh")
    assert numfmt.value_in_text(12345.67, "kulutus 12345,67 kWh")
    assert numfmt.value_in_text(1890.5, "Loppusumma 1 890,50 EUR")  # trailing zero printed
    assert numfmt.value_in_text(120, "kulutus 120 kWh")
    assert numfmt.value_in_text(-120, "Hyvitys -120 kWh")


def test_value_in_text_rejects_look_alikes():
    assert not numfmt.value_in_text(12345.67, "kulutus 12 345,68 kWh")
    assert not numfmt.value_in_text(12345.67, "kulutus 112 345,67 kWh")
    assert not numfmt.value_in_text(12345.6, "kulutus 12 345,67 kWh")      # more decimals printed
    assert not numfmt.value_in_text(123.5, "kulutus 3 123,50 kWh")          # tail of 3 123,50
    assert not numfmt.value_in_text(120, "Hyvitys -120 kWh")                # sign lost
    assert not numfmt.value_in_text(12.3457, "kulutus 12 345,67 kWh")       # a kWh/MWh style mix-up
