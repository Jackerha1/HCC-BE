"""Field rules shared by the console payloads (messages are part of the API contract)."""

import re
from typing import Annotated

import pytz
from pydantic import AfterValidator

EMAIL_RE = re.compile(r"^[\w.!#$%&'*+\-/=?^`{|}~]+@([\w-]+\.)+[\w-]{2,}$")
PASSWORD_RE = re.compile(r"^(?=.*[a-zA-Z])(?=.*\d).{8,}$")
PASSWORD_RULE = "Password must contain letters and numbers, and the length must be at least 8 characters."

# Interface languages the console accepts (checked one by one against Dify 1.20.0).
LANGUAGES = (
    "en-US",
    "zh-Hans",
    "zh-Hant",
    "pt-BR",
    "es-ES",
    "fr-FR",
    "de-DE",
    "ja-JP",
    "ko-KR",
    "ru-RU",
    "it-IT",
    "uk-UA",
    "vi-VN",
    "pl-PL",
    "ro-RO",
    "tr-TR",
    "fa-IR",
    "sl-SI",
    "th-TH",
    "id-ID",
    "ar-TN",
    "hi-IN",
    "nl-NL",
)


def email(value: str) -> str:
    if not isinstance(value, str) or not EMAIL_RE.match(value):
        raise ValueError(f"{value} is not a valid email.")
    return value


def password(value: str) -> str:
    if not isinstance(value, str) or not PASSWORD_RE.match(value):
        raise ValueError(PASSWORD_RULE)
    return value


def is_valid_password(value: str) -> bool:
    return isinstance(value, str) and bool(PASSWORD_RE.match(value))


def timezone(value: str) -> str:
    if value not in pytz.all_timezones_set:
        raise ValueError(f"{value} is not a valid timezone.")
    return value


def language(value: str) -> str:
    if value not in LANGUAGES:
        raise ValueError(f"{value} is not a valid language.")
    return value


EmailStr = Annotated[str, AfterValidator(email)]
