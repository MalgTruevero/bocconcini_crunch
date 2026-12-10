import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import json
import os
import re
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple


@dataclass
class NeedleSpec:
    needle_id: str
    difficulty_level: int
    needle_kind: str
    topic_hint: str
    condition_note: str
    expected_code: str
    expected_value: str
    decoy_code: str
    decoy_value: str
    anchor_phrase: str
    conceptual_markers: List[str] = field(default_factory=list)
    rationale: str = ""


NEEDLES: List[NeedleSpec] = [
    NeedleSpec(
        needle_id="N1",
        difficulty_level=1,
        needle_kind="letterale_condizionato",
        topic_hint="finestra_riconnessione",
        condition_note="Solo quando la rete mobile scende sotto 2 tacche in roaming satellitare",
        expected_code="RC-101-SAT",
        expected_value="14 secondi",
        decoy_code="RC-101-STD",
        decoy_value="3 secondi",
        anchor_phrase="PROTOCOLLO_SATELLITE_LENTO",
        rationale="Livello 1: estrazione diretta di un valore condizionato ben distinto dal profilo ordinario.",
    ),
    NeedleSpec(
        needle_id="N2",
        difficulty_level=2,
        needle_kind="distrattore_simmetrico",
        topic_hint="politica_compattazione",
        condition_note="Solo quando il giornale locale supera 180 MB e la batteria e' alimentata da rete esterna",
        expected_code="CP-204-AC",
        expected_value="LZ4-STREAM",
        decoy_code="CP-204-BAT",
        decoy_value="ZSTD-LIGHT",
        anchor_phrase="COMPATTAZIONE_SU_CORRENTE",
        rationale="Livello 2: distrattore molto vicino come struttura e contesto, ma legato a batteria vs alimentazione esterna.",
    ),
    NeedleSpec(
        needle_id="N3",
        difficulty_level=3,
        needle_kind="doppia_soglia_numerica",
        topic_hint="limite_concorrenza_worker",
        condition_note="Solo quando i job in coda sono almeno 64 e la latenza media supera 900 ms",
        expected_code="WC-312-HI",
        expected_value="2 worker",
        decoy_code="WC-312-LO",
        decoy_value="8 worker",
        anchor_phrase="CONTENIMENTO_LATENZA_CODA",
        rationale="Livello 3: richiede di verificare due condizioni numeriche congiunte ed evitare di alzare il parallelismo sotto carico.",
    ),
    NeedleSpec(
        needle_id="N4",
        difficulty_level=4,
        needle_kind="eccezione_e_negazione",
        topic_hint="strategia_ritentativi",
        condition_note="Solo per errori 503 su nodi periferici quando NON e' in corso una migrazione schema",
        expected_code="RT-419-EDGE",
        expected_value="backoff 12s max 2",
        decoy_code="RT-419-MIG",
        decoy_value="backoff 1s max 10",
        anchor_phrase="RITENTATIVI_SENZA_MIGRAZIONE",
        rationale="Livello 4: clausola negativa ('NON e' in corso una migrazione schema') che ribalta la strategia aggressiva.",
    ),
    NeedleSpec(
        needle_id="N5",
        difficulty_level=5,
        needle_kind="sintesi_multifattore",
        topic_hint="priorita_sospensione_moduli",
        condition_note="Solo quando la temperatura del SoC supera 46 gradi e lo schermo e' spento da oltre 5 minuti",
        expected_code="SM-508-THERM",
        expected_value="indicizzazione_e_cache_calda",
        decoy_code="SM-508-IDLE",
        decoy_value="solo_telemetria_background",
        anchor_phrase="SOSPENSIONE_TERMICA_SCHERMO_SPENTO",
        rationale="Livello 5: richiede di combinare stato termico e stato schermo per estrarre l'insieme esatto di moduli sospesi.",
    ),
    NeedleSpec(
        needle_id="N6",
        difficulty_level=6,
        needle_kind="ago_concettuale",
        topic_hint="compromesso_affidabilita_vs_latenza",
        condition_note="Quando il sistema opera in modalita degradata prolungata e la coerenza immediata sacrificherebbe la reattivita' locale",
        expected_code="CONCETTO-DEGRADO-REATTIVO",
        expected_value="preferire lettura locale aggiornata a breve e scrittura differita sicura",
        decoy_code="CONCETTO-BLOCCO-RIGIDO",
        decoy_value="bloccare le operazioni finche' tutti i replica ack non sono allineati",
        anchor_phrase="PRINCIPIO_CONTINUITA_DEGRADATA",
        conceptual_markers=["differit", "lettura locale", "reattiv", "coerenza", "degradat"],
        rationale="Livello 6 (concettuale): non si basa su un codice rigido presente come etichetta, ma sulla comprensione della filosofia discorsiva del testo.",
    ),
]


