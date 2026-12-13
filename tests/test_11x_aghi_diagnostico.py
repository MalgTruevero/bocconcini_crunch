import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List
import re


@dataclass
class Needle:
    needle_id: str
    topic_hint: str
    condition_note: str
    expected_code: str
    expected_value: str
    decoy_code: str
    decoy_value: str
    anchor_phrase: str


NEEDLES: List[Needle] = [
    Needle(
        needle_id="N1",
        topic_hint="quota_rate_limit",
        condition_note="Solo quando tier='enterprise_edge' e burst_mode=True",
        expected_code="QL-8842-ENT",
        expected_value="420 req/min",
        decoy_code="QL-8842-STD",
        decoy_value="120 req/min",
        anchor_phrase="REGOLA_QUOTA_EDGE_ATTIVA",
    ),
    Needle(
        needle_id="N2",
        topic_hint="rollback_timeout",
        condition_note="Solo per rollback parziale su shard replicati (non su snapshot freddi)",
        expected_code="RB-309-REPL",
        expected_value="1750 ms",
        decoy_code="RB-309-COLD",
        decoy_value="9500 ms",
        anchor_phrase="FINESTRA_ROLLBACK_REPLICATO",
    ),
    Needle(
        needle_id="N3",
        topic_hint="checksum_policy",
        condition_note="Obbligatorio solo se payload_bytes > 65536 e compression='none'",
        expected_code="CK-7710-RAW",
        expected_value="CRC32C+BLAKE3",
        decoy_code="CK-7710-GZIP",
        decoy_value="SHA1-LEGACY",
        anchor_phrase="VERIFICA_INTEGRITA_RAW",
    ),
    Needle(
        needle_id="N4",
        topic_hint="queue_drain_grace",
        condition_note="Applicato quando drain_reason='thermal_cap' su nodo locale",
        expected_code="QD-512-THRM",
        expected_value="8.5 s",
        decoy_code="QD-512-MAINT",
        decoy_value="45.0 s",
        anchor_phrase="GRAZIA_SVUOTAMENTO_TERMICO",
    ),
    Needle(
        needle_id="N5",
        topic_hint="auth_token_skew",
        condition_note="Valido solo in modalita offline-clock-drift con NTP non sincronizzato",
        expected_code="AT-904-DRIFT",
        expected_value="35 s",
        decoy_code="AT-904-SYNC",
        decoy_value="5 s",
        anchor_phrase="TOLLERANZA_DERIVA_OROLOGIO",
    ),
    Needle(
        needle_id="N6",
        topic_hint="eviction_watermark",
        condition_note="Scatta solo quando cache_pin_ratio < 0.25 e free_ram_mb < 512",
        expected_code="EW-618-LOWRAM",
        expected_value="68%",
        decoy_code="EW-618-NORM",
        decoy_value="85%",
        anchor_phrase="SOGLIA_SFRATTO_MEMORIA_BASSA",
    ),
]


def estimate_tokens(text: str) -> int:
    return max(1, int(len(text) / 3.5))


def build_hard_corpus(cog_tokens: int = 2040, multiplier: float = 11.0) -> str:
    target_tokens = int(cog_tokens * multiplier)
    sections: List[str] = [
        "# MANUALE OPERATIVO DI SISTEMA — SPECIFICHE E CASI LIMITE\n"
        "Attenzione: molte sezioni contengono configurazioni simili ma valide solo in condizioni specifiche.\n"
        "Riporta sempre il codice e il valore esatto corrispondente alla condizione richiesta.\n"
    ]

    for n in NEEDLES:
        sections.append(
            f"## Sezione {n.topic_hint.replace('_', ' ').title()} (Profilo Alternativo)\n"
            f"Parametro di riferimento generico per {n.topic_hint}. "
            f"In configurazione ordinaria o non corrispondente al caso speciale: "
            f"codice={n.decoy_code}, valore={n.decoy_value}. "
            f"Nota: questo valore NON si applica quando ricorre la condizione speciale del manuale.\n"
        )

    for idx, n in enumerate(NEEDLES, start=1):
        sections.append(
            f"## Capitolo {idx}.{idx} — {n.topic_hint.upper()} (Caso Specifico)\n"
            f"Marcatore: {n.anchor_phrase}\n"
            f"Condizione vincolante: {n.condition_note}.\n"
            f"Specifica ufficiale: codice={n.expected_code}, valore={n.expected_value}.\n"
            f"Verifica che la condizione sia soddisfatta prima di citare il valore.\n"
        )

    filler_idx = 1
    while estimate_tokens("\n\n".join(sections)) < target_tokens:
        sections.append(
            f"## Appendice Diagnostica #{filler_idx} — Note di Pipeline e Coda\n"
            f"Blocco {filler_idx}: i worker elaborano batch sequenziali verificando intestazioni, "
            f"contatori di retry, stato della coda e soglie di sicurezza. Se un payload supera la "
            f"dimensione attesa o una risorsa risulta contesa, il sistema registra l'evento "
            f"e prosegue sul ramo successivo senza bloccare l'intero ciclo.\n"
        )
        filler_idx += 1

    return "\n\n".join(sections)


