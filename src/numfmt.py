"""Does a number appear in a piece of text, however the invoice formats it?

Finnish invoices write 12 345,67 (space thousands, decimal comma); English sources write 12,345.67.
Instead of parsing numbers out of the quote (where "3 123,50" could be 3 and 123,50, or 3123,50), we
render the claimed value every plausible way and look for each rendering as a whole token
(sources.bounded_find). A value that only matches as the tail of a larger number does not count.
"""
from decimal import Decimal

from sources import bounded_find, normalise

# (thousands separator, decimal separator)
_STYLES = [("", ","), ("", "."), (" ", ","), (" ", "."), (".", ","), (",", ".")]


def renderings(value: float, max_decimals: int = 3) -> list[str]:
    """Plausible printed forms of `value`, with the natural number of decimals and zero-padded ones."""
    d = Decimal(str(value)).normalize()
    natural = max(0, -d.as_tuple().exponent)
    out: list[str] = []
    for decimals in range(natural, max(natural, max_decimals) + 1):
        text = format(abs(d).quantize(Decimal(1).scaleb(-decimals)), "f")
        whole, _, frac = text.partition(".")
        for group, dec in _STYLES:
            w = whole
            if group:
                w = format(int(whole), ",").replace(",", group)
            form = w + (dec + frac if decimals else "")
            if d < 0:
                form = "-" + form
            if form not in out:
                out.append(form)
    return out


def value_in_text(value: float, text: str) -> bool:
    """True if some rendering of `value` occurs in `text` as a whole number."""
    hay = normalise(text)
    return any(bounded_find(hay, r, numeric=True) for r in renderings(value))
