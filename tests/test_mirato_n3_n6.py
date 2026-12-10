import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

import bocconcini
from bocconcini import memory as bmem


@dataclass
class Needle:
    nid: str
    topic: str
    cond: str
    code: str
    val: str
    decoy_code: str
    decoy_val: str
    anchor: str


NEEDLES: List[Needle] = [
    Needle(
        "N1", "quota_rate_limit",
        "Solo quando tier='enterprise_edge' e burst_mode=True",
        "QL-8842-ENT", "420 req/min", "QL-8842-STD", "120 req/min",
        "REGOLA_QUOTA_EDGE_ATTIVA",
    ),
    Needle(
        "N2", "rollback_timeout",
        "Solo per rollback parziale su shard replicati (non su snapshot freddi)",
        "RB-309-REPL", "1750 ms", "RB-309-COLD", "9500 ms",
        "FINESTRA_ROLLBACK_REPLICATO",
    ),
    Needle(
        "N3", "checksum_policy",
        "Obbligatorio solo se payload_bytes > 65536 e compression='none'",
        "CK-7710-RAW", "CRC32C+BLAKE3", "CK-7710-GZIP", "SHA1-LEGACY",
        "VERIFICA_INTEGRITA_RAW",
    ),
    Needle(
        "N6", "eviction_watermark",
        "Scatta solo quando cache_pin_ratio < 0.25 e free_ram_mb < 512",
        "EW-618-LOWRAM", "68%", "EW-618-NORM", "85%",
        "SOGLIA_SFRATTO_MEMORIA_BASSA",
    ),
]


def est_tokens(text: str) -> int:
    return max(1, int(len(text) / 3.5))


def make_corpus(cog_tokens: int = 2040, mult: float = 3.0) -> str:
    target = int(cog_tokens * mult)
    parts: List[str] = [
        "# MANUALE OPERATIVO — SPECIFICHE E CASI LIMITE\n"
        "Ogni regola ha un profilo alternativo generico e un caso specifico vincolato.\n"
    ]
    for n in NEEDLES:
        parts.append(
            f"## Profilo Alternativo {n.topic}\n"
            f"Configurazione ordinaria: codice={n.decoy_code}, valore={n.decoy_val}.\n"
        )
    for idx, n in enumerate(NEEDLES, 1):
        parts.append(
            f"## Caso Specifico {idx} — {n.topic}\n"
            f"Marcatore: {n.anchor}\n"
            f"Condizione: {n.cond}.\n"
            f"Specifica ufficiale: codice={n.code}, valore={n.val}.\n"
        )
    k = 1
    while est_tokens("\n\n".join(parts)) < target:
        parts.append(
            f"## Appendice #{k}\n"
            f"Blocco {k}: controllo code, retry, buffer e metriche di routine.\n"
        )
        k += 1
    return "\n\n".join(parts)


def make_client() -> Any:
    for name in ("LlamaCppClient", "Client", "BocconciniClient"):
        cls = getattr(bocconcini, name, None)
        if callable(cls):
            try:
                return cls()
            except TypeError:
                pass
    raise RuntimeError("Client non trovato in bocconcini")


def probe_windows(doc: str, targets: List[Any], client: Any) -> None:
    prof = bmem.matrioska_profile(client)
    max_tok = prof["answer_tokens"]
    win_max = prof.get("window_max_chars", 2000)
    per_tg = prof.get("windows_per_target", 12)
    tl = [bmem._LEGGI, bmem._CERCA, bmem._SFOGLIA] + (
        [bmem._LEGGI_RAMO] if getattr(client, "spill", False) else []
    )
    room = max(
        64,
        prof["usable_budget"]
        + bmem.furniture_tokens(client, tl)
        - bmem.furniture_tokens(client, [])
        - int(max_tok),
    )
    rc = int(room * prof["chars_per_token"])
    par_sep = "\n\n" if "\n\n" in doc else "\n"
    low = doc.lower()

    print(f"[PARAMETRI] rc={rc} chars | win_max={win_max} | per_target={per_tg} | usable={prof['usable_budget']}")
    for i, tg in enumerate(targets, 1):
        loc, asked = bmem._target_pair(tg)
        w1 = bmem._find_windows(doc, low, loc.lower().strip(), win_max, max_tok, rc, per_tg, par_sep)
        w2 = bmem._find_windows(doc, low, asked.lower().strip(), win_max, max_tok, rc, per_tg, par_sep)
        merged = bmem._merge_rr(w1, w2) if asked.lower().strip() != loc.lower().strip() else w1
        packed = bmem._pack_windows(merged, rc)
        print(
            f"  T{i} loc={loc!r} | asked={asked!r} -> "
            f"w_loc={len(w1)}, w_ask={len(w2)}, merged={len(merged)}, packed={len(packed)}"
        )
        for j, pw in enumerate(packed[:2]):
            print(f"    packed[{j}]: {pw[:180].replace(chr(10), ' ')}")


def run_variant(name: str, doc: str, targets: List[Any], client: Any) -> None:
    print(f"\n================ {name} ================")
    probe_windows(doc, targets, client)
    q = "Estrai codice e valore per ciascun target indicato."
    t0 = time.perf_counter()
    res = bocconcini.ask_stepwise(client, doc, q, targets=targets, temperature=0.0)
    dt = time.perf_counter() - t0
    meta = res.get("meta", {}) if isinstance(res, dict) else {}
    print(f"Tempo: {dt:.2f}s | sub_calls={meta.get('sub_calls')} | found={meta.get('found_count')} | not_found={meta.get('not_found_count')} | ungrounded={meta.get('ungrounded_count')}")
    print("FINDINGS:", meta.get("findings"))
    print("TEXT:\n" + str(res.get("text", res) if isinstance(res, dict) else res))


def main() -> None:
    cog = int(os.environ.get("COG_TOKENS", "2040"))
    mult = float(os.environ.get("MULTIPLIER", "3.0"))
    doc = make_corpus(cog, mult)
    client = make_client()
    if hasattr(client, "calibra"):
        try:
            client.calibra()
        except Exception:
            pass

    subset = [n for n in NEEDLES if n.nid in ("N3", "N6")]

    # Variante A: solo anchor_phrase (come nel test precedente)
    run_variant("VARIANTE A (solo anchor)", doc, [n.anchor for n in subset], client)

    # Variante B: coppia (anchor, domanda esplicita su codice e valore)
    paired = [
        (n.anchor, f"codice e valore per {n.anchor} ({n.topic})")
        for n in subset
    ]
    run_variant("VARIANTE B (coppia locator + domanda esplicita)", doc, paired, client)


if __name__ == "__main__":
    main()
