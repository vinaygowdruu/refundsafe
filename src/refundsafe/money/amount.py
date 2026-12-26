"""Money is always a whole number of paise."""


def check_paise(amount: int) -> int:
    if type(amount) is not int:  # bool is refused too
        raise TypeError(f"Amount must be a whole number of paise, not {amount!r}")
    if amount <= 0:
        raise ValueError(f"Amount must be above zero, not {amount}")
    return amount
