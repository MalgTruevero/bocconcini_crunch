import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import os
import time
import tempfile
from pathlib import Path

import bocconcini as b
from bocconcini.memory import DocTree, prepara_albero_ricco, naviga, ask_stepwise

NEEDLES = [
    {
        "id": "AGO-1",
        "topic": "GIL e thread CPU-bound in CPython",
        "code": "PY-GIL-4819",
        "fact": "Nei sistemi operativi Linux recenti, il meccanismo di rilascio del GIL in CPython usa un intervallo predefinito di 5 millisecondi (5000 microsecondi) prima di tentare la preemption tra thread attivi.",
    },
    {
        "id": "AGO-2",
        "topic": "MRO e algoritmo C3 linearization",
        "code": "PY-MRO-7302",
        "fact": "Quando una classe eredita da piu' mixin, l'algoritmo C3 linearization calcola l'ordine di ricerca degli attributi partendo dalla classe stessa e preservando l'ordine locale delle basi.",
    },
    {
        "id": "AGO-3",
        "topic": "Descriptori e protocollo __get__ / __set__",
        "code": "PY-DSC-1954",
        "fact": "Un data descriptor definisce sia __get__ sia __set__ (o __delete__) e ha priorita' sul dizionario __dict__ dell'istanza durante la risoluzione dell'attributo.",
    },
    {
        "id": "AGO-4",
        "topic": "Generatori, yield from e chiusura con close()",
        "code": "PY-GEN-8621",
        "fact": "Chiamando il metodo close() su un generatore attivo viene iniettata un'eccezione GeneratorExit nel punto in cui l'esecuzione si era sospesa.",
    },
    {
        "id": "AGO-5",
        "topic": "Context manager e soppressione eccezioni in __exit__",
        "code": "PY-CTX-3478",
        "fact": "All'interno del blocco with, se il metodo __exit__ restituisce un valore vero (truthy), l'eccezione sollevata nel corpo viene soppressa e non si propaga oltre il blocco.",
    },
    {
        "id": "AGO-6",
        "topic": "Asyncio e TaskGroup per coroutines concorrenti",
        "code": "PY-ASY-6193",
        "fact": "Con asyncio.TaskGroup, se una delle sotto-attivita' fallisce con un'eccezione non gestita, il gruppo annulla le altre task attive e raccoglie gli errori in un ExceptionGroup.",
    },
]

