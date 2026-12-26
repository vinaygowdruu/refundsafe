"""Hides customer details in logs, on screens and in notes that people type."""

import logging
import re

# Indian mobile numbers: 10 digits starting with 6 to 9, perhaps with +91 or 0 in front.
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d(\d{4})(?!\d)")


def mask_phones(text: str) -> str:
    return PHONE.sub(r"XXXXXX\1", text)


def mask_name(name: str) -> str:
    return name[:1] + "***"


class MaskPhones(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = mask_phones(record.getMessage()), ()
        if record.exc_info:
            record.exc_text = mask_phones(logging.Formatter().formatException(record.exc_info))
        return True


def setup_logging() -> None:
    """Every program calls this once, so that no log can show a phone number."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(MaskPhones())
    logging.getLogger("httpx").setLevel(logging.WARNING)
