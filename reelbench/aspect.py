"""Picture shape (display aspect ratio) fixes for rips that look squished.

A video stores W x H pixels plus a flag saying how wide the picture should be
shown (the display aspect ratio, DAR).  DVDs are 720x480 or 720x576 and rely on
that flag to be 4:3 or 16:9; when the flag is missing or wrong the picture looks
squeezed or stretched.  We fix it two ways:

  * flag only (default): set the display size.  Lossless, no resizing.
  * square pixels: resize to the right shape and clear the flag, for players
    that ignore it.  Re-encode only.

The target ratio always means the shape of the *final* picture, after cropping.
"""
from fractions import Fraction

NAMED = {"4:3": Fraction(4, 3), "16:9": Fraction(16, 9), "1.85:1": Fraction(185, 100),
         "2:1": Fraction(2), "2.20:1": Fraction(22, 10), "2.35:1": Fraction(235, 100),
         "2.39:1": Fraction(239, 100)}


def parse(text):
    """'16:9', '16/9', '2.35' or '2.35:1' -> Fraction; ''/'keep'/None -> None."""
    if text is None:
        return None
    t = str(text).strip().lower().replace(" ", "")
    if t in ("", "keep", "source", "none"):
        return None
    try:
        if ":" in t or "/" in t:
            a, b = t.replace("/", ":").split(":")
            r = Fraction(a) / Fraction(b)
        else:
            r = Fraction(t)
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"'{text}' isn't a picture shape. Use something like 16:9, 4:3 or 2.35.") from None
    if not Fraction(1, 2) < r < 4:
        raise ValueError(f"'{text}' is outside the usual range (between 0.5 and 4 wide per tall).")
    return r


def sar_for(dar, w, h):
    """Pixel aspect ratio that makes a w x h picture display at dar."""
    return (Fraction(dar) * h / w).limit_denominator(2000)


def display_size(dar, h):
    """Display size (keeping the height) for the display-dimensions flag."""
    return int(round(h * float(dar))), int(h)


def square_size(dar, h):
    """Even width for a square-pixel picture of height h."""
    return int(round(h * float(dar) / 2)) * 2, int(h)


def label(dar):
    if dar is None:
        return "as in the source"
    for name, v in NAMED.items():
        if abs(float(v) - float(dar)) < 0.004:
            return name
    return f"{float(dar):.2f}:1"
