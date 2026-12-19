"""Keep secrets out of the second brain: passwords, usernames, API keys, tokens and payment details are removed from
the user's own material before anything is saved or sent to a model, unless the message contains the word "yolo".
"""
import re

MARK = "[🔒 removed]"
YOLO = re.compile(r"\byolo\b", re.I)

_PATTERNS = [
    # "password: hunter2", "my username is alex", "api key = …": these words are only ever followed by the secret
    re.compile(r"(?i)\b(?:pass(?:word|wd|code|phrase)|pwd|user\s?name|user\s?id|api[\s_-]?key|secret[\s_-]?key|"
               r"access[\s_-]?key)\b(\s*(?:is\s+|[:=]\s*|-\s*))(\S+)"),
    # "OTP 482913", "cvv 123", "pin: 4321": only when a number follows
    re.compile(r"(?i)\b(?:pin|otp|cvv|cvc)\b(\s*(?:is\s+|[:=]\s*)?)(\d{3,8})\b"),
    # "token: abc123…", "login is alex99": common words, so the value must follow ':' '=' 'is' and contain a digit
    re.compile(r"(?i)\b(?:token|secret|login)\b(\s*(?:is\s+|[:=]\s*))(?=\S*\d)(\S+)"),
    # bank account numbers
    re.compile(r"(?i)\b(?:account|a/c|acc)\.?\s*(?:no|number|#)?\.?(\s*[:\-]?\s*)(\d[\d\s-]{7,20}\d)"),
]
_TOKENS = re.compile("|".join([
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----",
    r"\bsk-[A-Za-z0-9_-]{20,}",                     # OpenAI-style keys
    r"\bAKIA[0-9A-Z]{16}\b",                         # AWS
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",                  # GitHub
    r"\bgithub_pat_\w{20,}",
    r"\bglpat-[\w-]{20,}",                            # GitLab
    r"\bxox[abprs]-[\w-]{10,}",                       # Slack
    r"\bAIza[0-9A-Za-z_-]{35}",                       # Google
    r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b",                # Telegram bot token
    r"\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}",       # JWT
    r"\b[\w.-]{2,}@(?:ok\w+|ybl|ibl|axl|paytm|upi|apl|icici|sbi|hdfcbank)\b",  # UPI ids
    r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b",              # IBAN
    # long random-looking strings (mixed letters and digits): keys, secrets, session ids
    r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{32,}\b",
]))
_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n = n * 2 - 9 if n > 4 else n * 2
        total, alt = total + n, not alt
    return total % 10 == 0


def redact(text: str) -> tuple[str, int]:
    """-> (text with secrets replaced, how many were removed)"""
    if not text:
        return text, 0
    count = 0

    def sub_value(m: re.Match) -> str:
        nonlocal count
        count += 1
        return m.group(0)[: m.start(m.lastindex) - m.start(0)] + MARK

    for p in _PATTERNS:
        text = p.sub(sub_value, text)

    def sub_all(m: re.Match) -> str:
        nonlocal count
        count += 1
        return MARK

    text = _TOKENS.sub(sub_all, text)

    def sub_card(m: re.Match) -> str:
        nonlocal count
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            count += 1
            return MARK
        return m.group(0)

    text = _CARD.sub(sub_card, text)
    return text, count


def wants_secrets(text: str) -> bool:
    return bool(YOLO.search(text or ""))


def strip_yolo(text: str) -> str:
    return re.sub(r"\s{2,}", " ", YOLO.sub("", text)).strip()