def estimate_tokens(text: str) -> int:
    return max(1, int(len(text) / 3.5))


def build_narrative_manual_intro() -> str:
    return (
        "# MANUALE DI CONDOTTA OPERATIVA - ARCHITETTURA RESILIENTE SU NODI VINCOLATI\n\n"
        "Questo documento raccoglie le linee guida operative per sistemi distribuiti e client locali che operano "
        "in ambienti soggetti a vincoli reali: oscillazioni di rete, surriscaldamento, memoria limitata, "
        "contesa sulle risorse e transizioni di stato non lineari. A differenza di una semplice tabella di "
        "costanti, molte regole qui descritte nascono dall'osservazione pratica sul campo: un parametro che in "
        "condizioni ordinarie appare efficiente o intuitivo puo' diventare controproducente quando intervengono "
        "fattori ambientali o vincoli di stato simultanei.\n\n"
        "Nel leggere le sezioni seguenti e' essenziale distinguere tra il comportamento predefinito, pensato per "
        "la normalita' operativa, e la regola vincolante legata a condizioni specifiche. Quando un requisito "
        "richiede un valore o una linea d'azione per una determinata situazione, occorre rispettare fedelmente "
        "la condizione indicata senza sostituirla con il profilo generico o con il caso opposto."
    )


def build_decoy_and_rule_sections() -> List[str]:
    sections: List[str] = []
    for n in NEEDLES:
        if n.needle_id == "N6":
            sec = (
                f"## Sezione {n.difficulty_level} - {n.topic_hint.replace('_', ' ').title()} (Profilo Rigido vs Principio Operativo)\n"
                f"Marcatore di riferimento: {n.anchor_phrase}\n"
                f"In molte architetture tradizionali si tende a imporre una coerenza sincrona stretta anche quando "
                f"il collegamento e' instabile o il nodo e' sotto pressione: in tale impostazione rigida "
                f"({n.decoy_code}), il sistema adotta la linea di {n.decoy_value}, accettando attese elevate o "
                f"stalli pur di non mostrare dati non ancora confermati da tutti i nodi.\n\n"
                f"Tuttavia, nell'approccio descritto per questo sistema, quando ricorre la situazione in cui "
                f"{n.condition_note.lower()}, insistere su attese sincrone bloccanti degrada l'esperienza d'uso "
                f"e accumula arretrati pericolosi. Il principio corretto in questo caso consiste nel "
                f"{n.expected_value}, mantenendo il nodo reattivo e registrando in modo tracciabile gli "
                f"aggiornamenti da riallineare al ripristino delle condizioni normali (codice logico di riferimento: "
                f"{n.expected_code})."
            )
        else:
            sec = (
                f"## Sezione {n.difficulty_level} - {n.topic_hint.replace('_', ' ').title()}\n"
                f"Marcatore tecnico: {n.anchor_phrase}\n"
                f"Nella pratica quotidiana, quando non si verificano le circostanze particolari del caso vincolato, "
                f"il sistema applica il profilo ordinario ({n.decoy_code}) con valore '{n.decoy_value}'. Questo "
                f"comportamento di base serve a mantenere alta la reattivita' o a limitare il consumo di risorse "
                f"nelle situazioni comuni, ma non deve essere usato quando scatta la condizione specifica.\n\n"
                f"Condizione vincolante: {n.condition_note}. In presenza di tale condizione, la specifica "
                f"ufficiale prevalente impone codice={n.expected_code} e valore='{n.expected_value}'. "
                f"Prima di selezionare un valore, occorre sempre verificare che la condizione sia effettivamente "
                f"soddisfatta e non confondere il caso ordinario con il caso vincolato."
            )
        sections.append(sec)
    return sections


