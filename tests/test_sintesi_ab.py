#!/usr/bin/env python3
"""Test PROBLEMA A + B con client FINTI (nessun server, nessun modello vero).
Verifica: B1 separatori, B2 finestre tardive non perse, A sintesi che non deraglia.
"""
import sys, pathlib, re
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bocconcini as b
from bocconcini.memory import _grounded_value, _norm_sep, ask_stepwise

n = fail = 0
def ok(name, cond, extra=""):
    global n, fail
    n += 1
    print("OK  " if cond else "FAIL", name, extra)
    if not cond:
        fail += 1

# ---------------- B1: separatori ----------------
wins = ["Il valore e' A, B. Il codice x: 5. La somma a+b fa 10."]

ok("B1 slash senza spazi", _grounded_value("A/B", wins) == "A/B",
   repr(_grounded_value("A/B", wins)))
ok("B1 uguale", _grounded_value("x=5", wins) == "x=5",
   repr(_grounded_value("x=5", wins)))
ok("B1 piu' con spazi", _grounded_value("a + b", wins) == "a + b",
   repr(_grounded_value("a + b", wins)))
ok("B1 'e' come separatore", _grounded_value("A e B", wins) in ("A e B", "A\nB"),
   repr(_grounded_value("A e B", wins)))
ok("B1 codice intatto", _grounded_value("PY-GIL-4819", ["codice PY-GIL-4819 qui"]) == "PY-GIL-4819")
ok("B1 parafrasi rifiutata", _grounded_value("il codice segreto", wins) == "",
   repr(_grounded_value("il codice segreto", wins)))
ok("B1 valore non presente rifiutato", _grounded_value("ZETA-9", wins) == "")

# ---------------- B2: finestra tardiva non persa ----------------

class ProfiloFinto:
    """Profilo dichiarato del fake: 5.0.5 non inventa budget senza misura."""
    def _info(self): return {"n_ctx": 4096}
    def _hw(self): return {"msg_overhead": 8.0, "cpt": 3.2}
    def _cog_stored(self): return 2048
    def working_budget(self, reserve=0): return 2048 - reserve

class FintoEstrai(ProfiloFinto):
    """Restituisce la prima riga con un codice XXX-NNNN che trova negli excerpt."""
    def __init__(self):
        self.calls = 0
        self.prompts = []
    def chat_full(self, prompt="", **kw):
        self.calls += 1
        self.prompts.append(prompt)
        m = re.search(r"\b[A-Z]{2,}-[A-Z0-9]{4}\b", prompt)
        # NB: prompt contiene anche le istruzioni; cerca il codice negli excerpt:
        # gli excerpt sono dopo "VERBATIM EXCERPTS"
        ex = prompt.split("VERBATIM EXCERPTS", 1)[-1]
        m2 = re.search(r"\b[A-Z]{2,}-[A-Z0-9]{4}\b", ex)
        class R:
            text = m2.group(0) if m2 else "NOT FOUND"
            tool_calls = []
        return R()

# Documento: la parola "chiave" appare 8 volte, il valore sta SOLO nell'ultima occorrenza.
doc = ""
for i in range(7):
    doc += f"Paragrafo {i}: la chiave riguarda un argomento generico senza codici. " * 3 + "\n\n"
doc += "Paragrafo finale: la chiave apre la cassaforte e il codice e' TARD-1234. Fine.\n"
f = FintoEstrai()
res = ask_stepwise(f, doc, "Qual e' il codice della chiave?",
                   targets=["TARD-1234"], max_tokens=200, temperature=0.0)
ok("B2 valore tardivo trovato", "TARD-1234" in res["text"], res["text"][:200])
ok("B2 finestre in piu' batch se serve", f.calls >= 1, f"calls={f.calls}")

# ---------------- A: sintesi che deraglia ----------------
class FintoDeraglia(ProfiloFinto):
    """Estrazione ok, ma la sintesi (ultima chiamata) deraglia in inglese generico."""
    def __init__(self, mode):
        self.mode = mode
        self.calls = 0
    def chat_full(self, prompt="", **kw):
        self.calls += 1
        class R:
            tool_calls = []
        r = R()
        if "VERBATIM EXCERPTS" in prompt:
            # estrazione: copia il codice dall'excerpt
            m = re.search(r"\b[A-Z]{2,}-[A-Z0-9]{4}\b", prompt.split("VERBATIM EXCERPTS", 1)[-1])
            r.text = m.group(0) if m else "NOT FOUND"
            return r
        # sintesi / riparazione
        if self.mode == "deraglia_sempre":
            r.text = ("Sure! Here is how to extract values from a document. "
                      "First, read the text carefully and follow the instructions step by step.")
            return r
        if self.mode == "deraglia_poi_copia":
            if self.calls <= 2:  # prima sintesi deraglia
                r.text = "Of course! Let me explain the process in detail for you."
                return r
            r.text = "N1: TARD-1234\nN2: MISSING"
            return r
        if self.mode == "preambolo":
            r.text = "Here are the results you asked for:\nN1: TARD-1234\nN2: MISSING\nHope this helps!"
            return r
        if self.mode == "valori_nudi":
            # valori giusti ma senza etichette: il modello ha "semplificato"
            r.text = "TARD-1234\nMISSING"
            return r
        r.text = "N1: TARD-1234\nN2: MISSING"
        return r

doc2 = "Il codice della chiave e' TARD-1234. Il secondo codice non c'e'.\n"
for mode, atteso in [("deraglia_sempre", "N1: TARD-1234"),
                     ("deraglia_poi_copia", "N1: TARD-1234"),
                     ("preambolo", "N1: TARD-1234"),
                     ("valori_nudi", "N1: TARD-1234")]:
    fd = FintoDeraglia(mode)
    res = ask_stepwise(fd, doc2, "Quali sono i due codici?",
                       targets=["TARD-1234", "SECONDO-0000"], max_tokens=200, temperature=0.0)
    ok(f"A sintesi {mode}: N1 presente", "TARD-1234" in res["text"], repr(res["text"]))
    ok(f"A sintesi {mode}: N2 MISSING", "N2: MISSING" in res["text"], repr(res["text"]))
    ok(f"A sintesi {mode}: niente meta-testo inglese",
       "Sure!" not in res["text"] and "Here is how" not in res["text"]
       and "Of course" not in res["text"] and "Hope this helps" not in res["text"],
       repr(res["text"]))
    ok(f"A sintesi {mode}: solo righe Nn:",
       all(re.match(r"^N\d+:", ln) for ln in res["text"].splitlines() if ln.strip()),
       repr(res["text"]))

print(f"\n{n} verifiche, {fail} fallite")
sys.exit(1 if fail else 0)
