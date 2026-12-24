"""Removes personal data (email addresses, phone numbers) from text before it is stored."""

import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"(?<![\w/:])(\+\d|\(?0\d)[\d ().-]{5,}\d")
MIN_PHONE_DIGITS = 9


def scrub(text: str) -> str:
    """Remove email addresses and phone numbers (long enough not to be a date)."""

    def phone(found: re.Match[str]) -> str:
        digits = sum(c.isdigit() for c in found[0])
        return "[removed]" if digits >= MIN_PHONE_DIGITS else found[0]

    return PHONE.sub(phone, EMAIL.sub("[removed]", text))
