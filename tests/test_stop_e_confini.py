import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bocconcini.memory as m

n = fail = 0
def ok(name, cond):
    global n, fail
    n += 1
    print("OK  " if cond else "FAIL", name)
    if not cond:
        fail += 1

# --- Bug 1: tre insiemi con nomi distinti, nessuna sovrascrittura a runtime ---
ok("stop: nomi distinti per scopo",
   isinstance(m._STOP_ETICHETTA, frozenset) and isinstance(m._STOP_QUERY, set)
   and m._STOP_ETICHETTA != m._STOP_QUERY)
ok("stop: vecchio _STOP di modulo rimosso", not hasattr(m, "_STOP"))

# "quando" e' nella lista di etichetta ma NON in quella query: prima del fix
# la ridefinizione a fine modulo la faceva passare come termine frequente.
et = m.etichetta("Quando quando quando quando quando. Il motore elettrico gira veloce.")
ok("etichetta: filtra con la SUA lista", "quando" not in et["summary"] and "motore" in et["summary"])
# "valore" e' stop solo per le query: etichetta deve poterlo mostrare.
ok("etichetta: non usa la lista query", "valore" in m.etichetta("valore valore valore valore")["summary"])

doc = "Il manutentore e' Aldo Bini."
ok("query: lista stop invariata", m._partial_windows(doc, doc.lower(), "il valore esatto", 2000, 3) == [])
ok("query: finestra ancora trovata", len(m._partial_windows(doc, doc.lower(), "manutentore", 2000, 3)) > 0)

# Lo stub di _evict deve filtrare le stopword della domanda come prima.
old = "Il garante e' Aldo Bini.\nNel con sono qui che per non una uno.\n"
msgs = [{"role": "user", "content": "q"},
        {"role": "tool", "content": old * 30, "_node": "r1"},
        {"role": "assistant", "content": "fine"}]
m._evict(msgs, 10, 3.2, question="Chi e' il garante nel testo?")
stub = msgs[1]["content"]
ok("evict: relevant conservato", msgs[1].get("_stub") is True and "RELEVANT" in stub and "Aldo Bini" in stub)
ok("evict: stopword filtrate nello stub", "OTHER: 30" in stub and "Nel con sono" not in stub)

# --- Bug 2: frequenza a confini di token, non sottostringhe ---
def cnt(doc, val):
    return next(f["count"] for f in m.trova_fatti(doc) if f["valore"] == val)

ok("freq: trattino e' confine", cnt("Il codice BETA-7 e il codice BETA-70.", "BETA-7") == 1)
ok("freq: sigla non conta dentro cifre", cnt("sigla ABC1 e sigla ABC12.", "ABC1") == 1)
ok("freq: numero non conta dentro cifre", cnt("PIN 1234 e matricola 123456.", "1234") == 1)
ok("freq: nome non conta sottostringhe", cnt("Aldo Bini firma. Aldo Binini arriva.", "Aldo Bini") == 1)
ok("freq: underscore e' confine", cnt("password = api_key e my_api_key altrove.", "api_key") == 1)
ok("freq: punto di fine frase conta", cnt("Il codice di sblocco e' ALFA-1.", "ALFA-1") == 1)
ok("freq: punto interno al token non conta", cnt('versione "5.0.3" e build "5.0.31".', "5.0.3") == 1)

print("\n%d verifiche, %d fallite" % (n, fail))
sys.exit(1 if fail else 0)