def build_prompt() -> str:
    items = "\n".join(
        f"- {n.needle_id} ({n.topic_hint} | {n.condition_note}): restituisci CODICE e VALORE esatti."
        for n in NEEDLES
    )
    return (
        "Estrai dal testo i 6 parametri esatti richiesti. Sii conciso e preciso, senza preamboli lunghi.\n"
        "Per ciascun punto indica solo: ID, CODICE esatto, VALORE esatto.\n"
        f"{items}"
    )


def make_client(bocconcini_mod: Any) -> Any:
    for attr in ("LlamaCppClient", "Client", "BocconciniClient"):
        cls = getattr(bocconcini_mod, attr, None)
        if callable(cls):
            try:
                return cls()
            except TypeError:
                pass
    if hasattr(bocconcini_mod, "client"):
        return getattr(bocconcini_mod, "client")
    raise RuntimeError("Nessun client istanziabile trovato in bocconcini")


def extract_answer_text(res: Any) -> str:
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        for key in ("answer", "risposta", "response", "text", "output", "final", "content"):
            val = res.get(key)
            if isinstance(val, str) and val.strip():
                return val
        return str(res)
    return str(res)




def _needle_scope(ans_upper, needle_id):
    pfx = needle_id.upper() + ":"
    lines = [ln.strip()[len(pfx):].strip() for ln in ans_upper.splitlines() if ln.strip().startswith(pfx)]
    return "\n".join(lines) if lines else ans_upper

def _value_hit(expected, scope):
    if expected.upper() in scope:
        return True
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", expected)
    if not m:
        return False
    return re.search(r"(?<![\d.])" + re.escape(m.group(1)) + r"(?![\d.])", scope) is not None


def diagnose_answer(answer: str) -> List[Dict[str, Any]]:
    diag: List[Dict[str, Any]] = []
    ans_upper = answer.upper()
    truncated_hint = (
        len(answer.strip()) > 0
        and not answer.strip().endswith((".", ")", "]", "}", "%", "s", "n", "3"))
        and len(answer) > 250
    )

    for n in NEEDLES:
        scope = _needle_scope(ans_upper, n.needle_id)
        has_code = n.expected_code.upper() in scope
        has_val = _value_hit(n.expected_value, scope)
        has_decoy_code = n.decoy_code.upper() in scope
        has_decoy_val = _value_hit(n.decoy_value, scope)

        if has_code and has_val:
            status = "OK"
            reason = "Codice e valore esatti recuperati."
        elif has_code or has_val:
            status = "PARZIALE"
            reason = (
                f"Trovato solo {'codice' if has_code else 'valore'}; "
                f"manca {'il valore' if has_val else 'il codice'} (possibile sintesi incompleta o taglio)."
            )
        elif has_decoy_code or has_decoy_val:
            status = "ERRORE_DISTRATTORE"
            reason = (
                f"Agganciato il distrattore ({n.decoy_code} / {n.decoy_value}) invece del caso "
                f"condizionato ({n.expected_code} / {n.expected_value})."
            )
        else:
            status = "MANCANTE"
            reason = (
                "Ne l'ago ne il distrattore compaiono nell'output: possibile chunk non recuperato, "
                "finestra troppo stretta o troncamento finale prima di arrivare a questo punto."
                + (" (Possibile troncamento a fine risposta)" if truncated_hint else "")
            )

        diag.append(
            {
                "id": n.needle_id,
                "status": status,
                "expected": f"{n.expected_code} | {n.expected_value}",
                "reason": reason,
            }
        )
    return diag


def run_test(cog_tokens: int = 2040, multiplier: float = 11.0) -> None:
    corpus = build_hard_corpus(cog_tokens=cog_tokens, multiplier=multiplier)
    prompt = build_prompt()
    corpus_tok = estimate_tokens(corpus)

    print(f"Finestra cognitiva base: {cog_tokens} tok")
    print(f"Moltiplicatore target:   {multiplier}x (~{int(cog_tokens * multiplier)} tok)")
    print(f"Corpus generato:         {len(corpus)} chars (~{corpus_tok} tok stimati)")

    t0 = time.perf_counter()
    try:
        import bocconcini  # type: ignore

        client = make_client(bocconcini)
        if hasattr(client, "calibra"):
            try:
                client.calibra()
            except Exception:
                pass

        targets = [n.anchor_phrase for n in NEEDLES] + [n.topic_hint for n in NEEDLES]
        res = bocconcini.ask_stepwise(
            client,
            corpus,
            prompt,
            targets=targets,
            temperature=0.0,
        )
        answer = extract_answer_text(res)
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        print(f"\n[!] Esecuzione bocconcini non completata ({elapsed:.2f}s): {exc}")
        return

    elapsed = time.perf_counter() - t0
    diag = diagnose_answer(answer)
    ok_count = sum(1 for d in diag if d["status"] == "OK")

    print(f"\nTempo totale: {elapsed:.2f}s | Aghi esatti: {ok_count}/{len(NEEDLES)}")
    if isinstance(res, dict):
        print("Chiavi restituite:", list(res.keys()))

    print("\n--- DIAGNOSI COSTRUTTIVA ---")
    for d in diag:
        print(f"[{d['id']}] {d['status']} -> Atteso: {d['expected']}\n    Diagnosi: {d['reason']}")

    print("\n--- RISPOSTA MODELLO ---")
    print(answer)


if __name__ == "__main__":
    cog = int(os.environ.get("COG_TOKENS", "2040"))
    mult = float(os.environ.get("MULTIPLIER", "11.0"))
    run_test(cog_tokens=cog, multiplier=mult)
