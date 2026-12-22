"""Train and compare classic ML models for ham / spam / scam detection.

Usage:
    python train.py                      # uses data/train/*.csv and data/test/*.csv
    python train.py --min-df 2           # ignore rare words once you have more data

Every CSV needs the columns: text,label   (label = ham | spam | scam)
An optional "source" column is kept for statistics.

Outputs:
    models/spam_model.joblib     best model (loaded by predict.py / serve.py)
    reports/metrics.json         all numbers
    reports/report.md            readable comparison table for your thesis
    reports/confusion_*.png      confusion matrices (if matplotlib is installed)
"""
import argparse
import glob
import json
import os
import time

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.model_selection import GridSearchCV, StratifiedKFold, cross_val_predict
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC
from sklearn.tree import DecisionTreeClassifier

from features import HandFeatures, model_view

LABELS = ["ham", "spam", "scam"]
HERE = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
def load_folder(folder: str) -> pd.DataFrame:
    files = sorted(glob.glob(os.path.join(folder, "*.csv")))
    if not files:
        return pd.DataFrame(columns=["text", "label", "source"])
    frames = []
    for path in files:
        df = pd.read_csv(path)
        if "source" not in df.columns:
            df["source"] = os.path.basename(path)
        frames.append(df[["text", "label", "source"]])
    df = pd.concat(frames, ignore_index=True)
    df["text"] = df["text"].astype(str).str.strip()
    df["label"] = df["label"].astype(str).str.strip().str.lower()
    bad = df[~df["label"].isin(LABELS)]
    if len(bad):
        print(f"  ! dropping {len(bad)} rows with unknown labels: {sorted(bad['label'].unique())}")
    df = df[df["label"].isin(LABELS) & (df["text"] != "")]
    return df.drop_duplicates(subset="text").reset_index(drop=True)


# --------------------------------------------------------------------------
# Model = features + classifier
# --------------------------------------------------------------------------
def make_features(min_df: int) -> FeatureUnion:
    return FeatureUnion([
        # words and word pairs, e.g. "trung thuong", "chuyen khoan"
        ("word", TfidfVectorizer(preprocessor=model_view, ngram_range=(1, 2),
                                 min_df=min_df, sublinear_tf=True)),
        # 3-5 character pieces: robust to typos and tricks like "Zal0", "tr.ung th.uong"
        ("char", TfidfVectorizer(preprocessor=model_view, analyzer="char_wb",
                                 ngram_range=(3, 5), min_df=min_df, sublinear_tf=True)),
        # our domain-knowledge features (links, OTP, urgency, money...)
        ("hand", HandFeatures()),
    ])


CANDIDATES = {
    "naive_bayes": (MultinomialNB(), {"clf__alpha": [0.01, 0.05, 0.1, 0.5, 1.0]}),
    "logistic_regression": (
        LogisticRegression(max_iter=5000, class_weight="balanced"),
        {"clf__C": [0.5, 1, 5, 10, 50]},
    ),
    "linear_svm": (
        LinearSVC(class_weight="balanced"),
        {"clf__C": [0.05, 0.1, 0.5, 1, 5]},
    ),
    "decision_tree": (
        DecisionTreeClassifier(class_weight="balanced", random_state=42),
        {"clf__max_depth": [None, 10, 20], "clf__min_samples_leaf": [1, 2, 4]},
    ),
}


