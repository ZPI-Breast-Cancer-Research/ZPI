"""A logging filter that hides PESEL numbers in every log line of the backend and the workers.

The code does not log report text or patient data on purpose; this catches what slips through
anyway, e.g. an exception message that quotes a value. Names cannot be recognised this way, so
not logging the data stays the rule (docs/cybersecurity.md).
"""

import logging
import re

# 11 digits not glued to other digits; a DICOM UID part of 11 digits is told apart by the checksum
_CANDIDATE = re.compile(r"(?<!\d)\d{11}(?!\d)")
_WEIGHTS = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
MASK = "[PESEL]"


def is_pesel(digits: str) -> bool:
    """Whether 11 digits have a valid PESEL checksum and month (any century)."""
    if len(digits) != 11 or not digits.isdigit():
        return False
    check = (10 - sum(int(d) * w for d, w in zip(digits[:10], _WEIGHTS, strict=True)) % 10) % 10
    month = int(digits[2:4]) % 20
    return check == int(digits[10]) and 1 <= month <= 12


def redact(text: str) -> str:
    return _CANDIDATE.sub(lambda m: MASK if is_pesel(m.group()) else m.group(), text)


class RedactPesel(logging.Filter):
    """Replaces PESEL numbers in the message, its arguments and the traceback text."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = redact(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


def install(logger: logging.Logger) -> None:
    """Adds the filter to every handler of the logger (Celery sets up its own handlers)."""
    for handler in logger.handlers:
        if not any(isinstance(f, RedactPesel) for f in handler.filters):
            handler.addFilter(RedactPesel())
