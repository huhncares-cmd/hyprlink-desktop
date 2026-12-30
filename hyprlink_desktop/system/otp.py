"""Finds the one-time code in a notification.

The app has the same rules (OneTimeCode.kt), both are tested with the same examples (otp.json). A word
like "code" or "TAN" has to be near the number, and numbers that are clearly something else, such as
an amount, a time, a year or an order number, do not count.
"""

from __future__ import annotations

import re

_L = "0-9A-Za-zÀ-ɏ"  # letters and digits, the same in Python and Java
_START, _END = f"(?<![{_L}])", f"(?![{_L}])"

# These words name a code.
_STRONG = re.compile(
    f"{_START}(?:(?i:[{_L}-]*codes?)|TAN|(?i:(?:sms|push|m|chip|photo|foto)-?tan)|(?i:(?:[{_L}]+-)?(?:pin|otp|2fa|mfa))"
    f"|(?i:einmal-?(?:passwort|kennwort))|(?i:one-?time[ -](?:password|pin)))(?:-[{_L}]+)?{_END}"
)
# With these a code is likely.
_WEAK = re.compile(
    f"(?i){_START}(?:log-?in|sign-?in|anmeld[{_L}]*|einlogg[{_L}]*|bestätig[{_L}]*|verifi[{_L}]*|verify|sicherheits[{_L}]*|security|token|auth"
    f"|authenti(?:cat|fi[zc])[{_L}]*|autorisier[{_L}]*|authori[sz][{_L}]*|freigabe|zwei-?faktor[{_L}-]*|two-?factor|einmal[{_L}]+|passwor[dt]|kennwort){_END}"
)
_OTHER_CODE = re.compile(
    "(?i)(?:^(?:de|en|uni)|rabatt|gutschein|promo|aktions|discount|coupon|voucher|gift|referral|bar|qr|post|postal|zip|area|source|quell|fehler|error|exit"
    "|status|country|länder|farb|product|vs)[ -]?codes?$"
)
_NUMBER = re.compile(r"(?<![0-9])([0-9]{4,8}|[0-9]{3}[-\s][0-9]{3})(?![0-9])")
_UNIT = re.compile(f"^(?:[{_L}]|[.,:/-][0-9]|\\s?[0-9]|\\s*(?:[€$£%]|(?i:eur|euro|usd|chf|gbp|uhr|[gm]b|km|kg|min|minuten|minutes|punkte|points){_END}))")
_OTHER_NUMBER = re.compile(
    f"(?:[{_L}]|[+*#€$£]|[0-9][.,:/\\s-]"
    f"|{_START}(?i:(?:bestell|rechnung|auftrag|paket|sendung|kunden|vertrag|ticket)[{_L}]*|order|invoice|parcel|package|shipment|tracking|customer|ref|reference)"
    r"(?i:[\s-]*(?:id|nr|nummer|no|number))?[.:]*\s*"
    f"|{_START}(?i:konto|karte|card|account)(?i:[\\s-]*(?:nr|nummer|no|number)[.:]*)?\\s*"
    f"|{_START}(?i:endet auf|ending in|ending with|endziffern?|version|build|tel|telefon|phone|hotline|call|plz|um|at|ab|bis|von|until|since|seit|jahr)[.:]?\\s*)$"
)
_YEAR = re.compile("^(?:19|20)[0-9]{2}$")
_NAMED = re.compile(r"(?:(?i:code|pin|otp)|TAN)\s*(?i:is|ist|lautet)?\s*[:=]?\s*$")
_REACH = 100
_NEAR = 25


def _distance(words: list[tuple[int, int]], start: int, end: int) -> int:
    return min((max(a - end, start - b, 0) for a, b in words), default=10_000)


def extract_otp(title: str, text: str) -> str:
    whole = f"{title} {text}"
    strong = [m.span() for m in _STRONG.finditer(whole) if not _OTHER_CODE.search(whole[max(0, m.start() - 10):m.end()])]
    weak = [m.span() for m in _WEAK.finditer(whole)]
    best, best_score = "", 10_000
    for m in _NUMBER.finditer(whole):
        before, digits = whole[max(0, m.start() - 40):m.start()], re.sub(r"[^0-9]", "", m.group(1))
        if _UNIT.search(whole[m.end():]) or _OTHER_NUMBER.search(before) or (_YEAR.search(digits) and not _NAMED.search(before)):
            continue
        near, likely = _distance(strong, *m.span()), _distance(weak, *m.span())
        if near <= _REACH:
            score = near
        elif likely <= (_REACH if len(digits) == 6 else _NEAR):
            score = _REACH + likely
        else:
            continue
        if score < best_score:
            best, best_score = digits, score
    return best
