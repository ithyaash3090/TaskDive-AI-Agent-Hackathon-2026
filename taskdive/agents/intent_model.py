"""Small, locally trained intent classifier for English desktop requests."""

from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

CORPUS = Path(__file__).with_name("desktop_intents.json")
STATE = Path(os.environ.get("TASKDIVE_STATE_DIR", Path(__file__).resolve().parents[2] / ".taskdive"))
WEIGHTS = STATE / "models/spotlight-intents.npz"
VERSION = b"spotlight-ridge-v1"


def features(phrase: str) -> dict[str, float]:
    """Combine word order with short character sequences tolerant of misspellings."""
    words = re.findall(r"[a-z0-9']+", phrase.lower())
    result = {word: 1.5 for word in words}
    for a, b in zip(words, words[1:]):
        result[f"{a} {b}"] = 1.1
    for word in words:
        padded = f"^{word}$"
        for size in (3, 4):
            for i in range(len(padded) - size + 1):
                result["#" + padded[i : i + size]] = 0.55
    return result


@dataclass
class IntentModel:
    labels: list[str]
    vocab: dict[str, int]
    coefficients: np.ndarray
    digest: str

    @classmethod
    def train(cls, data: bytes) -> IntentModel:
        """Fit one-vs-rest ridge scores in the dual for a small labelled corpus."""
        corpus = json.loads(data)
        labels = sorted(corpus)
        examples = [
            (features(s), i) for i, key in enumerate(labels) for s in corpus[key]
        ]
        vocab = {
            word: i
            for i, word in enumerate(sorted({w for row, _ in examples for w in row}))
        }
        x = np.zeros((len(examples), len(vocab)), dtype=np.float32)
        y = np.zeros((len(examples), len(labels)), dtype=np.float32)
        for i, (row, label) in enumerate(examples):
            for name, value in row.items():
                x[i, vocab[name]] = value
            y[i, label] = 1.0
        x /= np.linalg.norm(x, axis=1, keepdims=True)
        gram = x @ x.T
        gram.flat[:: len(gram) + 1] += 0.2
        coefficients = x.T @ np.linalg.solve(gram, y)
        return cls(
            labels, vocab, coefficients, hashlib.sha256(VERSION + data).hexdigest()
        )

    def predict(self, clause: str) -> tuple[str, float, float]:
        row = features(clause)
        norm = sum(v * v for v in row.values()) ** 0.5
        scores = np.zeros(len(self.labels))
        for word, value in row.items():
            if word in self.vocab:
                scores += self.coefficients[self.vocab[word]] * (value / norm)
        best, other = scores.argsort()[-2:][::-1]
        return (
            self.labels[best],
            float(scores[best]),
            float(scores[best] - scores[other]),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            labels=self.labels,
            vocab=list(self.vocab),
            coefficients=self.coefficients,
            digest=self.digest,
        )


@lru_cache(maxsize=1)
def load_intents() -> IntentModel:
    data = CORPUS.read_bytes()
    if WEIGHTS.is_file():
        try:
            with np.load(WEIGHTS, allow_pickle=False) as archive:
                if str(archive["digest"]) == hashlib.sha256(VERSION + data).hexdigest():
                    return IntentModel(
                        archive["labels"].tolist(),
                        {word: i for i, word in enumerate(archive["vocab"].tolist())},
                        archive["coefficients"],
                        str(archive["digest"]),
                    )
        except (OSError, ValueError, EOFError, KeyError, zipfile.BadZipFile):
            # This cache can be rebuilt offline after an interrupted setup.
            pass
    # A clean checkout works offline even before the optional training script runs.
    return IntentModel.train(data)
