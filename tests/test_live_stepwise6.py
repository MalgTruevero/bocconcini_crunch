#!/usr/bin/env python3
"""Live SOLO ask_stepwise (niente naviga) sui 6 aghi di test_6_aghi_python.py.
Verifica dal vivo i fix B1/B2/A: valori condizionati con separatori diversi,
finestre tardive, sintesi con dati parziali. Timeout esterno 900s.
"""
import sys, pathlib, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bocconcini as b
from test_6_aghi_python import build_python_book, NEEDLES, check_found

doc = build_python_book(target_tokens=20400)
print(f"DOC_CHARS={len(doc)} EST_TOK~{b.estimate_tokens(doc)}", flush=True)
targets = [n["code"] for n in NEEDLES]
question = "Trova i 6 codici di riferimento nascosti nel manuale Python."
t0 = time.time()
res = b.ask_stepwise(b.LlamaCppClient(), doc, question,
                     targets=targets, max_tokens=400, temperature=0.0)
print(f"TEMPO: {time.time()-t0:.1f}s | sub_calls={res['meta'].get('sub_calls')} "
      f"| found={res['meta'].get('found_count')}/6 | not_found={res['meta'].get('not_found_count')} "
      f"| ungrounded={res['meta'].get('ungrounded_count')} | synth_valid={res['meta'].get('synth_valid')} "
      f"| repair={res['meta'].get('repair_calls')}", flush=True)
print("RISPOSTA:", repr(res["text"]), flush=True)
print("TROVATI NEL TESTO:", check_found(res["text"]), flush=True)
print("FINDINGS:", res["meta"].get("findings"), flush=True)
