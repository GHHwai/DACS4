# Spam / scam message detector (classic machine learning)

Classifies chat messages as **ham** (normal), **spam** (ads, promotions) or **scam** (fraud, phishing, fake jobs, OTP theft).
It uses only methods from a standard machine learning course: TF-IDF features, hand-made features, and
Naive Bayes / Logistic Regression / Linear SVM / Decision Tree from scikit-learn. No deep learning, no external AI API.

## Files

| File | What it does |
|---|---|
| `features.py` | Text cleaning (lowercase, remove accents, replace links/money/phone numbers with tokens) and hand-made scam features |
| `train.py` | Loads the data, compares 4 models with cross-validation + grid search, saves the best one and a report |
| `predict.py` | Classifies a message and explains *why* (`python predict.py "text"`) |
| `serve.py` | Small HTTP service for the Laravel app: `POST /classify {"text": "..."}` |
| `data/train/*.csv` | Training data, columns `text,label,source` |
| `data/test/*.csv` | Held-out test data: **never** used for training or choosing the model |

## Quick start

```bash
pip install -r requirements.txt
python train.py                 # -> models/spam_model.joblib, reports/report.md
python predict.py "Chúc mừng bạn trúng thưởng, nhận quà tại bit.ly/abc"
python serve.py                 # http://127.0.0.1:8001
```

## How it works

1. **Preprocessing.** Text is lowercased and accents are removed ("Trúng thưởng" → "trung thuong") because people type both ways.
   Links, money amounts, phone numbers and long account numbers are replaced by `urltoken`, `moneytoken`, `phonetoken`, `numtoken`.
2. **Features** (combined with `FeatureUnion`):
   - word TF-IDF, 1-2 words ("trung thuong", "chuyen khoan")
   - character TF-IDF, 3-5 characters, so typos and tricks like "Zal0" still match
   - 18 hand-made features: link present, link shortener, suspicious domain (.xyz, .top...), imitation domain (`brand-xxx`),
     phone/account number, money, OTP, urgency, "account locked", transfer request, prize, fee, verify/login, guaranteed profit,
     claims to be police/tax, capital letters, exclamation marks
3. **Models.** Each is tuned with `GridSearchCV` (stratified 5-fold, macro-F1). The best one by cross-validation is saved.
4. **Explanation.** For the predicted class, `predict.py` multiplies each feature value by the model's weight and shows the
   features that pushed hardest. This becomes the "why was this flagged" text in the UI.

## Adding more data (most important next step)

Put any CSV with `text,label` columns (and optionally `source`) into `data/train/` and run `python train.py` again.
Labels must be `ham`, `spam` or `scam`. Duplicates and messages that also appear in the test set are removed automatically.

Recommended sources:
- Vietnamese SMS spam dataset (Pham & Le-Hong 2016, arXiv:1705.04003): ham/spam, mostly operator ads
- `adamtc/scam_dialogues` on Hugging Face: Vietnamese scam conversations (synthetic, so check samples by hand)
- `visolex/ViSpamReviews`: use only the non-spam reviews as extra **ham**
- UCI SMS Spam Collection: English ham/spam
- Your own messages written from public scam warnings (police, banks, Zalo), plus reports collected in the app

Once you have a few thousand messages, use `python train.py --min-df 2` to ignore very rare words.

Keep `data/test/` **chat-style and hand-checked**, and add to it over time. That is the number you report.

## How the website uses it (already connected)

`Website-simulation/app/Services/HttpSpamDetector.php` posts each new text message to `POST http://127.0.0.1:8001/classify`
and `ChatService::scan()` stores the answer (`spam_label`, `spam_score`, `spam_reasons`, `scanned_at`). The website never
trusts the answer blindly: unknown labels or missing scores are ignored, calls time out after 0.5 s, and if the service is
down the message is simply delivered unscanned (fail-open, with a 15 s circuit breaker).

`./scripts/dev.sh` (in `Website-simulation/`) trains `models/spam_model.joblib` on its first run and starts `serve.py`.
After retraining, **restart `serve.py`** (it loads the model once at start-up). No change is needed on the Laravel side.
`CHAT_SPAM_THRESHOLD` in the website's `.env` decides how confident the model must be before a message is flagged.
