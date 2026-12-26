"""Money is always a whole number of paise."""

import re


def check_paise(amount: int) -> int:
    if type(amount) is not int:  # bool is refused too
        raise TypeError(f"Amount must be a whole number of paise, not {amount!r}")
    if amount <= 0:
        raise ValueError(f"Amount must be above zero, not {amount}")
    return amount


def rupees_to_paise(rupees: str) -> int:
    """'1,400' or '1400.50' to paise, exactly. Never goes through a decimal number."""
    found = re.fullmatch(r"([0-9]{1,12})(?:\.([0-9]{1,2}))?", rupees.replace(",", "").strip())
    if not found:
        raise ValueError("The amount must look like 1,400 or 1400.50")
    return check_paise(int(found[1]) * 100 + int((found[2] or "0").ljust(2, "0")))