def save_confusion_png(cm, title, path):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, ax = plt.subplots(figsize=(4.2, 3.8))
    ax.imshow(cm, cmap="Blues")
    ax.set_xticks(range(len(LABELS)), LABELS)
    ax.set_yticks(range(len(LABELS)), LABELS)
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Actual")
    ax.set_title(title, fontsize=10)
    for i in range(len(LABELS)):
        for j in range(len(LABELS)):
            ax.text(j, i, int(cm[i, j]), ha="center", va="center",
                    color="white" if cm[i, j] > cm.max() / 2 else "black")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-dir", default=os.path.join(HERE, "data", "train"))
    ap.add_argument("--test-dir", default=os.path.join(HERE, "data", "test"))
    ap.add_argument("--min-df", type=int, default=1,
                    help="ignore words seen in fewer documents (use 2-3 with big data)")
    ap.add_argument("--folds", type=int, default=5)
    args = ap.parse_args()

    os.makedirs(os.path.join(HERE, "models"), exist_ok=True)
    os.makedirs(os.path.join(HERE, "reports"), exist_ok=True)

    print("Loading data ...")
    train = load_folder(args.train_dir)
    test = load_folder(args.test_dir)
    if len(test):  # never let a test message leak into training
        leaked = train["text"].isin(set(test["text"]))
        if leaked.any():
            print(f"  removed {leaked.sum()} training rows that also appear in the test set")
        train = train[~leaked].reset_index(drop=True)
    print(f"  train: {len(train)} messages  {train['label'].value_counts().to_dict()}")
    print(f"  test : {len(test)} messages  {test['label'].value_counts().to_dict() if len(test) else '(none)'}")

    X, y = train["text"].tolist(), train["label"].to_numpy()
    folds = min(args.folds, int(train["label"].value_counts().min()))
    cv = StratifiedKFold(n_splits=folds, shuffle=True, random_state=42)

    results = {}
    best_name, best_score, best_model = None, -1.0, None
    for name, (clf, grid) in CANDIDATES.items():
        t0 = time.time()
        pipe = Pipeline([("features", make_features(args.min_df)), ("clf", clf)])
        search = GridSearchCV(pipe, grid, scoring="f1_macro", cv=cv, n_jobs=-1)
        search.fit(X, y)

        # cross-validated predictions with the best settings -> confusion matrix
        cv_pred = cross_val_predict(search.best_estimator_, X, y, cv=cv, n_jobs=-1)
        res = {
            "best_params": search.best_params_,
            "cv_f1_macro": round(float(search.best_score_), 4),
            "cv_report": classification_report(y, cv_pred, labels=LABELS,
                                               output_dict=True, zero_division=0),
            "cv_confusion": confusion_matrix(y, cv_pred, labels=LABELS).tolist(),
            "train_seconds": round(time.time() - t0, 1),
        }
        if len(test):
            test_pred = search.best_estimator_.predict(test["text"].tolist())
            res["test_f1_macro"] = round(float(f1_score(test["label"], test_pred,
                                                        labels=LABELS, average="macro")), 4)
            res["test_report"] = classification_report(test["label"], test_pred, labels=LABELS,
                                                       output_dict=True, zero_division=0)
            cm = confusion_matrix(test["label"], test_pred, labels=LABELS)
            res["test_confusion"] = cm.tolist()
            res["test_errors"] = [
                {"text": t, "actual": a, "predicted": p}
                for t, a, p in zip(test["text"], test["label"], test_pred) if a != p
            ]
            save_confusion_png(cm, f"{name} (test set)",
                               os.path.join(HERE, "reports", f"confusion_{name}.png"))
        results[name] = res
        print(f"  {name:20s} CV macro-F1 = {res['cv_f1_macro']:.3f}"
              + (f"   test macro-F1 = {res['test_f1_macro']:.3f}" if len(test) else "")
              + f"   ({res['train_seconds']}s)  {search.best_params_}")

        # choose the winner on cross-validation only (the test set stays untouched)
        if res["cv_f1_macro"] > best_score:
            best_name, best_score, best_model = name, res["cv_f1_macro"], search.best_estimator_

    print(f"\nBest model (by cross-validation): {best_name}")
    # retrain the winner on ALL training data before saving
    best_model.fit(X, y)
    bundle = {
        "pipeline": best_model,
        "model_name": best_name,
        "labels": list(best_model.classes_),
        "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "n_train": len(train),
        "metrics": results[best_name],
    }
    joblib.dump(bundle, os.path.join(HERE, "models", "spam_model.joblib"))

    with open(os.path.join(HERE, "reports", "metrics.json"), "w", encoding="utf-8") as f:
        json.dump({"best_model": best_name, "data": {
            "train": train["label"].value_counts().to_dict(),
            "test": test["label"].value_counts().to_dict() if len(test) else {},
            "train_sources": train["source"].value_counts().to_dict(),
        }, "models": results}, f, ensure_ascii=False, indent=2)

    write_markdown_report(results, best_name, train, test)
    print("Saved models/spam_model.joblib, reports/metrics.json, reports/report.md")
    if len(test) and results[best_name]["test_errors"]:
        print("\nMistakes of the best model on the test set:")
        for e in results[best_name]["test_errors"]:
            print(f"  [{e['actual']} -> {e['predicted']}] {e['text']}")


def write_markdown_report(results, best_name, train, test):
    has_test = len(test) > 0
    lines = ["# Spam / scam classifier: model comparison", "",
             f"Training messages: {len(train)} {train['label'].value_counts().to_dict()}  ",
             f"Test messages: {len(test)}" + (f" {test['label'].value_counts().to_dict()}" if has_test else ""),
             "", "| Model | CV macro-F1 | " + ("Test macro-F1 | Scam precision | Scam recall | " if has_test else "")
             + "Best parameters |",
             "|---|---|" + ("---|---|---|" if has_test else "") + "---|"]
    for name, r in results.items():
        row = f"| {name}{' **(best)**' if name == best_name else ''} | {r['cv_f1_macro']:.3f} | "
        if has_test:
            s = r["test_report"]["scam"]
            row += f"{r['test_f1_macro']:.3f} | {s['precision']:.2f} | {s['recall']:.2f} | "
        row += f"`{r['best_params']}` |"
        lines.append(row)
    lines += ["", "CV = stratified k-fold cross-validation on the training set (used to pick the model).",
              "The test set is never used for training or model selection."]
    if has_test:
        lines += ["", f"## Test-set confusion matrix ({best_name})", "",
                  "| actual \\ predicted | " + " | ".join(LABELS) + " |", "|---|---|---|---|"]
        for lab, row in zip(LABELS, results[best_name]["test_confusion"]):
            lines.append(f"| **{lab}** | " + " | ".join(str(v) for v in row) + " |")
        errs = results[best_name]["test_errors"]
        if errs:
            lines += ["", "## Mistakes on the test set", ""]
            lines += [f"- actual **{e['actual']}**, predicted **{e['predicted']}**: {e['text']}" for e in errs]
    with open(os.path.join(HERE, "reports", "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
