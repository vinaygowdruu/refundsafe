"""Task 6.4: no full phone number in logs or screens."""

import logging

import pytest

from refundsafe.masking import MaskPhones, mask_name, mask_phones


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Call 9876543210 now", "Call XXXXXX3210 now"),
        ("+91 98765 43210", "XXXXXX3210"),
        ("+91-9876543210,", "XXXXXX3210,"),
        ("09876543210", "XXXXXX3210"),
        ("98765-43210", "XXXXXX3210"),
        ("two: 9876543210/9123456789", "two: XXXXXX3210/XXXXXX6789"),
        ("UPI reference 436512349876", "UPI reference 436512349876"),
        ("Rs 1234567890", "Rs 1234567890"),  # Indian mobile numbers start with 6 to 9
        ("NEFT-7781", "NEFT-7781"),
        ("", ""),
    ],
)
def test_phones_are_masked(text, expected):
    assert mask_phones(text) == expected


@pytest.mark.parametrize(("name", "masked"), [("Asha Rao", "A***"), ("ಆಶಾ", "ಆ***"), ("", "***")])
def test_names_are_masked(name, masked):
    assert mask_name(name) == masked


def test_logs_are_masked(caplog):
    log = logging.getLogger("masking-test")
    caplog.handler.addFilter(MaskPhones())
    log.warning("Customer %s called %s", "x", "9876543210")
    try:
        raise ValueError("bad number 9876543210")
    except ValueError:
        log.exception("Failed")
    assert "9876543210" not in caplog.text
    assert "XXXXXX3210" in caplog.text
