import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import os
import time
from typing import Any, Dict

from test_11x_aghi_diagnostico import (
    NEEDLES,
    build_hard_corpus,
    build_prompt,
    diagnose_answer,
    estimate_tokens,
    make_client,
)


def _format_user_payload(corpus: str, prompt: str) -> str:
    return f"{prompt}\n\n---\nDOCUMENTO:\n{corpus}"


def run_chat_full_test(
    cog_tokens: int = 2040,
    multiplier: float = 11.0,
    auto_reduce: bool = True,
    use_ask_only: bool = False,
) -> None:
    import bocconcini as b  # type: ignore

    corpus = build_hard_corpus(cog_tokens=cog_tokens, multiplier=multiplier)
    prompt = build_prompt()
    full_prompt = _format_user_payload(corpus, prompt)

    print(f"Finestra cognitiva base: {cog_tokens} tok")
    print(f"Moltiplicatore target:   {multiplier}x (~{int(cog_tokens * multiplier)} tok)")
    print(f"Payload totale:          {len(full_prompt)} chars (~{estimate_tokens(full_prompt)} tok stimati)")
    print(f"Modalita:                {'b.ask()' if use_ask_only else f'client.chat_full(auto_reduce={auto_reduce})'}")

    system_msg = (
        "Sei un estrattore preciso. Rispondi in italiano usando solo i dati presenti nel documento. "
        "Per ogni punto (N1..N6) riporta esattamente codice e valore del caso specifico se presente, "
        "oppure MISSING se assente."
    )

    t0 = time.perf_counter()
    try:
        if use_ask_only:
            answer = b.ask(
                full_prompt,
                system=system_msg,
                temperature=0.0,
                auto_reduce=auto_reduce,
            )
            reply_tokens = None
            reply_meta: Dict[str, Any] = {}
        else:
            client = make_client(b)
            reply = client.chat_full(
                full_prompt,
                system=system_msg,
                temperature=0.0,
                auto_reduce=auto_reduce,
            )
            answer = reply.text or ""
            reply_tokens = reply.tokens
            reply_meta = dict(reply.meta or {})
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        kind = getattr(exc, "kind", type(exc).__name__)
        print(f"\n[!] Eccezione dopo {elapsed:.2f}s (kind={kind}): {exc}")
        part_reply = getattr(exc, "reply", None)
        if part_reply is not None:
            print("Partial text:", getattr(part_reply, "text", ""))
            print("Partial meta:", getattr(part_reply, "meta", {}))
        return

    elapsed = time.perf_counter() - t0
    diag = diagnose_answer(answer)
    ok_count = sum(1 for d in diag if d["status"] == "OK")

    print(f"\nTempo totale: {elapsed:.2f}s | Aghi esatti: {ok_count}/{len(NEEDLES)}")
    if reply_tokens is not None:
        print(f"reply.tokens: {reply_tokens}")
    if reply_meta:
        print("reply.meta:", reply_meta)

    print("\n--- DIAGNOSI COSTRUTTIVA ---")
    for d in diag:
        print(f"[{d['id']}] {d['status']} -> Atteso: {d['expected']}\n    Diagnosi: {d['reason']}")

    print("\n--- RISPOSTA MODELLO (reply.text) ---")
    print(answer)


if __name__ == "__main__":
    cog = int(os.environ.get("COG_TOKENS", "2040"))
    mult = float(os.environ.get("MULTIPLIER", "11.0"))
    auto_red = os.environ.get("AUTO_REDUCE", "1").strip().lower() in ("1", "true", "yes", "on")
    ask_only = os.environ.get("USE_ASK_ONLY", "0").strip().lower() in ("1", "true", "yes", "on")
    run_chat_full_test(
        cog_tokens=cog,
        multiplier=mult,
        auto_reduce=auto_red,
        use_ask_only=ask_only,
    )
