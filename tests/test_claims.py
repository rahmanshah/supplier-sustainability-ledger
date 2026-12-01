import pytest
from pydantic import ValidationError

from claims import Claim
from conftest import fact


def test_fact_needs_source_page_and_quote():
    for missing in ("source_file", "page", "quote"):
        kw = dict(type="fact", method="extracted", site="A", period="2026-03", quantity="electricity_consumed",
                  value=1.0, unit="kWh", source_file="a.pdf", page=1, quote="1 kWh")
        kw[missing] = None
        with pytest.raises(ValidationError, match="source_file, page and quote"):
            Claim.new(**kw)


def test_unit_must_fit_quantity():
    with pytest.raises(ValidationError, match="not allowed for electricity_consumed"):
        fact(unit="tCO2e")


def test_period_kind_follows_quantity():
    with pytest.raises(ValidationError, match="YYYY-MM"):
        fact(period="2026")
    with pytest.raises(ValidationError, match="YYYY-MM"):
        fact(period="2026-13")
    with pytest.raises(ValidationError, match=r"must be YYYY\b(?!-)"):
        Claim.new(type="computed", method="computed", site="A", period="2026-03", quantity="total_energy",
                  value=1.0, unit="MWh", inputs=["f:abc"])


def test_type_method_pairs():
    with pytest.raises(ValidationError, match="cannot have method"):
        Claim.new(type="fact", method="computed", site="A", period="2026-03", quantity="electricity_consumed",
                  value=1.0, unit="kWh", source_file="a.pdf", page=1, quote="1 kWh")


def test_computed_needs_inputs_and_site():
    with pytest.raises(ValidationError, match="needs inputs"):
        Claim.new(type="computed", method="computed", site="A", period="2026", quantity="total_energy",
                  value=1.0, unit="MWh")
    with pytest.raises(ValidationError, match="site is required"):
        Claim.new(type="computed", method="computed", period="2026", quantity="total_energy",
                  value=1.0, unit="MWh", inputs=["f:abc"])


def test_assumption_needs_reference_and_note_but_no_site():
    ok = Claim.new(type="assumption", method="reference", period="2025", quantity="grid_emission_factor",
                   value=26.0, unit="gCO2/kWh", source_file="https://www.fingrid.fi/...", notes="Fingrid 2025 average")
    assert ok.id.startswith("a:") and ok.site is None
    with pytest.raises(ValidationError, match="needs a note"):
        Claim.new(type="assumption", method="reference", period="2025", quantity="grid_emission_factor",
                  value=26.0, unit="gCO2/kWh", source_file="https://www.fingrid.fi/...")


def test_id_is_deterministic_and_content_based():
    assert fact().id == fact().id
    assert fact().id != fact(page=2).id
    assert fact().id != fact(source_file="other.pdf").id
    assert fact().id.startswith("f:") and len(fact().id) == 12


def test_scope2_is_co2_only_so_tco2e_is_rejected():
    kw = dict(type="computed", method="computed", site="A", period="2026", quantity="scope2_location_based",
              value=1.0, inputs=["c:x"])
    Claim.new(unit="tCO2", **kw)
    with pytest.raises(ValidationError, match="not allowed for scope2_location_based"):
        Claim.new(unit="tCO2e", **kw)
