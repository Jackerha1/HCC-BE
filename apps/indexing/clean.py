"""Text cleaning before chunking [Hợp đồng: pre_processing_rules].

Always applied: control characters and the byte-order replacement mark are removed, and "<|" / "|>"
lose their bar. `remove_extra_spaces` turns runs of three or more newlines into one blank line and
runs of two or more horizontal spaces into one space; `remove_urls_emails` drops e-mail addresses and
URLs (markdown links keep their text, markdown images are kept whole).
"""

import re

CONTROL = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F\xEF\xBF\xBE]")
MANY_NEWLINES = re.compile(r"\n{3,}")
MANY_SPACES = re.compile(r"[\t\f\r\x20  ᠎ -   　]{2,}")
EMAIL = re.compile(r"([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)")
MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)]+)\)")
URL = re.compile(r"https?://\S+")
LEADING_SYMBOLS = re.compile(r"^[ -⁯⸀-⹿　-〿\"#$%&'()*+,./:;<=>?@^_`~]+")


def base(text: str) -> str:
    text = text.replace("<|", "<").replace("|>", ">")
    text = CONTROL.sub("", text)
    return text.replace("￾", "")


def remove_extra_spaces(text: str) -> str:
    text = MANY_NEWLINES.sub("\n\n", text)
    return MANY_SPACES.sub(" ", text)


def remove_urls_emails(text: str) -> str:
    text = EMAIL.sub("", text)
    images: list[str] = []

    def keep(match):
        images.append(match.group(0))
        return f"\x00IMG{len(images) - 1}\x00"

    text = MD_IMAGE.sub(keep, text)
    text = MD_LINK.sub(r"\1", text)
    text = URL.sub("", text)
    for index, image in enumerate(images):
        text = text.replace(f"\x00IMG{index}\x00", image)
    return text


def clean(text: str, rules: list[dict] | None) -> str:
    text = base(text)
    for rule in rules or []:
        if not rule.get("enabled"):
            continue
        if rule.get("id") == "remove_extra_spaces":
            text = remove_extra_spaces(text)
        elif rule.get("id") == "remove_urls_emails":
            text = remove_urls_emails(text)
    return text


def strip_leading_symbols(text: str) -> str:
    """A chunk never starts with punctuation (quotes, brackets, dots...): those are dropped."""
    return LEADING_SYMBOLS.sub("", text)