def build_discoursive_case_studies() -> List[str]:
    cases: List[str] = [
        "## Approfondimento Discorsivo A - Come Leggere le Condizioni Composte\n"
        "Quando una regola specifica prevede piu' elementi collegati, come una soglia numerica e uno stato "
        "del dispositivo o della rete, non basta che uno solo dei due fattori sia presente. Un nodo puo' avere "
        "una coda apparentemente lunga per un breve picco momentaneo senza che la latenza media sia degradata, "
        "oppure puo' trovarsi su alimentazione esterna mentre il giornale di sistema e' ancora piccolo. "
        "Le regole condizionate servono proprio a evitare interventi prematuri o troppo invasivi quando il "
        "quadro complessivo non lo giustifica.",

        "## Approfondimento Discorsivo B - Perche' i Distrattori Sembrano Plausibili\n"
        "I profili alternativi presenti nel manuale non sono errori casuali: rappresentano scelte progettuali "
        "sensate in altri contesti. Ad esempio, aumentare il numero di worker puo' sembrare la risposta naturale "
        "a una coda che cresce, ma se la latenza media e' gia' alta e le risorse sono contese, aggiungere "
        "concorrenza puo' peggiorare la contesa anziche' ridurla. Allo stesso modo, ritentare subito e "
        "ripetutamente ha senso su errori transitori leggeri, ma non quando vigono regole specifiche o "
        "eccezioni esplicite come l'assenza di migrazioni in corso.",

        "## Approfondimento Discorsivo C - Continuità Operativa e Lettura Concettuale\n"
        "Nei sistemi reali non tutto e' riducibile a un singolo numero isolato: a volte il punto centrale e' "
        "il modo in cui il sistema bilancia continuita' del servizio, sicurezza dei dati e tolleranza ai guasti. "
        "Quando un nodo attraversa una fase degradata prolungata, bloccare tutto in attesa di una conferma "
        "globale puo' rendere il sistema inutilizzabile proprio nel momento in cui serve maggiore resilienza. "
        "Cogliere questo equilibrio concettuale — proteggere la reattivita' locale e differire in modo sicuro "
        "cio' che puo' essere riallineato — e' cio' che distingue una lettura superficiale da una comprensione "
        "completa del manuale.",
    ]
    return cases


def build_corpus(cog_tokens: int = 2040, multiplier: float = 11.0) -> str:
    target_tokens = int(cog_tokens * multiplier)
    intro = build_narrative_manual_intro()
    core_sections = build_decoy_and_rule_sections()
    case_studies = build_discoursive_case_studies()

    paragraphs: List[str] = [intro]
    for idx, sec in enumerate(core_sections):
        paragraphs.append(sec)
        if idx < len(case_studies):
            paragraphs.append(case_studies[idx])

    filler_templates = [
        (
            "Nota di campo #{k}: durante le sessioni di osservazione su dispositivi mobili e nodi edge, "
            "l'alternanza tra fasi di attivita' intensa e pause di quiete mette in evidenza quanto sia "
            "importante separare chiaramente i casi ordinari dalle condizioni eccezionali. Un osservatore "
            "frettoloso che si fermi al primo riferimento allo stesso argomento rischia di citare una "
            "configurazione non pertinente alla situazione richiesta."
        ),
        (
            "Osservazione operativa #{k}: la gestione dei flussi in ambienti con risorse contenute richiede "
            "disciplina nella lettura dei vincoli. Anche quando un parametro generico e' ben noto e compare "
            "piu' volte nel testo, la regola condizionata resta l'unico criterio valido quando si verificano "
            "le premesse descritte per quel caso."
        ),
        (
            "Riflessione architetturale #{k}: nei sistemi a piu' stadi, la chiarezza tra regola generale, "
            "eccezione esplicita e principio di fondo evita interpretazioni ambigue. Ogni sezione del manuale "
            "contribuisce a definire il contesto complessivo, ma solo la condizione pertinente determina la "
            "risposta esatta da riportare."
        ),
    ]

    k = 1
    while estimate_tokens("\n\n".join(paragraphs)) < target_tokens:
        tpl = filler_templates[(k - 1) % len(filler_templates)]
        paragraphs.append(f"## Appendice Narrativa #{k}\n" + tpl.format(k=k))
        k += 1

    return "\n\n".join(paragraphs)


def build_prompt() -> str:
    lines: List[str] = [
        "Analizza il manuale e rispondi in modo preciso per ciascuno dei 6 punti (N1..N6), "
        "rispettando le condizioni indicate e includendo anche l'interpretazione concettuale per N6.",
        "Per ogni punto indica ID, CODICE (o etichetta corrispondente) e VALORE/INDICAZIONE esatta:",
    ]
    for n in NEEDLES:
        lines.append(f"- {n.needle_id} [Difficoltà {n.difficulty_level} | {n.topic_hint}] — Condizione: {n.condition_note}")
    return "\n".join(lines)


