import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import bocconcini
from test_11x_aghi_diagnostico import build_hard_corpus, build_prompt, NEEDLES, diagnose_answer, make_client

corpus = build_hard_corpus(2040, 11.0)
prompt = build_prompt()
client = make_client(bocconcini)
if hasattr(client, "calibra"):
    try:
        client.calibra()
    except Exception:
        pass

paired_targets = [
    (n.anchor_phrase, f"{n.topic_hint} ({n.condition_note}): codice e valore")
    for n in NEEDLES
]

res = bocconcini.ask_stepwise(
    client,
    corpus,
    prompt,
    targets=paired_targets,
    temperature=0.0,
)
answer = res.get("text", "")
meta = res.get("meta", {})
print("FOUND:", meta.get("found_count"), "| UNGROUNDED:", meta.get("ungrounded_count"), "| SUB_CALLS:", meta.get("sub_calls"))
print("FINDINGS:", meta.get("findings"))
print("ANSWER:\n", answer)
for d in diagnose_answer(answer):
    print("[" + str(d["id"]) + "] " + str(d["status"]) + " -> " + str(d["expected"]) + " | " + str(d["reason"]))
