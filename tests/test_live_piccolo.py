#!/usr/bin/env python3
"""Test live BREVE su Termux: ask_stepwise con documento minuscolo, 2 target,
uno trovato (N1) e uno mancante (N2) — lo scenario esatto del PROBLEMA A.
Niente test lunghi: una sola chiamata ask_stepwise, timeout esterno 150s.
"""
import sys, pathlib, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bocconcini as b

doc = "Il codice della chiave e' TARD-1234. Il secondo codice non compare in questo testo.\n"
t0 = time.time()
res = b.ask_stepwise(b.LlamaCppClient(), doc, "Quali sono i due codici?",
                     targets=["TARD-1234", "SECONDO-0000"], max_tokens=200, temperature=0.0)
print("LIVE ask_stepwise:", repr(res["text"]))
print("tempo: %.1fs | sub_calls: %s | found: %s | not_found: %s | synth_valid: %s | repair: %s | ungrounded: %s" % (
    time.time() - t0, res["meta"].get("sub_calls"), res["meta"].get("found_count"),
    res["meta"].get("not_found_count"), res["meta"].get("synth_valid"),
    res["meta"].get("repair_calls"), res["meta"].get("ungrounded_count")))
print("findings:", res["meta"].get("findings"))
