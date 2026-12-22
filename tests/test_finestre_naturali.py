"""Test mirato: domande naturali devono trovare finestre candidate.
Riproduce il fallimento Test3/Cattivo4 senza modello: _find_windows con
target in linguaggio naturale su documento vero e casi sintetici.
PASS se ogni query restituisce almeno una finestra contenente il valore."""
import os
import sys

sys.path.insert(0, os.getcwd())
from bocconcini import __version__
from bocconcini.memory import _find_windows

WINDOW, RC, PER_TARGET = 2000, 6000, 12


def windows(doc, q):
    return _find_windows(doc, doc.lower(), q, WINDOW, 256, RC, PER_TARGET,
                         "\n\n" if "\n\n" in doc else "\n")


results = []


def check(name, doc, q, expected):
    wins = windows(doc, q)
    ok = bool(wins) and any(expected in w for w in wins)
    results.append(ok)
    print(("PASS" if ok else "FAIL"), name, "| finestre:", len(wins),
          "| atteso nelle finestre:", expected)


parts = []
for path in ("bocconcini/client.py", "bocconcini/memory.py", "bocconcini/rami.py"):
    with open(path) as f:
        parts.append("# FILE: %s\n%s" % (path, f.read()))
doc = "\n\n".join(parts)

check("versione naturale", doc, "versione della libreria", __version__)
check("porta naturale", doc, "porta di default del server locale", "8082")
check("costante naturale", doc, "valore di DEFAULT_MAX_TOTAL_TOKENS", "32768")
wins = windows(doc, "indirizzo email del manutentore")
import re as _re
ok_email = not any(_re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", w) for w in wins)
results.append(ok_email)
print(("PASS" if ok_email else "FAIL"), "email assente resta assente | finestre:", len(wins))

synth = ("riempitivo ordinario senza codici\n" * 2000
         + "Tabella assegnazioni: il caso manutenzione straordinaria usa la chiave KX-4417.\n"
         + "riempitivo ordinario senza codici\n" * 2000
         + "Registro chiavi: KX-4417 corrisponde al codice intervento INT-9021 budget=1750 euro.\n"
         + "Candidati nodo primario: ALFA-1 escluso, GAMMA-3 non escluso e idoneo, DELTA-4 escluso.\n"
         + "Conferma: nodo primario scelto GAMMA-3 codice nodo ND-3308.\n"
         + "def saluto_a():\n    return 'ciao-mondo-111'\n\n"
         + "def saluto_speciale():\n    return 'ciao-mondo-777-esatto'\n")
check("riferimento incrociato", synth,
      "caso manutenzione straordinaria chiave KX-4417 codice intervento e budget", "INT-9021")
check("negazione", synth, "nodo primario non escluso e idoneo nome e codice nodo", "ND-3308")
check("funzione esatta", synth, "funzione saluto_speciale stringa esatta restituita",
      "ciao-mondo-777-esatto")

ok = sum(results)
print("\nRISULTATO MIRATO FINESTRE: %d/%d" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
