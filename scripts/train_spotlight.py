"""Train the offline desktop intent model and optionally evaluate real Qwen plans."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from taskdive.agents.intent_model import CORPUS, WEIGHTS, IntentModel  # noqa: E402


def evaluate(path: Path) -> int:
    from taskdive.agents.desktop_plan import (
        NLP_CONFIG,
        DesktopError,
        compile_command,
        start_language_server,
    )
    from taskdive.enclave import PIIEnclave
    from taskdive.graph.vlm_client import LlamaServerClient

    start_language_server()
    examples = json.loads(path.read_text(encoding="utf-8"))
    correct = false_actions = 0
    with LlamaServerClient(NLP_CONFIG) as client:
        for i, (phrase, expected) in enumerate(examples, 1):
            enclave = PIIEnclave()
            try:
                plan = compile_command(phrase, client, enclave)
                actual = "|".join(
                    s.action
                    + (":" + enclave.vault.detokenize(s.value) if s.value else "")
                    for s in plan.steps
                )
            except DesktopError:
                actual = ""
            finally:
                enclave.vault.clear()
            if expected == actual:
                correct += 1
            else:
                print(f"Mismatch on example {i}", flush=True)
                false_actions += int(not expected and bool(actual))
    print(f"Exact plans or expected refusals: {correct}/{len(examples)}")
    print(f"Unexpected actions on negatives: {false_actions}")
    return int(correct != len(examples))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--evaluate",
        type=Path,
        help="Plan a JSON test set locally without executing it",
    )
    args = parser.parse_args()
    data = CORPUS.read_bytes()
    model = IntentModel.train(data)
    model.save(WEIGHTS)
    n = sum(map(len, json.loads(data).values()))
    print(
        f"Trained {len(model.labels)} classes on {n} templates. Saved {WEIGHTS}.",
        flush=True,
    )
    return evaluate(args.evaluate) if args.evaluate else 0


if __name__ == "__main__":
    raise SystemExit(main())
