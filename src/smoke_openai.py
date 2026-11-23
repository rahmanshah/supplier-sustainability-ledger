"""Manual smoke test for openai_client: one real API call with a synthetic invoice line.

Run by hand from the repo root (needs OPENAI_API_KEY and MODEL_EXTRACT in .env):
    uv run python src/smoke_openai.py
Never run from pytest (it is outside tests/ and not named test_*). It costs one small API call and
writes the raw request/response to data/model_calls/smoke_<UTC time>.json. The API key is never printed.
"""
import json
import os
import sys

from pydantic import BaseModel, Field

import openai_client

LINE = "Sähkön kulutus 12 345,67 kWh"  # synthetic, same line as the test fixtures
EXPECTED = 12345.67


class Consumption(BaseModel):
    kwh: float = Field(description="Electricity consumption in kWh, as a plain number")


def redact(text: str) -> str:
    """Error messages can echo part of the key; strip the whole key if it appears."""
    key = os.environ.get("OPENAI_API_KEY")
    return text.replace(key, "[redacted]") if key else text


def main() -> int:
    model = openai_client.extract_model()
    print(f"model requested: {model}")
    try:
        parsed, text, path = openai_client.structured_call(
            model=model,
            system="Extract the electricity consumption in kWh from the invoice line. "
                   "Finnish number format: space groups thousands, comma is the decimal separator.",
            prompt=LINE, schema=Consumption, tag="smoke")
    except Exception as e:  # noqa: BLE001 - report and exit 1
        print(f"call failed: {type(e).__name__}: {redact(str(e))}", file=sys.stderr)
        return 1
    record = json.loads(path.read_text(encoding="utf-8"))
    print(f"model used:      {record.get('model_version')}")
    print(f"raw file:        {path}")
    print(f"raw text:        {text}")
    print(f"parsed:          {parsed!r}")
    if parsed is None:
        print("parsed is None: the output did not validate (see the raw file)", file=sys.stderr)
        return 1
    print(f"matches {EXPECTED}: {parsed.kwh == EXPECTED}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
