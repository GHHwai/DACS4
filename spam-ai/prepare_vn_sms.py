"""Convert the Vietnamese Quality-Assured SMS Scam Dataset into spam-ai's train CSV format.

Source: https://github.com/trannguyenthaituan251209/vietnamese_sms_dataset (CC BY 4.0)
Paper : Tran et al. (2026), "Vietnamese SMS Dataset with Quality Assurance", IEEE Access.

What this script does (zero data leakage):
  1. Uses ONLY the official `train.csv` split of the SMS dataset.
  2. Drops duplicates and removes any message that also appears in either the
     SMS dataset's `test.csv` OR `data/test/chat_test.csv`.
  3. Restores anonymised PII placeholders (`[MONEY]`, `[NUMBER]`, `[TIME]`,
     `[DATE]`, `[NAME]`, `[POINT]`) into natural Vietnamese values so that
     `features.py` normalises them the same way as live chat messages (prevents
     the model from overfitting to literal placeholder tokens).
  4. Maps the binary labels (`0` / `1`) to our 3 classes (`ham` / `spam` / `scam`):
       - label=0 with `[QC]`/`(QC)` tag (official advertising SMS) -> spam
       - label=0 without `[QC]`/`(QC)` (OTP, notices, receipts)    -> ham
       - label=1 matching pure commercial ads (no phishing cues)   -> spam
       - label=1 otherwise (scam, phishing, gambling, fake jobs)   -> scam
"""
import argparse
import os
import re

import pandas as pd

from features import strip_accents

HERE = os.path.dirname(os.path.abspath(__file__))

QC_RE = re.compile(r"\[QC\]|\(QC\)", re.IGNORECASE)
PURE_AD_RE = re.compile(
    r"bat dong san|bds\b|can ho|chung cu|dat nen|nha mat tien|chiet khau|"
    r"bang gia|chu dau tu|bai thuoc|gia truyen|xuong khop|dac tri|nha khoa|tham my|spa\b",
    re.IGNORECASE,
)
SCAM_CUE_RE = re.compile(
    r"https?://|www\.|stk|so tai khoan|dong phi|nop phi|otp|cong an|vksnd|toa an|"
    r"bi khoa|tam khoa|trung thuong|88|bet|casino|no hu|tai xiu|xoc dia|ban ca|"
    r"viec nhe|ctv|lam nhiem vu|rut tien|chuyen gap|chuyen nham|bao lanh",
    re.IGNORECASE,
)


def restore_placeholders(text: str) -> str:
    """Replace anonymisation tags with realistic values before features.py runs."""
    t = str(text).strip()
    # Context-aware [NUMBER] so hand_features detects bank accounts vs phone numbers.
    t = re.sub(
        r"(?i)\b(stk|so tai khoan|số tài khoản|tai khoan|tài khoản|tk|bidv|acb|tpbank|"
        r"vietcombank|vcb|mbbank|mb bank|sacombank|techcombank)\s*[:\-]?\s*\[NUMBER\]",
        r"\1 0123456789012",
        t,
    )
    t = re.sub(
        r"(?i)\b(zalo|lh|lien he|liên hệ|goi|gọi|sdt|sđt|hotline|cskh|dien thoai|"
        r"điện thoại|whatsapp|tel|call)\s*[:\-]?\s*\[NUMBER\]",
        r"\1 0912345678",
        t,
    )
    t = t.replace("[MONEY]", "500000đ")
    t = t.replace("[NUMBER]", "123456")
    t = t.replace("[TIME]", "17h00")
    t = t.replace("[DATE]", "15/12/2026")
    t = t.replace("[NAME]", "Nguyễn Văn A")
    t = t.replace("[POINT]", "500 điểm")
    return re.sub(r"\s+", " ", t).strip()


def map_label(raw_msg: str, binary_label: int) -> str:
    if binary_label == 0:
        return "spam" if QC_RE.search(raw_msg) else "ham"
    plain = strip_accents(raw_msg.lower())
    if PURE_AD_RE.search(plain) and not SCAM_CUE_RE.search(plain):
        return "spam"
    return "scam"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-csv", required=True, help="Path to vietnamese_sms_dataset train.csv")
    ap.add_argument("--test-csv", required=True, help="Path to vietnamese_sms_dataset test.csv (for leakage check)")
    ap.add_argument("--out", default=os.path.join(HERE, "data", "train", "vn_sms_real.csv"))
    args = ap.parse_args()

    tr = pd.read_csv(args.train_csv)
    te = pd.read_csv(args.test_csv)
    tr["message"] = tr["message"].astype(str).str.strip()
    te["message"] = te["message"].astype(str).str.strip()

    raw_n = len(tr)
    tr = tr.drop_duplicates(subset="message")
    test_set = set(te["message"])
    leaked_sms = tr["message"].isin(test_set)
    tr = tr[~leaked_sms].reset_index(drop=True)

    rows = []
    for msg, lab in zip(tr["message"], tr["label"]):
        label3 = map_label(msg, int(lab))
        rows.append({
            "text": restore_placeholders(msg),
            "label": label3,
            "source": "vn_sms_real_ieee2026",
        })
    out_df = pd.DataFrame(rows).drop_duplicates(subset="text").reset_index(drop=True)

    chat_test_path = os.path.join(HERE, "data", "test", "chat_test.csv")
    leaked_chat = 0
    if os.path.exists(chat_test_path):
        chat_test = pd.read_csv(chat_test_path)
        mask = out_df["text"].isin(set(chat_test["text"].astype(str).str.strip()))
        leaked_chat = int(mask.sum())
        out_df = out_df[~mask].reset_index(drop=True)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    out_df.to_csv(args.out, index=False, encoding="utf-8")

    print(f"Input rows         : {raw_n}")
    print(f"Removed sms-test   : {int(leaked_sms.sum())}")
    print(f"Removed chat-test  : {leaked_chat}")
    print(f"Saved              : {len(out_df)} -> {args.out}")
    print(f"Class distribution : {out_df['label'].value_counts().to_dict()}")


if __name__ == "__main__":
    main()
