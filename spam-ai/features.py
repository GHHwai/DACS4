"""Text cleaning + hand-made features for the spam/scam classifier.

Only classic ML tools are used (regex, TF-IDF, scikit-learn). No deep learning.
The saved model refers to the functions/classes in this file, so this module
must be importable whenever the model is loaded (train.py, predict.py, serve.py).
"""
import re
import unicodedata

import numpy as np
from scipy import sparse
from sklearn.base import BaseEstimator, TransformerMixin

# --------------------------------------------------------------------------
# 1. Regular expressions for things scammers like to include
# --------------------------------------------------------------------------
TLDS = r"com|vn|net|org|xyz|top|info|online|site|link|club|click|cc|icu|io|me|ly|gl|at|gd|shop|live"
URL_RE = re.compile(
    r"(?:https?://|www\.)\S+"                                   # http://... or www....
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:" + TLDS + r")\b(?:/\S*)?",     # bare domain: abc-xyz.top/path
    re.IGNORECASE,
)
MONEY_RE = re.compile(
    r"(?<!\w)\d+(?:[.,]\d+)*\s*(?:k|tr\d*|triệu|trieu|nghìn|nghin|ngàn|ngan|tỷ|ty|đ|vnd|vnđ|usd)(?!\w)"
    r"|\$\s?\d+(?:[.,]\d+)*",
    re.IGNORECASE,
)
PHONE_RE = re.compile(r"(?<!\d)(?:\+84|0)(?:[ .-]?\d){9}(?!\d)")   # Vietnamese phone numbers
LONG_NUMBER_RE = re.compile(r"(?<!\d)\d{9,16}(?!\d)")              # bank account / card numbers

URL_SHORTENERS = {"bit.ly", "tinyurl.com", "t.ly", "is.gd", "rb.gy", "cutt.ly",
                  "shorturl.at", "goo.gl", "s.id", "tiny.cc"}
SUSPICIOUS_TLDS = {"xyz", "top", "info", "online", "site", "link", "club",
                   "click", "cc", "icu", "shop", "live"}


# --------------------------------------------------------------------------
# 2. Text normalisation
# --------------------------------------------------------------------------
def strip_accents(text: str) -> str:
    """'Trúng thưởng' -> 'Trung thuong'. People type Vietnamese both ways."""
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return text.replace("đ", "d").replace("Đ", "D")


def normalize(text: str) -> str:
    """Lowercase, Unicode NFC, and replace URLs/money/phones/account numbers
    with placeholder tokens so the model learns the *pattern*, not the value."""
    text = unicodedata.normalize("NFC", str(text)).lower()
    text = URL_RE.sub(" urltoken ", text)
    text = MONEY_RE.sub(" moneytoken ", text)
    text = PHONE_RE.sub(" phonetoken ", text)
    text = LONG_NUMBER_RE.sub(" numtoken ", text)
    return re.sub(r"\s+", " ", text).strip()


def model_view(text: str) -> str:
    """The text the TF-IDF vectorizers see: normalised and without accents."""
    return strip_accents(normalize(text))


# --------------------------------------------------------------------------
# 3. Hand-made features (domain knowledge about scams)
# --------------------------------------------------------------------------
# Phrases are matched on accent-free lowercase text, as whole words.
KEYWORDS = {
    "kw_otp": ["otp", "ma xac nhan", "ma xac thuc", "verification code"],
    "kw_urgent": ["gap", "khan cap", "ngay lap tuc", "trong 24h", "trong 2h", "het han",
                  "truoc 23h", "urgent", "urgently", "immediately"],
    "kw_locked": ["bi khoa", "tam khoa", "khoa vinh vien", "khoa sim", "bi cat",
                  "suspended", "locked"],
    "kw_transfer": ["chuyen khoan", "chuyen tien", "chuyen giup", "chuyen gap", "chuyen ngay",
                    "stk", "so tai khoan", "nap tien", "nap toi thieu", "ck", "send me",
                    "transfer", "deposit"],
    "kw_prize": ["trung thuong", "trung giai", "nhan qua", "qua tang", "nhan thuong",
                 "tri an", "you won", "congratulations", "claim", "gift card"],
    "kw_fee": ["phi", "dong phi", "nop phi", "phi thu tuc", "fee"],
    "kw_verify": ["xac minh", "xac thuc", "cap nhat thong tin", "dang nhap", "verify",
                  "login", "confirm"],
    "kw_profit": ["loi nhuan", "cam ket", "hoan von", "gap doi", "nhan 3", "khong lo",
                  "profit"],
    "kw_authority": ["cong an", "co quan", "thue", "toa an", "vien kiem sat",
                     "dieu tra", "police"],
}
_KW_PATTERNS = {
    name: re.compile(r"\b(?:" + "|".join(re.escape(p) for p in phrases) + r")\b")
    for name, phrases in KEYWORDS.items()
}

