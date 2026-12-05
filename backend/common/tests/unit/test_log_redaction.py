"""The PESEL filter on the log handlers (common/log_redaction.py)."""

import logging

import pytest
from common.log_redaction import MASK, RedactPesel, install, is_pesel, redact

PESEL = "44051401359"  # a valid checksum, the usual documentation example


@pytest.mark.parametrize(
    ("digits", "expected"),
    [
        (PESEL, True),
        ("44051401358", False),  # wrong check digit
        ("44151401353", False),  # month 15 is no month in any century
        ("4405140135", False),  # 10 digits
    ],
    ids=["valid", "bad-checksum", "bad-month", "too-short"],
)
def test_a_pesel_is_told_by_its_checksum_and_month(digits, expected):
    assert is_pesel(digits) is expected


def test_redact_masks_a_pesel_and_leaves_other_numbers():
    # Arrange: a DICOM UID part of 11 digits and a longer number are not a PESEL
    text = f"pacjentka {PESEL}, UID 1.2.840.12345678901.3, id 440514013591"

    # Act
    redacted = redact(text)

    # Assert
    assert redacted == f"pacjentka {MASK}, UID 1.2.840.12345678901.3, id 440514013591"


def _record(msg, args=None, exc_info=None):
    return logging.LogRecord("test", logging.ERROR, __file__, 1, msg, args, exc_info)


def test_the_filter_masks_the_formatted_message():
    # Arrange
    record = _record("report of %s failed", (PESEL,))

    # Act
    kept = RedactPesel().filter(record)

    # Assert
    assert kept is True
    assert record.getMessage() == f"report of {MASK} failed"


def test_the_filter_masks_the_traceback():
    # Arrange
    try:
        raise ValueError(f"bad value {PESEL}")
    except ValueError as exc:
        record = _record("failed", exc_info=(type(exc), exc, exc.__traceback__))

    # Act
    RedactPesel().filter(record)

    # Assert
    formatted = logging.Formatter().format(record)
    assert PESEL not in formatted
    assert f"bad value {MASK}" in formatted


def test_install_puts_the_filter_once_on_every_handler():
    # Arrange
    logger = logging.getLogger("test_install_puts_the_filter")
    handlers = [logging.NullHandler(), logging.NullHandler()]
    for handler in handlers:
        logger.addHandler(handler)

    # Act
    install(logger)
    install(logger)

    # Assert
    try:
        assert [len(h.filters) for h in handlers] == [1, 1]
    finally:
        for handler in handlers:
            logger.removeHandler(handler)


@pytest.mark.parametrize("name", ["", "django"], ids=["root", "django"])
def test_the_console_handlers_of_the_logging_setting_carry_the_filter(name):
    # pytest adds its own capture handlers during a test; the setting's are StreamHandlers
    handlers = [h for h in logging.getLogger(name).handlers if type(h) is logging.StreamHandler]

    assert handlers
    assert all(any(isinstance(f, RedactPesel) for f in h.filters) for h in handlers)