def resolve_client(mod: Any) -> Any:
    for attr in ("LlamaCppClient", "Client", "BocconciniClient"):
        cls = getattr(mod, attr, None)
        if callable(cls):
            try:
                return cls()
            except TypeError:
                pass
    if hasattr(mod, "client"):
        return getattr(mod, "client")
    raise RuntimeError("Nessun client trovabile in bocconcini")


def extract_answer_and_meta(res: Any) -> Tuple[str, str, Dict[str, Any]]:
    meta: Dict[str, Any] = {"type": type(res).__name__}
    if isinstance(res, dict):
        meta["keys"] = list(res.keys())
        for key in ("answer", "risposta", "response", "text", "output", "final", "content"):
            val = res.get(key)
            if isinstance(val, str) and val.strip():
                return val, f"dict:{key}", meta
        for key in ("answer", "risposta", "response", "text", "output", "final", "content"):
            val = res.get(key)
            if isinstance(val, str):
                return val, f"dict_empty:{key}", meta
    if isinstance(res, str):
        return res, "str", meta
    return str(res), "str(res)", meta


def find_snippets(text: str, token: str, radius: int = 65) -> List[str]:
    out: List[str] = []
    if not text or not token:
        return out
    for m in re.finditer(re.escape(token), text, re.IGNORECASE):
        s = max(0, m.start() - radius)
        e = min(len(text), m.end() + radius)
        out.append("..." + text[s:e].replace("\n", " ").strip() + "...")
        if len(out) >= 2:
            break
    return out


def diagnose_needle(n: NeedleSpec, answer: str, raw_dump: str) -> Dict[str, Any]:
    up = answer.upper()
    low = answer.lower()
    up_all = f"{answer}\n{raw_dump}".upper()

    has_id = bool(re.search(rf"\b{re.escape(n.needle_id)}\b", up))
    has_anchor = n.anchor_phrase.upper() in up_all

    if n.needle_kind == "ago_concettuale":
        matched_concepts = [c for c in n.conceptual_markers if c.lower() in low]
        has_code = n.expected_code.upper() in up
        has_concept = len(matched_concepts) >= 2 or n.expected_value.lower() in low
        has_decoy = (n.decoy_code.upper() in up) or (n.decoy_value.lower() in low)
        if has_concept and not has_decoy:
            status = "OK" if has_code else "OK_CONCETTUALE"
            why = (
                f"Comprensione concettuale colta (marcatori trovati: {matched_concepts or ['frase_chiave']}; "
                f"codice_esplicito={has_code})."
            )
        elif has_concept and has_decoy:
            status = "OK_CON_DISTRATTORE"
            why = (
                f"Idea concettuale presente ({matched_concepts}), ma compare anche il profilo rigido opposto "
                f"({n.decoy_code} / {n.decoy_value})."
            )
        elif has_decoy:
            status = "ERRORE_CONCETTUALE_DISTRATTORE"
            why = (
                f"Agganciata la tesi rigida/opposta ({n.decoy_code} / {n.decoy_value}) invece del principio "
                f"concettuale ({n.expected_value})."
            )
        else:
            status = "MANCANTE_CONCETTUALE"
            why = (
                f"Principio concettuale non emerso (marcatori trovati={matched_concepts}, id={has_id}, "
                f"ancora={has_anchor}). Possibile perdita del capitolo discorsivo o sintesi troppo superficiale."
            )
        return {
            "id": n.needle_id,
            "level": n.difficulty_level,
            "kind": n.needle_kind,
            "status": status,
            "expected": f"{n.expected_code} | {n.expected_value}",
            "why": why,
            "snippets": find_snippets(answer, matched_concepts[0] if matched_concepts else n.needle_id),
        }

    hc = n.expected_code.upper() in up
    hv = n.expected_value.upper() in up
    dc = n.decoy_code.upper() in up
    dv = n.decoy_value.upper() in up

    if hc and hv and not (dc or dv):
        status = "OK"
        why = "Codice e valore esatti recuperati senza interferenze."
    elif hc and hv:
        status = "OK_CON_DISTRATTORE"
        why = f"Dato corretto presente, ma compare anche il distrattore ({n.decoy_code} / {n.decoy_value})."
    elif hc or hv:
        miss = "valore" if hc else "codice"
        status = "PARZIALE"
        why = (
            f"Recuperato solo {'codice' if hc else 'valore'}; manca {miss}. "
            f"Possibile taglio del chunk, estrazione incompleta o troncamento finale."
        )
    elif dc or dv:
        status = "ERRORE_DISTRATTORE"
        why = (
            f"Selezionato distrattore ({n.decoy_code} / {n.decoy_value}) al posto di "
            f"({n.expected_code} / {n.expected_value}); id={has_id}, ancora_vista={has_anchor}. "
            f"Condizione '{n.condition_note}' probabilmente non applicata o profilo ordinario prevalente."
        )
    else:
        status = "MANCANTE"
        why = (
            f"Ne' dato atteso ne' distrattore trovati (id={has_id}, ancora_vista={has_anchor}). "
            f"Possibile chunk non recuperato, contesto saturo o output troncato/vuoto."
        )

    tok_for_snip = n.expected_code if hc else (n.decoy_code if dc else n.needle_id)
    return {
        "id": n.needle_id,
        "level": n.difficulty_level,
        "kind": n.needle_kind,
        "status": status,
        "expected": f"{n.expected_code} | {n.expected_value}",
        "why": why,
        "snippets": find_snippets(answer, tok_for_snip),
    }


