"""Classify messages with the trained model and explain the decision.

Usage:
    python predict.py "Chúc mừng bạn trúng thưởng, nhận quà tại bit.ly/abc"
    python predict.py            # interactive mode, type messages one by one
"""
import os
import sys

import joblib
import numpy as np

from features import HAND_FEATURE_LABELS  # noqa: F401  (also needed to unpickle the model)

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(HERE, "models", "spam_model.joblib")


def load_model(path: str = MODEL_PATH) -> dict:
    return joblib.load(path)


def _probabilities(clf, x) -> np.ndarray:
    if hasattr(clf, "predict_proba"):
        return clf.predict_proba(x)[0]
    scores = clf.decision_function(x)[0]          # LinearSVC has no probabilities:
    exp = np.exp(scores - scores.max())           # softmax turns scores into 0..1
    return exp / exp.sum()


def _feature_weights(clf, class_index: int):
    """How much each feature pushes towards the predicted class (linear models / NB)."""
    if hasattr(clf, "coef_"):
        return np.asarray(clf.coef_[class_index]).ravel()
    if hasattr(clf, "feature_log_prob_"):
        logp = clf.feature_log_prob_
        return logp[class_index] - logp.mean(axis=0)
    if hasattr(clf, "feature_importances_"):
        return clf.feature_importances_
    return None


def _pretty(name: str) -> str:
    group, _, feat = name.partition("__")
    if group == "hand":
        return HAND_FEATURE_LABELS.get(feat, feat)
    feat = (feat.replace("urltoken", "<link>").replace("moneytoken", "<money>")
                .replace("phonetoken", "<phone>").replace("numtoken", "<number>"))
    if group == "word":
        return f'word "{feat}"'
    return f'text piece "{feat.strip()}"'


def predict(text: str, bundle: dict, top_k: int = 5) -> dict:
    pipe = bundle["pipeline"]
    features, clf = pipe.named_steps["features"], pipe.named_steps["clf"]
    x = features.transform([text])
    probs = _probabilities(clf, x)
    idx = int(np.argmax(probs))
    label = clf.classes_[idx]

    reasons = []
    weights = _feature_weights(clf, idx)
    if label != "ham" and weights is not None:
        names = features.get_feature_names_out()
        row = x.tocsr()
        contrib = {j: row[0, j] * weights[j] for j in row.indices}
        # ignore features that only nudge the decision a tiny bit
        cutoff = 0.1 * max([c for c in contrib.values() if c > 0], default=0)
        contrib = {j: c for j, c in contrib.items() if c > cutoff}
        seen = set()
        # hand-made reasons first (most readable), then words, then char pieces
        for group in ("hand__", "word__", "char__"):
            for j, c in sorted(contrib.items(), key=lambda kv: -kv[1]):
                if c <= 0 or not names[j].startswith(group):
                    continue
                txt = _pretty(names[j])
                if txt not in seen:
                    seen.add(txt)
                    reasons.append(txt)
                if len([r for r in reasons if not r.startswith("text piece")]) >= top_k:
                    break
        reasons = reasons[:top_k]

    return {
        "label": label,
        "score": round(float(1.0 - probs[list(clf.classes_).index("ham")]), 4),  # P(not ham)
        "probabilities": {c: round(float(p), 4) for c, p in zip(clf.classes_, probs)},
        "reasons": reasons,
        "model": bundle["model_name"],
    }


def _show(result: dict, text: str):
    icon = {"ham": "OK  ", "spam": "SPAM", "scam": "SCAM"}[result["label"]]
    probs = "  ".join(f"{k}={v:.2f}" for k, v in result["probabilities"].items())
    print(f"[{icon}] {text}\n       {probs}")
    for r in result["reasons"]:
        print(f"       - {r}")


if __name__ == "__main__":
    bundle = load_model()
    if len(sys.argv) > 1:
        for t in sys.argv[1:]:
            _show(predict(t, bundle), t)
    else:
        print(f"Model: {bundle['model_name']} (trained {bundle['trained_at']}). Empty line to quit.")
        while True:
            t = input("> ").strip()
            if not t:
                break
            _show(predict(t, bundle), t)