HAND_FEATURE_NAMES = [
    "has_url", "url_shortener", "url_suspicious_tld", "url_hyphen_domain",
    "has_phone", "has_long_number", "has_money",
    *KEYWORDS.keys(),
    "caps_ratio", "exclamations",
]

# Human-readable explanations, used by predict.py to say *why*.
HAND_FEATURE_LABELS = {
    "has_url": "contains a link",
    "url_shortener": "uses a link shortener (bit.ly, ...)",
    "url_suspicious_tld": "link with a suspicious domain ending (.xyz, .top, ...)",
    "url_hyphen_domain": "link domain looks like an imitation (brand-xxx.xxx)",
    "has_phone": "contains a phone number",
    "has_long_number": "contains a bank account / card number",
    "has_money": "mentions an amount of money",
    "kw_otp": "asks about an OTP / verification code",
    "kw_urgent": "creates urgency",
    "kw_locked": "threatens that an account will be locked",
    "kw_transfer": "asks to transfer / deposit money",
    "kw_prize": "promises a prize or gift",
    "kw_fee": "asks for a fee",
    "kw_verify": "asks you to verify / log in",
    "kw_profit": "promises profit or guaranteed returns",
    "kw_authority": "claims to be police / tax / authorities",
    "caps_ratio": "lots of CAPITAL LETTERS",
    "exclamations": "lots of exclamation marks",
}


def _hosts(raw_lower: str):
    hosts = []
    for url in URL_RE.findall(raw_lower):
        host = re.sub(r"^https?://", "", url)
        host = re.sub(r"^www\.", "", host).split("/")[0].strip(".,)")
        hosts.append(host)
    return hosts


def hand_features(text: str) -> list:
    raw = unicodedata.normalize("NFC", str(text))
    raw_lower = raw.lower()
    plain = strip_accents(raw_lower)
    hosts = _hosts(raw_lower)

    feats = [
        float(bool(hosts)),
        float(any(h in URL_SHORTENERS for h in hosts)),
        float(any(h.rsplit(".", 1)[-1] in SUSPICIOUS_TLDS for h in hosts)),
        float(any("-" in h for h in hosts)),
        float(bool(PHONE_RE.search(raw))),
        float(bool(LONG_NUMBER_RE.search(PHONE_RE.sub(" ", raw)))),
        float(bool(MONEY_RE.search(raw_lower))),
    ]
    for name in KEYWORDS:
        feats.append(min(len(_KW_PATTERNS[name].findall(plain)), 3) / 3.0)

    letters = [c for c in raw if c.isalpha()]
    caps = sum(c.isupper() for c in letters) / len(letters) if letters else 0.0
    feats.append(caps if len(letters) >= 10 else 0.0)
    feats.append(min(raw.count("!"), 5) / 5.0)
    return feats


class HandFeatures(BaseEstimator, TransformerMixin):
    """scikit-learn transformer: list of texts -> matrix of hand-made features.
    All values are in [0, 1] and non-negative, so it also works with Naive Bayes."""

    def fit(self, X, y=None):
        return self

    def transform(self, X):
        return sparse.csr_matrix(np.array([hand_features(t) for t in X], dtype=float))

    def get_feature_names_out(self, input_features=None):
        return np.array(HAND_FEATURE_NAMES, dtype=object)