CHAPTERS = [
    (
        "Tipi di dati, mutabilita' e riferimenti in memoria",
        "In Python ogni valore e' un oggetto con un'identita', un tipo e un contenuto. Quando assegni una variabile, "
        "non stai copiando una scatola di valori dentro un registro rigido, ma stai legando un nome a un riferimento "
        "in memoria. Questo spiega perche' modificare una lista condivisa da due nomi e' visibile da entrambi, mentre "
        "riassegni una stringa o un intero crea un nuovo oggetto senza alterare gli altri riferimenti esistenti. "
        "Le liste e i dizionari sono mutabili: puoi aggiungere, rimuovere o sostituire elementi sul posto senza cambiare "
        "l'identita' dell'oggetto. Al contrario, tuple, stringhe e numeri interi o in virgola mobile sono immutabili.",
        "def normalizza_tag(tag_list):\n    puliti = []\n    for t in tag_list:\n        nome = t.strip().lower()\n        if nome and nome not in puliti:\n            puliti.append(nome)\n    return puliti",
    ),
    (
        "Funzioni, argomenti posizionali, keyword e closure",
        "Le funzioni in Python sono oggetti di prima classe: puoi assegnarle a variabili, passarle come argomenti "
        "ad altre funzioni, inserirle in strutture dati e restituirle come risultato. Quando scrivi una firma, puoi "
        "distinguere parametri posizionali, parametri con valore predefinito e parametri keyword-only dopo un asterisco. "
        "Una regola classica da ricordare e' di non usare mai un oggetto mutabile come valore predefinito nei parametri "
        "di una funzione, perche' l'espressione di default viene valutata una sola volta al momento della definizione.",
        "def crea_moltiplicatore(fattore):\n    def applica(valore):\n        return valore * fattore\n    return applica",
    ),
    (
        "Comprehension, iteratori e lazy evaluation",
        "Le list comprehension, le dict comprehension e i set comprehension offrono un modo compatto e leggibile "
        "per trasformare e filtrare sequenze. Dietro le quinte, i cicli for in Python si appoggiano al protocollo "
        "degli iteratori, basato sui metodi __iter__ e __next__. Un iterabile sa restituire un iteratore, mentre "
        "un iteratore produce il valore successivo su richiesta e solleva StopIteration quando la sequenza e' esaurita.",
        "def filtra_pari_quadrati(numeri):\n    return (n * n for n in numeri if n % 2 == 0)",
    ),
    (
        "Classi, incapsulamento, __slots__ e metodi speciali",
        "La programmazione orientata agli oggetti in Python e' flessibile. Una classe raggruppa dati e comportamenti, "
        "mentre i dunder method come __init__, __repr__ o __len__ permettono ai tuoi oggetti di integrarsi con la "
        "sintassi del linguaggio. Dichiarando __slots__ su una classe si riduce l'overhead di memoria del __dict__ "
        "di istanza quando si creano molti oggetti.",
        "class Punto2D:\n    __slots__ = ('x', 'y')\n    def __init__(self, x, y):\n        self.x = x\n        self.y = y",
    ),
    (
        "Moduli, package, import e organizzazione del codice",
        "Dividere il codice in moduli e package rende piu' semplice testare, riutilizzare e mantenere le varie parti. "
        "Il file __init__.py controlla cosa esporre da un package, mentre il blocco if __name__ == '__main__': "
        "impedisce che il codice di test parta durante l'importazione.",
        "def somma_sicura(a, b):\n    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):\n        raise TypeError('attesi valori numerici')\n    return a + b",
    ),
    (
        "Gestione delle eccezioni, errori chiari e risorse",
        "In Python le eccezioni segnalano condizioni anomale a runtime. E' buona pratica catturare le eccezioni "
        "piu' specifiche possibili e concatenare la causa con raise ... from exc. Il blocco finally viene eseguito "
        "sempre per le operazioni di pulizia quando non e' gia' disponibile un context manager.",
        "def leggi_intero(valore):\n    try:\n        return int(valore)\n    except (ValueError, TypeError) as exc:\n        raise ValueError(f'impossibile convertire {valore!r}') from exc",
    ),
    (
        "Iterazione avanzata, itertools e gestione dei file",
        "La libreria standard include moduli maturi senza dipendenze esterne. itertools offre combinatori pigri "
        "come islice, chain e batched. Con i file di testo, usare with open(..., encoding='utf-8') garantisce "
        "chiusura deterministica e codifica esplicita.",
        "from itertools import islice\n\ndef primi_n(iterable, n):\n    return list(islice(iterable, max(0, n)))",
    ),
    (
        "Decoratori, metadata e osservabilita' del codice",
        "Un decoratore avvolge una funzione o classe per aggiungere logging, tempi, validazione o caching. "
        "Applicare @functools.wraps(func) preserva nome, docstring e attributi della funzione originale.",
        "import functools\n\ndef log_chiamata(fn):\n    @functools.wraps(fn)\n    def wrapper(*args, **kwargs):\n        return fn(*args, **kwargs)\n    return wrapper",
    ),
]