def run_stress_test() -> None:
    cog = int(os.environ.get("COG_TOKENS", "2040"))
    mult = float(os.environ.get("MULTIPLIER", "11.0"))

    corpus = build_corpus(cog_tokens=cog, multiplier=mult)
    prompt = build_prompt()

    print(
        f"[INIT] cog_tokens={cog} | multiplier={mult}x | corpus={len(corpus)} chars "
        f"(~{estimate_tokens(corpus)} tok) | prompt={len(prompt)} chars",
        flush=True,
    )

    t0 = time.perf_counter()
    try:
        print("[STEP 1/3] Importazione modulo bocconcini...", flush=True)
        import bocconcini  # type: ignore

        print("[STEP 2/3] Inizializzazione client e calibrazione (se presente)...", flush=True)
        client = resolve_client(bocconcini)
        if hasattr(client, "calibra"):
            print("[STEP 2b] Esecuzione client.calibra()...", flush=True)
            client.calibra()
            print("[STEP 2b] client.calibra() completata.", flush=True)

        targets = [n.anchor_phrase for n in NEEDLES] + [n.topic_hint for n in NEEDLES]
        print("[STEP 3/3] Avvio bocconcini.ask_stepwise(...) — in attesa di risposta...", flush=True)
        res = bocconcini.ask_stepwise(
            client,
            corpus,
            prompt,
            targets=targets,
            temperature=0.0,
        )
        print("[STEP 3/3] bocconcini.ask_stepwise(...) completata.", flush=True)
    except Exception as exc:
        dt = time.perf_counter() - t0
        print(f"\n[FALLIMENTO / BLOCCO INTERROTTO] dopo {dt:.2f}s", flush=True)
        print(f"Tipo eccezione : {type(exc).__name__}", flush=True)
        print(f"Messaggio      : {exc}", flush=True)
        print("Traceback (ultime 12 righe):", flush=True)
        for line in traceback.format_exc().splitlines()[-12:]:
            print("  " + line, flush=True)
        return

    dt = time.perf_counter() - t0
    answer, src_path, meta = extract_answer_and_meta(res)
    try:
        raw_dump = json.dumps(res, ensure_ascii=False, default=str)
    except Exception:
        raw_dump = str(res)

    diags = [diagnose_needle(n, answer, raw_dump) for n in NEEDLES]
    passed = sum(1 for d in diags if d["status"].startswith("OK"))

    print("\n" + "=" * 72, flush=True)
    print(f"ESITO TEST | Tempo: {dt:.2f}s | Superati: {passed}/{len(NEEDLES)} | Estrattore: {src_path}", flush=True)
    print(f"Lunghezza risposta: {len(answer)} chars | Metadati res: {meta}", flush=True)
    print("=" * 72, flush=True)

    for d in diags:
        print(
            f"\n[{d['id']}] Livello {d['level']} ({d['kind']}) -> STATO: {d['status']}\n"
            f"  Atteso  : {d['expected']}\n"
            f"  Diagnosi: {d['why']}",
            flush=True,
        )
        if d["snippets"]:
            print(f"  Estratti: {' || '.join(d['snippets'])}", flush=True)

    print("\n" + "-" * 72, flush=True)
    print("RISPOSTA COMPLETA", flush=True)
    print("-" * 72, flush=True)
    print(answer if answer.strip() else "<RISPOSTA VUOTA>", flush=True)


if __name__ == "__main__":
    run_stress_test()
