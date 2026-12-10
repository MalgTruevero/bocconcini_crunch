import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import inspect
import os
import time
from typing import Any, Dict, List

from test_11x_aghi_diagnostico import (
    NEEDLES,
    build_hard_corpus,
    diagnose_answer,
    estimate_tokens,
    make_client,
)


def inspect_stepwise_internals(bocconcini_mod: Any) -> None:
    fn = getattr(bocconcini_mod, "ask_stepwise", None)
    print("=== FIRMA ask_stepwise ===")
    try:
        print(inspect.signature(fn))
    except Exception as e:
        print("Errore signature:", e)

    print("\n=== SORGENTE ask_stepwise (prime 120 righe) ===")
    try:
        src = inspect.getsource(fn)
        lines = src.splitlines()
        for i, line in enumerate(lines[:120], start=1):
            print(f"{i:3d}: {line}")
        if len(lines) > 120:
            print(f"... ({len(lines) - 120} righe aggiuntive)")
    except Exception as e:
        print("Sorgente non disponibile via inspect:", e)


def check_corpus_positions(corpus: str, target_ids: List[str]) -> None:
    print("\n=== POSIZIONE NEL CORPUS ===")
    for n in NEEDLES:
        if n.needle_id not in target_ids:
            continue
        pos_anchor = corpus.find(n.anchor_phrase)
        pos_val = corpus.find(n.expected_value)
        pos_code = corpus.find(n.expected_code)
        print(
            f"[{n.needle_id}] anchor={pos_anchor} | code({n.expected_code})={pos_code} "
            f"| val({n.expected_value})={pos_val}"
        )
        if pos_anchor != -1:
            start = max(0, pos_anchor - 120)
            end = min(len(corpus), pos_anchor + 260)
            snippet = corpus[start:end].replace("\n", " \\n ")
            print(f"    Estratto attorno all'ancora: {snippet}")


def run_inspection(cog_tokens: int = 2040, multiplier: float = 3.0) -> None:
    import bocconcini  # type: ignore

    inspect_stepwise_internals(bocconcini)

    corpus = build_hard_corpus(cog_tokens=cog_tokens, multiplier=multiplier)
    print(f"\nCorpus: {len(corpus)} chars (~{estimate_tokens(corpus)} tok stimati) a {multiplier}x")

    subset = [n for n in NEEDLES if n.needle_id in ("N3", "N6")]
    check_corpus_positions(corpus, [n.needle_id for n in subset])

    sub_prompt = (
        "Estrai dal testo SOLO i parametri per questi due punti, indicando CODICE e VALORE esatti:\n"
        + "\n".join(
            f"- {n.needle_id} ({n.anchor_phrase} | {n.condition_note})"
            for n in subset
        )
    )
    targets = [n.anchor_phrase for n in subset]

    client = make_client(bocconcini)
    if hasattr(client, "calibra"):
        try:
            client.calibra()
        except Exception:
            pass

    t0 = time.perf_counter()
    res: Any = bocconcini.ask_stepwise(
        client,
        corpus,
        sub_prompt,
        targets=targets,
        temperature=0.0,
    )
    elapsed = time.perf_counter() - t0

    print(f"\n=== RISULTATO SOLO N3 & N6 ({elapsed:.2f}s) ===")
    if isinstance(res, dict):
        for k, v in res.items():
            if k == "text":
                print("text:\n" + str(v))
            else:
                print(f"{k}: {v}")
        answer = str(res.get("text", ""))
    else:
        print(res)
        answer = str(res)

    diag = diagnose_answer(answer)
    print("\n=== DIAGNOSI SU N3 & N6 ===")
    for d in diag:
        if d["id"] in ("N3", "N6"):
            print(f"[{d['id']}] {d['status']} -> Atteso: {d['expected']}\n    Diagnosi: {d['reason']}")


if __name__ == "__main__":
    cog = int(os.environ.get("COG_TOKENS", "2040"))
    mult = float(os.environ.get("MULTIPLIER", "3.0"))
    run_inspection(cog_tokens=cog, multiplier=mult)