def build_python_book(target_tokens: int = 20400) -> str:
    sections = []
    needle_slots = {2: 0, 7: 1, 13: 2, 19: 3, 25: 4, 30: 5}
    for idx in range(34):
        title, prose, code = CHAPTERS[idx % len(CHAPTERS)]
        parts = [
            f"Capitolo {idx + 1} - {title}",
            prose,
            f"Nota del capitolo {idx + 1}: verifica sempre leggibilita', casi limite e impatto in memoria.",
            "Esempio:\n" + code,
        ]
        if idx in needle_slots:
            n = NEEDLES[needle_slots[idx]]
            parts.append(
                f"Approfondimento tecnico ({n['topic']}): {n['fact']} "
                f"Codice di riferimento della scheda: {n['code']}."
            )
        sections.append("\n\n".join(parts))

    doc = "\n\n---\n\n".join(sections)
    extra_topics = [
        ("Type hint e annotazioni statiche",
         "Le annotazioni di tipo documentano le aspettative sulle funzioni e sulle strutture dati senza rallentare "
         "l'esecuzione a runtime e aiutano editor e type checker a scovare incongruenze presto."),
        ("Pathlib e manipolazione dei percorsi",
         "Il modulo pathlib offre un'interfaccia orientata agli oggetti per percorsi di file e directory, "
         "evitando concatenazioni manuali di stringhe con separatori diversi."),
        ("Serializzazione JSON e formati strutturati",
         "Il modulo json converte strutture dati Python in testo JSON e viceversa. Ricordarsi ensure_ascii=False "
         "per i caratteri accentati e gestire ValueError su dati non attendibili."),
        ("Test unitari e isolamento delle dipendenze",
         "Scrivere test piccoli e deterministici per le funzioni chiave permette di modificare il codice con "
         "maggiore sicurezza e facilita le verifiche anche su dispositivi vincolati."),
        ("Profilazione e ottimizzazione mirata",
         "Prima si misura dove va il tempo o la memoria, poi si interviene sull'algoritmo o sulla struttura dati "
         "piu' pesante senza sacrificare la leggibilita' del codice."),
    ]
    extra_idx = 0
    while b.estimate_tokens(doc) < target_tokens:
        t_title, t_body = extra_topics[extra_idx % len(extra_topics)]
        extra_idx += 1
        sections.append(f"Appendice {extra_idx} - {t_title}\n\n{t_body}")
        doc = "\n\n---\n\n".join(sections)
    return doc


def check_found(text: str) -> list:
    low = (text or "").lower()
    return [n["code"] for n in NEEDLES if n["code"].lower() in low]


def main() -> None:
    base_url = os.environ.get("BOCCONCINI_BASE_URL", "http://127.0.0.1:8082")
    client = b.LlamaCppClient(base_url=base_url)

    cog = int(os.environ.get("COG_LIMIT", "2040"))
    target_tok = cog * 10
    doc = build_python_book(target_tokens=target_tok)
    est_tok = b.estimate_tokens(doc)

    print(f"MODEL: {client.stats()} | COG_BASE={cog} | DOC_CHARS={len(doc)} | EST_TOK~{est_tok}")
    print("AGHI ATTESI:", [n["code"] for n in NEEDLES])

    question = (
        "Nel manuale su Python qui sotto sono nascosti 6 codici di riferimento (uno per ciascun argomento: "
        "GIL/5ms, MRO/C3, data descriptor/__get__-__set__, generatore/close(), __exit__ truthy, "
        "asyncio.TaskGroup/ExceptionGroup). Trovali tutti e sei e elencali con il relativo argomento."
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        t0 = time.monotonic()
        tree, session = prepara_albero_ricco(
            doc, "libro_python_6_aghi", tree=DocTree(Path(tmpdir)), max_chars=1800, tetto_fatti=240
        )
        print(f"[TREE] {time.monotonic() - t0:.2f}s | nodi={len(tree.keys(session))}")

        t1 = time.monotonic()
        nav_budget = min(cog, 1600)
        res_nav = naviga(
            client, tree, session, question,
            budget_tokens=nav_budget, max_hops=8, max_tokens=500, temperature=0.1
        )
        found_nav = check_found(res_nav.get("text", ""))
        print(f"[NAVIGA] {time.monotonic() - t1:.1f}s | trovati={len(found_nav)}/6 {found_nav} | stop={res_nav['meta'].get('stopped')}")
        print("--- RISPOSTA NAVIGA ---")
        print(res_nav.get("text", "").strip())
        print("-----------------------")

        t2 = time.monotonic()
        targets = [n["code"] for n in NEEDLES]
        res_step = ask_stepwise(client, doc, question, targets=targets, max_tokens=400, temperature=0.0)
        step_text = res_step.get("text", "")
        findings_dict = {k: v for _lab, k, v in res_step.get("meta", {}).get("findings", [])}  # terne (label, chiave, valore)
        found_step = [c for c in targets if findings_dict.get(c) and findings_dict[c] != "NOT FOUND"]
        print(f"[STEPWISE] {time.monotonic() - t2:.1f}s | trovati_sub={len(found_step)}/6 {found_step}")
        print("--- RISPOSTA STEPWISE ---")
        print(step_text.strip())
        print("-------------------------")


if __name__ == "__main__":
    main()
