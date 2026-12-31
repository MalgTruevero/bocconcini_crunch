"""bocconcini.memory - verbatim chunks on disk, only the index in RAM.

Standard library only. Python informs (structure, labels), the model decides
(which branch to read). Nothing here calls a model or a server.
"""
from __future__ import annotations
import ast, hashlib, json, logging, math, os, re, shutil, time, zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from .client import (split_text, estimate_tokens, ModelError, _STRONG_ERROR_KINDS,
                     finestra_utilizzabile, CTX_MARGIN, OVERHEAD_MESSAGGIO_FALLBACK,
                     TEMPERATURA_NAVIGA, TEMPERATURA_STEPWISE, _cpt, __version__)

log = logging.getLogger("bocconcini")

__all__ = ["DocNode", "DocTree", "TreeError", "etichetta", "naviga", "albero_codice", "trova_fatti", "prepara_albero_ricco", "matrioska_profile", "prepare_matrioska_tree", "calibra_navigazione",
           "verifica_ancoraggio_valore", "verifica_ancoraggio_n1", "ultimo_ancoraggio",
           "FATTI_TOKEN_PER_FATTO", "FATTO_MAX_CHAR", "FATTI_PARENT_FATTORE",
           "VISTA_BUDGET_TOKEN_DEFAULT", "VISTA_RIGA_LABEL_MIN", "VISTA_RISERVATO_CHAR", "VISTA_LABEL_UTILE_MIN",
           "ETICHETTA_SUMMARY_MAX", "ETICHETTA_LABEL_MAX", "ETICHETTA_NOMI_CODICE", "ETICHETTA_NUMERI", "ETICHETTA_TERMINI", "ETICHETTA_PAROLA_MIN_LETTERE",
           "CODICE_LABEL_MAX", "CODICE_SUMMARY_MAX", "CODICE_CHIAMATE_MOSTRATE",
           "NAVIGA_SOGLIA_EVICT", "NAVIGA_EVICT_A", "NAVIGA_RETRY_RISPOSTA_MAX_CHAR", "NAVIGA_RETRY_MAX_TOKENS",
           "NAVIGA_CERCA_NODO_MAX_TURNO", "NAVIGA_RICERCA_LIMIT", "NAVIGA_CACHE_ID", "NAVIGA_NOMI_SUGGERITI", "NAVIGA_CANDIDATI_AMBIGUI",
           "CERCA_LIMIT_DEFAULT", "CERCA_PUNTEGGIO_FRASE", "CERCA_PUNTEGGIO_NORMALIZZATA", "CERCA_OCCORRENZE_MAX",
           "CERCA_PESO_FOGLIA", "CERCA_PESO_CONTENITORE", "CERCA_BONUS_FOGLIA", "CERCA_PREVIEW_MAX",
           "CERCA_PREVIEW_PRIMA", "CERCA_PREVIEW_DOPO",
           "EVICT_PREVIEW_MAX", "EVICT_PAROLA_MIN", "EVICT_STOPWORDS",
           "CALIBRA_NAV_MAX_PROFONDITA", "CALIBRA_NAV_BUDGET_TOKEN", "CALIBRA_NAV_HOPS_EXTRA",
           "STORAGE_MAX_BACKUPS", "STORAGE_DIARIO_RIGHE", "STORAGE_DETTAGLIO_MAX", "STORAGE_ZIP_SOGLIA_NODI", "STORAGE_STEM_MAX",
           "FATTI_CONTESTO_PRIMA", "FATTI_CONTESTO_DOPO", "FATTI_FREQ_MAX_ALFANUM", "FATTI_FREQ_MIN", "FATTI_FREQ_DIVISORE",
           "FATTI_CODICE_SEG_INIZIALE_MIN", "FATTI_CODICE_SEG_MIN", "FATTI_CODICE_SEG_MAX",
           "FATTI_SIGLA_LETTERE_MIN", "FATTI_SIGLA_CIFRE_MIN", "FATTI_SIGLA_CIFRE_MAX",
           "FATTI_NUMERO_CIFRE_MIN", "FATTI_NOME_PAROLA_MIN", "FATTI_CHIAVE_MIN",
           "FATTI_VIRGOLETTE_MIN", "FATTI_VIRGOLETTE_MAX",
           "FATTI_SIEVE_CONTESTO", "FATTI_SIEVE_PREFISSO_MIN", "FATTI_SIEVE_CIFRE_FORTE", "FATTI_SIEVE_CIFRE_MIN",
           "ASK_WINDOWS_OUTPUT_MAX", "DEDUP_SOGLIA_OVERLAP", "HEADING_MAIUSCOLE_SOGLIA", "HEADING_PAROLE_MAX",
           "PARTIAL_OCCORRENZE_MAX", "PARTIAL_HALF_DIVISORE", "PARTIAL_HALF_MIN", "PARTIAL_HALF_MAX",
           "PARTIAL_TERMINE_RARO_MIN", "PARTIAL_PESO_RARO", "PARTIAL_PESO_DISTINCT",
           "PARTIAL_BONUS_URL", "PARTIAL_BONUS_LOCALHOST", "PARTIAL_BONUS_PORTA", "PARTIAL_BONUS_DEFINIZIONE", "PARTIAL_HITS_MAX",
           "PARTIAL_RISULTATI_MIN", "PARTIAL_RISULTATI_MAX",
           "FIND_WINDOWS_PAROLA_MIN", "FIND_WINDOWS_VICINATO_DIVISORE", "FIND_WINDOWS_BORDO_DIVISORE",
           "FIND_WINDOWS_BORDO_MAX_CHAR", "FIND_WINDOWS_FALLBACK_RISULTATI",
           "TARGET_ITEM_MIN", "TARGET_ITEM_MAX", "TARGET_MAX",
           "TARGET_MODELLO_ITEM_MIN", "TARGET_MODELLO_ITEM_MAX", "TARGET_MODELLO_MAX_TOKENS",
           "SCORE_PAROLA_MIN"]

# --- Politica dichiarata (punto 07q, voci 5.17-5.20) -------------------------
# Tetti di qualita' dell'indice, NON misure: valori storici invariati. Ogni
# taglio e' contato e dichiarato (ultimo_fatti / ultima_etichetta /
# ultimo_albero_codice / chiavi additive di vista): omesso != assente, il testo
# integrale resta nel ramo su disco. Il cpt non e' duplicato: fonte unica
# _cpt("text") in client.py (3.2, politica pessimistica dichiarata).
FATTI_TOKEN_PER_FATTO = 4        # token/fatto nel tetto derivato dal profilo
FATTO_MAX_CHAR = 80              # singolo fatto oltre questo tetto: accorciato
FATTI_PARENT_FATTORE = 2         # fallback blocco parent: taglio a fattore*tetto
VISTA_BUDGET_TOKEN_DEFAULT = None  # compatibilita': nessun default universale hardware
VISTA_RIGA_LABEL_MIN = 80        # label nella riga minima di vista
VISTA_RISERVATO_CHAR = 20        # margine riservato nella riga minima
VISTA_LABEL_UTILE_MIN = 8        # sotto questo spazio utile: solo id+token
ETICHETTA_SUMMARY_MAX = 160
ETICHETTA_LABEL_MAX = 80
ETICHETTA_NOMI_CODICE = 8        # nomi def/class mostrati in etichetta
ETICHETTA_NUMERI = 8             # numeri distinti mostrati nel summary
ETICHETTA_TERMINI = 6            # termini frequenti mostrati nel summary
ETICHETTA_PAROLA_MIN_LETTERE = 5 # lunghezza minima parola contenutistica
CODICE_LABEL_MAX = 110           # label/docstring in albero_codice
CODICE_SUMMARY_MAX = 200         # summary in albero_codice
CODICE_CHIAMATE_MOSTRATE = 8     # chiamate mostrate nel summary

# --- Politica dichiarata (punto 07r, voci 5.24-5.26) -------------------------
# Soglie e tetti di naviga, NON misure: valori storici invariati. Caratteri e
# token NON sono equivalenti: il retry overflow li dichiara separati, con il
# cpt usato per convertirli (fonte in meta). Ogni taglio e' contato e
# dichiarato in meta: omesso != assente, il testo integrale resta su disco.
NAVIGA_SOGLIA_EVICT = 0.90       # prompt oltre questa frazione del cognitivo: evict
NAVIGA_EVICT_A = 0.70            # evict fino a questa frazione del cognitivo
NAVIGA_RETRY_RISPOSTA_MAX_CHAR = 150  # caratteri chiesti nella risposta al retry overflow
NAVIGA_RETRY_MAX_TOKENS = 150    # max_tokens del retry overflow (non convertito dai char)
NAVIGA_CERCA_NODO_MAX_TURNO = 4  # chiamate cerca_nodo onorate per turno
NAVIGA_RICERCA_LIMIT = 4         # limit della ricerca interna _cerca in naviga
NAVIGA_CACHE_ID = 4              # id memorizzati per query nella cache ricerche
NAVIGA_NOMI_SUGGERITI = 3        # nomi della domanda suggeriti nell'indice
NAVIGA_CANDIDATI_AMBIGUI = 6     # candidati mostrati per un nome ambiguo

# --- Politica dichiarata (punto 07s, voci 5.27-5.30) -------------------------
# Tetti di ricerca/evict/calibrazione/storage, NON misure: valori storici
# invariati. Omesso/tagliato != assente: i tagli sono contati e dichiarati
# (ultimo_cerca / ultimo_evict + meta naviga / ultimo_calibra_navigazione /
# chiavi additive del ritorno save). Il testo integrale resta su disco.
CERCA_LIMIT_DEFAULT = 8          # default dichiarato di _cerca (naviga passa NAVIGA_RICERCA_LIMIT)
CERCA_PUNTEGGIO_FRASE = 30       # frase esatta presente nel testo (lowercase)
CERCA_PUNTEGGIO_NORMALIZZATA = 20  # frase normalizzata presente (>=3 caratteri)
CERCA_OCCORRENZE_MAX = 5         # occorrenze di una parola contate fino a qui
CERCA_PESO_FOGLIA = 2            # peso occorrenze in una foglia
CERCA_PESO_CONTENITORE = 1       # peso occorrenze in un contenitore
CERCA_BONUS_FOGLIA = 5           # bonus perche' aprire un contenitore brucia un passo
CERCA_PREVIEW_MAX = 160          # caratteri di preview per candidato
CERCA_PREVIEW_PRIMA = CERCA_PREVIEW_MAX // 3            # ~53 char prima del match
CERCA_PREVIEW_DOPO = CERCA_PREVIEW_MAX - CERCA_PREVIEW_MAX // 3  # ~107 dopo
EVICT_PREVIEW_MAX = 120          # caratteri di preview nello stub senza domanda
EVICT_PAROLA_MIN = 3             # lunghezza minima parola della domanda/ramo
# Stopword dello stub: politica di lingua dichiarata (lista storica invariata).
EVICT_STOPWORDS = frozenset("""nel nella nelle nei negli con sono qui
che per non una uno della delle del dei
gli questo questa quello quella fare avere
essere tipo cosa come dove quando anche solo
tutto molto piu ora mai the and for with
from this that what which has have been
will would python file testo codice funzione""".split())
_EVICT_PAROLA = re.compile(r"[A-Za-zÀ-ÿ0-9_]{%d,}" % EVICT_PAROLA_MIN)
CALIBRA_NAV_MAX_PROFONDITA = 10  # tetto strumento della misura, non capacita' del modello
CALIBRA_NAV_BUDGET_TOKEN = 1500  # budget per naviga durante la calibrazione
CALIBRA_NAV_HOPS_EXTRA = 2       # max_hops derivato: profondita' + questo extra
STORAGE_MAX_BACKUPS = 5          # versioni precedenti tenute in _backup
STORAGE_DIARIO_RIGHE = 500       # righe di diario.json tenute alla rotazione
STORAGE_DETTAGLIO_MAX = 400      # caratteri di detail per riga di diario
STORAGE_ZIP_SOGLIA_NODI = 100    # sopra questa soglia di nodi reali: chunks.zip
STORAGE_STEM_MAX = 48            # caratteri di stem dell'id nel nome file (hash a parte)

# --- Politica dichiarata (punto 07t, voci 6.1-6.6) ---------------------------
# Contesto, frequenze e lunghezze dei pattern fatti, cap output delle finestre,
# soglia dedup e soglie heading: NON misure, valori storici invariati. Ogni
# scarto/taglio e' contato e dichiarato (ultimo_trova_fatti / ultimo_ask_windows
# / ultimo_dedup): scartato != assente, il testo integrale resta su disco.
FATTI_CONTESTO_PRIMA = 90        # caratteri di contesto prima del match (6.1)
FATTI_CONTESTO_DOPO = 40         # caratteri di contesto dopo il match (6.1)
FATTI_FREQ_MAX_ALFANUM = 999999  # frequenza massima dei valori alfanumerici (6.2)
FATTI_FREQ_MIN = 10              # pavimento della frequenza massima non alfanumerica
FATTI_FREQ_DIVISORE = 1000       # max(FATTI_FREQ_MIN, len(testo)//FATTI_FREQ_DIVISORE)
FATTI_CODICE_SEG_INIZIALE_MIN = 2  # primo segmento alfanumerico di un codice (6.3)
FATTI_CODICE_SEG_MIN = 1         # segmento dopo -/_ : lunghezza minima
FATTI_CODICE_SEG_MAX = 8         # segmento dopo -/_ : lunghezza massima
FATTI_SIGLA_LETTERE_MIN = 3      # sigla: lettere maiuscole minime
FATTI_SIGLA_CIFRE_MIN = 1        # sigla: cifre minime
FATTI_SIGLA_CIFRE_MAX = 6        # sigla: cifre massime
FATTI_NUMERO_CIFRE_MIN = 4       # numero: cifre minime
FATTI_NOME_PAROLA_MIN = 3        # nome: lettere minime per parola (1 maiuscola + resto)
FATTI_CHIAVE_MIN = 16            # chiave: caratteri minimi
FATTI_VIRGOLETTE_MIN = 3         # virgolette: caratteri minimi del contenuto
FATTI_VIRGOLETTE_MAX = 60        # virgolette: caratteri massimi del contenuto
FATTI_SIEVE_CONTESTO = 40        # sieve: contesto +- intorno al codice
FATTI_SIEVE_PREFISSO_MIN = 2     # sieve: lettere minime del prefisso di sole lettere
FATTI_SIEVE_CIFRE_FORTE = 3      # sieve: cifre che bastano da sole (bypass/fallback)
FATTI_SIEVE_CIFRE_MIN = 1        # sieve: cifre richieste con contesto/prefisso non tecnico
ASK_WINDOWS_OUTPUT_MAX = None    # nessun cap output universale (6.4); nome mantenuto per compatibilita' import
DEDUP_SOGLIA_OVERLAP = 0.5       # soglia overlap dedup (6.5), fuori dal percorso stepwise
HEADING_MAIUSCOLE_SOGLIA = 0.90  # heading: frazione di lettere maiuscole (6.6)
HEADING_PAROLE_MAX = 3           # heading: parole massime

# --- Coefficienti profilo Matrioska: POLITICA dichiarata, non misure -------
# Frazioni/divisori storici invariati, in attesa della curva misurata di
# calibra_navigazione: NON sono misure hardware e non vanno spacciati tali.
# Configurabili per chiamata via matrioska_profile(politica={...}) validato;
# provenienza/sorgente dichiarate in derivato e politica_profilo.
# window_max_chars NON e' piu' usable*2 (cpt implicito 2): budget finestra
# in TOKEN (usable//PROFILO_WINDOW_TOKEN_DIVISORE, politica) convertito in
# caratteri col cpt MISURATO/dichiarato; cpt assente/scartato => None
# dichiarato (ask_stepwise non fattibile senza window esplicito).
PROFILO_INDEX_DIVISORE = 4
PROFILO_ANSWER_DIVISORE = 4
PROFILO_MARGINE_DIVISORE = 10
PROFILO_TOKEN_PER_FATTO = 120
PROFILO_ROW_BASE = 28
PROFILO_ROW_PER_FATTO = 4
PROFILO_HOPS_BASE = 1
PROFILO_HOPS_DIVISORE = 1000
PROFILO_CALLS_BASE = 1
PROFILO_CALLS_DIVISORE = 3000
PROFILO_WINDOWS_DIVISORE = 200
PROFILO_WINDOW_TOKEN_DIVISORE = 2
_PROFILO_POLITICA_DEFAULT = {
    "index_divisore": PROFILO_INDEX_DIVISORE,
    "answer_divisore": PROFILO_ANSWER_DIVISORE,
    "margine_divisore": PROFILO_MARGINE_DIVISORE,
    "token_per_fatto": PROFILO_TOKEN_PER_FATTO,
    "row_base": PROFILO_ROW_BASE,
    "row_per_fatto": PROFILO_ROW_PER_FATTO,
    "hops_base": PROFILO_HOPS_BASE,
    "hops_divisore": PROFILO_HOPS_DIVISORE,
    "calls_base": PROFILO_CALLS_BASE,
    "calls_divisore": PROFILO_CALLS_DIVISORE,
    "windows_divisore": PROFILO_WINDOWS_DIVISORE,
    "window_token_divisore": PROFILO_WINDOW_TOKEN_DIVISORE,
}
_PROFILO_POLITICA_ZERO_OK = frozenset({"row_base", "row_per_fatto", "hops_base", "calls_base"})

def _valida_politica_profilo(politica):
    """(politica completa, sorgente). Chiavi ignote/valori non int veri o
    fuori intervallo: ValueError dichiarato, nessuna coercion silenziosa."""
    if politica is None:
        return dict(_PROFILO_POLITICA_DEFAULT), "default politica dichiarata"
    if not isinstance(politica, dict):
        raise ValueError("politica profilo: atteso dict o None, ricevuto %r" % (politica,))
    ignote = sorted(set(politica) - set(_PROFILO_POLITICA_DEFAULT))
    if ignote:
        raise ValueError("politica profilo: chiavi ignote %s (note: %s)"
                         % (", ".join(ignote), ", ".join(sorted(_PROFILO_POLITICA_DEFAULT))))
    out = dict(_PROFILO_POLITICA_DEFAULT)
    for k, v in politica.items():
        minimo = 0 if k in _PROFILO_POLITICA_ZERO_OK else 1
        if isinstance(v, bool) or not isinstance(v, int) or v < minimo:
            raise ValueError("politica profilo: %s=%r non valido (int vero >= %d)"
                             % (k, v, minimo))
        out[k] = v
    return out, "parametro politica (override su default dichiarata)"

def _cpt_valido(v):
    """cpt fisico: numero vero finito > 0 (bool mai misura). None se invalido."""
    import math
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) and f > 0 else None

# --- Politica dichiarata (punto 07u, voci 6.7-6.11) --------------------------
# Tetti di finestre parziali/fuzzy, target e score: NON misure, valori storici
# invariati. Tagliato/scartato != assente: i conteggi sono dichiarati negli
# attributi modulo ultimo_partial_windows / ultimo_find_windows / ultimo_target
# / ultimo_score_finestre. Il testo integrale resta su disco.
PARTIAL_OCCORRENZE_MAX = 200     # occorrenze contate per termine (6.7)
PARTIAL_HALF_DIVISORE = 2        # half = max(MIN, min(MAX, rc // divisore))
PARTIAL_HALF_MIN = 200           # pavimento half: politica dichiarata, non misura
PARTIAL_HALF_MAX = 600           # tetto half: politica dichiarata, non misura
PARTIAL_TERMINE_RARO_MIN = 8     # lunghezza minima di un termine "raro"
PARTIAL_PESO_RARO = 2            # peso per termine raro presente
PARTIAL_PESO_DISTINCT = 10       # peso per termine distinto presente
PARTIAL_BONUS_URL = 15           # bonus assegnazione con URL http(s)
PARTIAL_BONUS_LOCALHOST = 20     # bonus 127.0.0.1 / localhost nella finestra
PARTIAL_BONUS_PORTA = 5          # bonus porta numerica :NN..NNNNN
PARTIAL_BONUS_DEFINIZIONE = 100  # bonus definizione/assegnazione di un termine della domanda (una volta per finestra)
PARTIAL_HITS_MAX = 20            # cap del contributo delle occorrenze totali
PARTIAL_RISULTATI_MIN = 1        # risultati = max(MIN, min(MAX, per_target))
PARTIAL_RISULTATI_MAX = 4        # tetto risultati per target
FIND_WINDOWS_PAROLA_MIN = 3      # lunghezza minima parola fuzzy (6.8)
FIND_WINDOWS_VICINATO_DIVISORE = 32  # vicinato fuzzy: rc // divisore per lato
FIND_WINDOWS_BORDO_DIVISORE = 64     # ricerca spazio al bordo: rc // divisore
FIND_WINDOWS_BORDO_MAX_CHAR = 40     # spazio accettato entro questi char dal bordo
FIND_WINDOWS_FALLBACK_RISULTATI = 3  # finestre del canale tenute accanto al fallback parziale
TARGET_ITEM_MIN = 3              # item deterministico: caratteri minimi (6.9)
TARGET_ITEM_MAX = 120            # item deterministico: caratteri massimi
TARGET_MAX = 8                   # target massimi (deterministici e da modello)
TARGET_MODELLO_ITEM_MIN = 3      # item da modello: caratteri minimi
TARGET_MODELLO_ITEM_MAX = 40     # item da modello: caratteri massimi
TARGET_MODELLO_MAX_TOKENS = 60   # max_tokens della chiamata elenco al modello
SCORE_PAROLA_MIN = 4             # parola minima della query nello score (6.11)

# --- Politica dichiarata: ancoraggio entita-valore (zero dipendenze) --------
# Doppio controllo deterministico: BM25 lessicale sulle frasi sorgente +
# verifica stessa frase oggetto/attributo/valore. Soglie dichiarate, non misure.
ANCHOR_BM25_K1 = 1.5
ANCHOR_BM25_B = 0.75
ANCHOR_BM25_MIN_IDF_COVERAGE = 0.60
ANCHOR_BM25_MIN_RATIO_TOP = 0.50

# Evidenza additiva dell'ultima operazione (ATTRIBUTO, non ritorno: le firme e
# le chiavi esistenti non cambiano). Lettura: bocconcini.memory.ultimo_fatti ecc.
ultimo_fatti: Dict[str, Any] = {}
ultimo_cerca: Dict[str, Any] = {}
ultimo_evict: Dict[str, Any] = {}
ultimo_calibra_navigazione: Dict[str, Any] = {}
ultimo_storage: Dict[str, Any] = {}
ultimo_trova_fatti: Dict[str, Any] = {}
ultimo_ask_windows: Dict[str, Any] = {}
ultimo_dedup: Dict[str, Any] = {}
ultimo_partial_windows: Dict[str, Any] = {}
ultimo_find_windows: Dict[str, Any] = {}
ultimo_target: Dict[str, Any] = {}
ultimo_score_finestre: Dict[str, Any] = {}
ultima_etichetta: Dict[str, Any] = {}
ultimo_albero_codice: Dict[str, Any] = {
    "chiamate_omesse": 0, "chiamate_non_nodi": 0,
    "label_tagliate_char": 0, "docstring_tagliate_char": 0, "summary_tagliate_char": 0,
}
ultimo_ancoraggio: Dict[str, Any] = {}
# Alias storici privati (valore unico nelle costanti STORAGE_* dichiarate).
_MAX_BACKUPS = STORAGE_MAX_BACKUPS
_DIARY_KEEP = STORAGE_DIARIO_RIGHE
_ZIP_ABOVE = STORAGE_ZIP_SOGLIA_NODI


class TreeError(RuntimeError):
    """A branch could not be read. Never confused with an empty branch."""


@dataclass
class DocNode:
    id: str
    label: str = ""
    summary: str = ""
    text: str = ""
    tokens: int = 0
    children: List["DocNode"] = field(default_factory=list)


_SAFE = re.compile(r"[^A-Za-z0-9_\-]+")


def _key(node_id: str) -> str:
    """Safe for the filesystem AND collision-free: ids that sanitize alike differ in the hash."""
    raw = str(node_id or "")
    stem = _SAFE.sub("_", raw.strip())[:STORAGE_STEM_MAX] or "nodo"
    return "%s_%s" % (stem, hashlib.blake2b(raw.encode("utf-8", "replace"), digest_size=4).hexdigest())


def _walk(nodes: List[DocNode]) -> Iterator[DocNode]:
    stack = list(nodes)[::-1]
    while stack:
        n = stack.pop()
        yield n
        if n.children:
            stack.extend(n.children[::-1])


def _risolvi_budget_vista(budget_tokens, client):
    """parametro esplicito > client.working_budget(). Nessun default universale:
    senza sorgente valida ValueError non fattibile dichiarato, mai 1200 inventato."""
    if budget_tokens is not None:
        if isinstance(budget_tokens, bool) or not isinstance(budget_tokens, int) or budget_tokens <= 0:
            raise ValueError("budget vista non valido da parametro budget_tokens=: %r "
                             "(serve un int > 0)" % (budget_tokens,))
        return budget_tokens, "parametro"
    fn = getattr(client, "working_budget", None) if client is not None else None
    if callable(fn):
        try:
            wb = fn()
        except Exception as exc:
            raise ValueError("budget vista non risolto: client.working_budget() ha "
                             "sollevato %s: %s" % (type(exc).__name__, exc)) from exc
        if isinstance(wb, bool) or not isinstance(wb, int) or wb <= 0:
            raise ValueError("budget vista non valido da client.working_budget(): %r "
                             "(serve un int > 0)" % (wb,))
        return wb, "client.working_budget()"
    raise ValueError("budget vista non fattibile: nessun default universale hardware. "
                     "Passa budget_tokens= oppure client= con working_budget() calibrato")


class DocTree:
    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self.base = Path(base_dir) if base_dir else Path.home() / ".cache" / "bocconcini" / "workspace"
        self.base.mkdir(parents=True, exist_ok=True)
        self._idx_cache: Dict[str, Any] = {}

    def _dir(self, session: str) -> Path:
        return self.base / _key(session)

    def _diary(self, action: str, session: str, detail: str) -> None:
        try:
            f = self.base / "diario.json"
            rows = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
            if not isinstance(rows, list):
                rows = []
            rows.append({"at": time.time(), "action": action, "session": session,
                         "detail": detail[:STORAGE_DETTAGLIO_MAX]})
            tmp = f.with_name(f.name + ".tmp")
            kept = rows[-STORAGE_DIARIO_RIGHE:]
            tmp.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp), str(f))
            # Evidenza additiva (punto 07s): tagli di diario dichiarati, non silenti.
            ultimo_storage["diario"] = {
                "righe_totali": len(rows), "righe_tenute": len(kept),
                "righe_omesse": len(rows) - len(kept),
                "dettaglio_tagliato_char": max(0, len(detail) - STORAGE_DETTAGLIO_MAX),
                "righe_max": STORAGE_DIARIO_RIGHE, "dettaglio_max_char": STORAGE_DETTAGLIO_MAX}
        except Exception:
            pass

    def _backup(self, d: Path) -> Optional[Path]:
        """Move the WHOLE previous version away; the caller puts the new one in its place."""
        if not (d / "index.json").exists():
            shutil.rmtree(d, ignore_errors=True)
            return None
        bdir = self.base / "_backup"
        bdir.mkdir(parents=True, exist_ok=True)
        stem = "%s_%d" % (d.name, int(time.time()))
        dest, i = bdir / stem, 0
        while dest.exists():
            i += 1
            dest = bdir / ("%s_%d" % (stem, i))
        shutil.move(str(d), str(dest))
        old = sorted(bdir.iterdir(), key=lambda q: q.stat().st_mtime)
        rimossi = old[:-STORAGE_MAX_BACKUPS]
        for q in rimossi:
            shutil.rmtree(q, ignore_errors=True)
        # Evidenza additiva (punto 07s): rotazione backup dichiarata.
        ultimo_storage["backup"] = {
            "backup_totali": len(old), "backup_tenuti": len(old) - len(rimossi),
            "backup_rimossi": len(rimossi), "backup_max": STORAGE_MAX_BACKUPS}
        return dest

    @staticmethod
    def _plain(n: DocNode) -> Dict[str, Any]:
        d = {"id": str(n.id), "key": _key(n.id), "label": n.label,
             "summary": n.summary, "tokens": int(n.tokens or 0), "chars": len(n.text or "")}
        if n.children:
            d["children"] = [DocTree._plain(c) for c in n.children]
        return d

    def save(self, session: str, roots: List[DocNode], meta: str = "") -> Dict[str, Any]:
        nodes = list(_walk(roots))
        seen = set()
        for n in nodes:
            k = str(n.id)
            if k in seen:
                raise TreeError("duplicate node id %r: two branches would overwrite each other" % k)
            seen.add(k)
        d = self._dir(session)
        stage = d.with_name(d.name + ".new")
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True, exist_ok=True)
        mode = "zip" if len(nodes) > STORAGE_ZIP_SOGLIA_NODI else "singoli"
        try:
            if mode == "zip":
                with zipfile.ZipFile(stage / "chunks.zip", "w", compression=zipfile.ZIP_DEFLATED) as z:
                    for n in nodes:
                        z.writestr(_key(n.id) + ".txt", n.text or "")
                with zipfile.ZipFile(stage / "chunks.zip", "r") as z:
                    have = set(z.namelist())
                    for n in nodes:
                        nm = _key(n.id) + ".txt"
                        if nm not in have:
                            raise TreeError("branch %r was not written" % n.id)
                        z.read(nm)
            else:
                (stage / "chunks").mkdir(exist_ok=True)
                for n in nodes:
                    (stage / "chunks" / (_key(n.id) + ".txt")).write_text(n.text or "", encoding="utf-8")
                for n in nodes:
                    (stage / "chunks" / (_key(n.id) + ".txt")).read_text(encoding="utf-8")
            idx = {"meta": meta, "mode": mode, "nodes": [self._plain(n) for n in roots]}
            (stage / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
        except UnicodeError as exc:
            shutil.rmtree(stage, ignore_errors=True)
            raise TreeError("branch text contains unencodable characters (isolated surrogates?): %s" % exc) from exc
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        bk = self._backup(d)     # the old tree survives until the new one is complete and verified
        try:
            shutil.move(str(stage), str(d))
        except Exception:
            if bk is not None:
                shutil.move(str(bk), str(d))    # put the old tree back: never leave the session empty
            raise
        self._idx_cache.pop(str(d), None)
        self.index(session)
        self._diary("save", session, "%d nodi, mode %s" % (len(nodes), mode))
        # Evidenza additiva (punto 07s): soglia zip politica dichiarata, nodi
        # reali contati; 101 nodi -> zip, 100 -> singoli (decisione invariata).
        return {"nodes": len(nodes), "mode": mode, "dir": str(d),
                "soglia_zip_nodi": STORAGE_ZIP_SOGLIA_NODI,
                "nodi_oltre_soglia_zip": max(0, len(nodes) - STORAGE_ZIP_SOGLIA_NODI)}

    def index(self, session: str) -> Dict[str, Any]:
        d = self._dir(session)
        p = d / "index.json"
        if not p.exists():
            raise TreeError("no tree saved for session %r" % session)
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        hit = self._idx_cache.get(str(d))
        if hit and hit[0] == sig:
            return hit[1]
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise TreeError("index unreadable for %r: %s" % (session, exc)) from exc
        self._idx_cache[str(d)] = (sig, data)
        return data

    def keys(self, session: str) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        stack = list(self.index(session).get("nodes") or [])
        while stack:
            n = stack.pop()
            out[str(n["id"])] = n
            stack.extend(n.get("children") or [])
        return out

    def load(self, session: str, node_id: str) -> str:
        """The verbatim text of a branch. Raises if it cannot be read: an empty
        branch returns "", a missing one raises. The model must never be handed
        an empty string in place of a failure."""
        info = self.keys(session).get(str(node_id))
        if info is None:
            raise TreeError("branch %r is not in the tree of session %r" % (node_id, session))
        d = self._dir(session)
        name = info["key"] + ".txt"
        try:
            if self.index(session).get("mode") == "zip":
                with zipfile.ZipFile(d / "chunks.zip", "r") as z:
                    return z.read(name).decode("utf-8", "replace")
            return (d / "chunks" / name).read_text(encoding="utf-8")
        except Exception as exc:
            raise TreeError("branch %r exists in the index but cannot be read: %s" % (node_id, exc)) from exc

    @staticmethod
    def _find(nodes: List[Dict[str, Any]], wanted: str,
              trail: List[str]) -> Tuple[Optional[Dict[str, Any]], List[str]]:
        """Locate a node and return the FULL breadcrumb, ancestors included."""
        for n in nodes:
            here = trail + [str(n.get("label") or n["id"])]
            if str(n["id"]) == wanted:
                return n, here
            got, gp = DocTree._find(n.get("children") or [], wanted, here)
            if got is not None:
                return got, gp
        return None, []

    def vista(self, session: str, node_id: Optional[str] = None, budget_tokens: Optional[int] = None,
              client: Any = None, chars_per_token: float = _cpt("text"), offset: int = 0) -> Dict[str, Any]:
        """ONE level of the tree, sized to fit the prompt budget. Python informs.

        Shows the children of ``node_id`` (the roots when None) with their labels.
        What does not fit is COUNTED and declared, never silently dropped, and
        ``next_offset`` lets the model ask for the following page.

        Budget: nessun default universale hardware. ``budget_tokens=``
        esplicito validato ("parametro") > ``client.working_budget()``;
        senza sorgente valida ValueError non fattibile dichiarato.
        Evidenza additiva: budget_tokens/chars_per_token usati,
        sorgente_budget/sorgente_cpt, righe_tagliate.
        """
        budget_tokens, sorgente_budget = _risolvi_budget_vista(budget_tokens, client)
        roots = self.index(session).get("nodes") or []
        path: List[str] = []
        level = roots
        if node_id is not None:
            found, path = self._find(roots, str(node_id), [])
            if found is None:
                raise TreeError("branch %r is not in the tree of session %r" % (node_id, session))
            level = found.get("children") or []
        cap = int(budget_tokens * max(1.0, float(chars_per_token)))
        head = "Percorso: " + (" > ".join(path) if path else "(radice)")
        used = len(head) + 1
        j = min(max(0, int(offset)), max(0, len(level) - 1))
        cap = max(cap, used + (len(_riga_min(level[j], 0)) + 1 if level else 0))
        rows: List[str] = []
        i = min(max(0, int(offset)), len(level))
        first = i
        ridotto = False
        righe_tagliate = 0
        while i < len(level):
            n = level[i]
            row = "- id=%s | %s" % (n["id"], n.get("label") or "")
            if n.get("summary"):
                row += " | " + n["summary"]
            row += " | %d token%s" % (int(n.get("tokens") or 0), ", ha figli" if n.get("children") else "")
            if ridotto:
                row = _riga_min(n, cap - used - 1)
                if used + len(row) + 1 > cap:
                    break
                righe_tagliate += 1
            elif used + len(row) + 1 > cap:
                if i > first:
                    break
                row = _riga_min(n, cap - used - 1)
                ridotto = True
                righe_tagliate += 1
            rows.append(row)
            used += len(row) + 1
            i += 1
        left = len(level) - i
        if left:
            rows.append("[%d rami di questo livello non mostrati: offset=%d per la pagina successiva]" % (left, i))
        return {"text": head + "\n" + "\n".join(rows), "shown": len(rows) - (1 if left else 0),
                "omitted": left, "level_size": len(level), "next_offset": i if left else None,
                "path": list(path),
                "budget_tokens": int(budget_tokens), "chars_per_token": float(chars_per_token),
                "sorgente_budget": sorgente_budget,
                "sorgente_cpt": "default_dichiarato" if chars_per_token == _cpt("text") else "chiamante",
                "righe_tagliate": righe_tagliate}


_STOP_ETICHETTA = frozenset("""anche allora altro alcuni alcune ancora appena avere circa come contro cosa
della delle dello degli dopo dove essere fatto hanno molto nulla ogni para pelo pela perche quando
quale quali quello questo questa queste questi quelli sono stato sulla sulle sullo suoi their there
these those things through thus were what when where which while will with would""".split())


def _riga_min(n, spazio):
    base = "- id=%s" % n["id"]
    tail = " | %d token%s" % (int(n.get("tokens") or 0), ", ha figli" if n.get("children") else "")
    lab = str(n.get("label") or "")[:VISTA_RIGA_LABEL_MIN]
    room = spazio - len(base) - len(tail) - VISTA_RISERVATO_CHAR
    if room < VISTA_LABEL_UTILE_MIN or not lab:
        return base + tail + " [indice ridotto]"
    return base + " | " + lab[:room] + tail + " [indice ridotto]"


_PAROLA_ETICHETTA = re.compile("[A-Za-zÀ-ÿ]{%d,}" % ETICHETTA_PAROLA_MIN_LETTERE)


def etichetta(text: str, name: str = "", max_len: int = ETICHETTA_SUMMARY_MAX) -> Dict[str, str]:
    """What Python can state about a branch WITHOUT inventing anything.

    Code: the top-level def/class names (ast). Prose: first line, the numbers it
    contains, and its most frequent content words. No model call, no guessing.

    I tetti ETICHETTA_* sono politica dichiarata, non misura. Cio' che non
    entra e' contato in ``ultima_etichetta`` (nomi_omessi, numeri_omessi,
    termini_omessi, label_tagliata_char, summary_tagliata_char, max_len e
    sorgente): omesso dichiarato != assente, il testo integrale resta su disco.
    Per il codice i termini frequenti non sono mostrati: tutti contati omessi.
    """
    ev = {"nomi_omessi": 0, "numeri_omessi": 0, "termini_omessi": 0,
          "label_tagliata_char": 0, "summary_tagliata_char": 0,
          "max_len": int(max_len),
          "sorgente_max_len": "default_dichiarato" if max_len == ETICHETTA_SUMMARY_MAX else "chiamante"}
    s = (text or "").strip()
    if not s:
        ultima_etichetta.clear()
        ultima_etichetta.update(ev)
        return {"label": "(vuoto)", "summary": ""}
    label = ""
    is_code = False
    if (name or "").lower().endswith((".py", ".pyi", ".pyw")):
        try:
            body = ast.parse(s).body
            names = [n.name for n in body
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
            if names:
                shown = names[:ETICHETTA_NOMI_CODICE]
                ev["nomi_omessi"] = len(names) - len(shown)
                label = "def/class: " + ", ".join(shown)
                is_code = True
        except SyntaxError:
            pass
    if not label:
        for ln in s.split("\n"):
            t = ln.strip().lstrip("#").strip()
            if t:
                label = t
                break
    all_nums = list(dict.fromkeys(re.findall(r"\b\d[\d.,/\-]{1,20}\b", s)))
    nums = all_nums[:ETICHETTA_NUMERI]
    ev["numeri_omessi"] = len(all_nums) - len(nums)
    freq: Dict[str, int] = {}
    for w in _PAROLA_ETICHETTA.findall(s.lower()):
        if w not in _STOP_ETICHETTA:
            freq[w] = freq.get(w, 0) + 1
    top = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:ETICHETTA_TERMINI]
    ev["termini_omessi"] = len(freq) - (0 if is_code else len(top))
    parts = []
    if nums:
        parts.append("numeri: " + ", ".join(nums))
    if top and not is_code:
        parts.append("termini: " + ", ".join(w for w, _ in top))
    full_summary = "; ".join(parts)
    summary = full_summary[:max_len]
    ev["summary_tagliata_char"] = len(full_summary) - len(summary)
    ev["label_tagliata_char"] = max(0, len(label) - ETICHETTA_LABEL_MAX)
    ultima_etichetta.clear()
    ultima_etichetta.update(ev)
    return {"label": label[:ETICHETTA_LABEL_MAX], "summary": summary}

_LEGGI = {"type": "function", "function": {
    "name": "leggi_nodo",
    "description": ("Read one branch of the document tree. The text is on disk: only what you "
                    "ask for enters your context. Older branches may be removed to make room, "
                    "and you can read them again."),
    "parameters": {"type": "object", "properties": {
        "id": {"type": "string", "description": "the branch id shown in the index"}, "offset": {"type": "integer", "description": "character offset of the next page (0=start)"}},
        "required": ["id"]}}}

_REGOLE = (
    "Il documento e' un albero su disco, non nel tuo contesto. Qui sotto vedi UN livello. "
    "Per leggere un ramo chiama leggi_nodo(id). Il tuo contesto e' limitato: i rami letti "
    "piu' vecchi vengono rimossi e sostituiti da un avviso, ma restano su disco e puoi "
    "rileggerli. Quando puoi rispondere, rispondi senza chiamare strumenti. "
    "Non inventare il contenuto di un ramo che non hai letto. "
    "Le etichette e i numeri nell'indice sono INDIZI, non il documento: non citare un ramo "
    "come fonte se non lo hai letto con leggi_nodo. Per un fatto del documento devi prima leggere. "
    "L'indice mostra solo una pagina: se un nome non appare, usa cerca_nodo(query) per trovarlo.")


def _msg_tokens(msgs: List[Dict[str, Any]], cpt: float, per_msg: float = 8.0) -> int:
    return int(sum(len(str(m.get("content") or "")) for m in msgs) / cpt + per_msg * len(msgs))


def _client_prompt_tokens(client: Any, msgs: List[Dict[str, Any]], tools_tokens: int = 0,
                          cpt: float = 3.2, per_msg: float = 8.0) -> int:
    """Conta i token del prompt con QUALSIASI client.

    LlamaCppClient ha il conteggio esatto (_prompt_tokens, con tokenizer del
    server + overhead appreso). Un client generico con solo chat_full() non
    ce l'ha: in quel caso si usa la stima pessimistica _msg_tokens() + i token
    degli strumenti. La stima sovra-conta, quindi il budget resta prudente
    e non si rischia di mandare un prompt troppo grande: si perde precisione,
    mai informazione.
    """
    fn = getattr(client, "_prompt_tokens", None)
    if callable(fn):
        try:
            return int(fn(msgs, tools_tokens))
        except Exception:
            pass
    return int(_msg_tokens(msgs, cpt, per_msg) + (tools_tokens or 0))


def _evict(msgs: List[Dict[str, Any]], budget: int, cpt: float, per_msg: float = 8.0, question: str = "", cost=None) -> int:
    """Replace OLDER branch contents with a declared stub. Reversible: the text is
    on disk. The NEWEST branch is never removed -- the model just asked for it.

    EVICT_PREVIEW_MAX / EVICT_PAROLA_MIN / EVICT_STOPWORDS (punto 07s) sono
    politica dichiarata, non misura. Evidenza additiva in ``ultimo_evict``
    (attributo modulo): stub creati e preview tagliate contate; naviga la
    accumula anche in meta["evict_evidenza"]. Decisioni invariate.
    """
    ev = {"stub_creati": 0, "stub_rami": 0, "stub_generici": 0,
          "ragionamenti_archiviati": 0, "preview_tagliate": 0, "preview_tagliate_char": 0,
          "preview_max_char": EVICT_PREVIEW_MAX, "parola_min": EVICT_PAROLA_MIN}
    ultimo_evict.clear()
    ultimo_evict.update(ev)
    last_ai = max((i for i, m in enumerate(msgs) if m.get("role") == "assistant"), default=-1)
    fresh = {i for i, m in enumerate(msgs) if m.get("role") == "tool" and i > last_ai}
    removed = 0
    while (cost(msgs) if cost is not None else _msg_tokens(msgs, cpt, per_msg)) > budget:
        target = None
        for i, m in enumerate(msgs):
            if i not in fresh and m.get("role") == "tool" and not m.get("_stub"):
                target = i
                break
        if target is None:
            break
        nid = msgs[target].get("_node") or ""
        if nid:
            old = str(msgs[target].get("content") or "")
            msgs[target]["_original_content"] = old
            if question:
                # Filtro parole ad alta frequenza (EVICT_STOPWORDS, politica di
                # lingua dichiarata) per evitare falsi positivi che gonfiano lo stub
                words = {w.lower() for w in _EVICT_PAROLA.findall(question) if w.lower() not in EVICT_STOPWORDS}
                # Complete units only: sentence ends or line breaks, never inside
                # a sentence or a code line, where a cut splits one fact in two.
                units = [u.strip() for u in re.split(r"(?<=[.!?])\s+|\n", old) if u.strip()]
                # Whole-word matching: intersect word sets, not substrings
                unit_words = [set(_EVICT_PAROLA.findall(u.lower())) for u in units]
                hit = [bool(words & uw) for uw in unit_words]
                skeleton = ("[branch %s evicted from context. Text stays on disk; "
                            "ask leggi_nodo for %s again]" % (nid, nid))
                msgs[target]["content"] = skeleton
                # Spare capacity from the measured cognitive window, not a fixed
                # ceiling: a bigger model or a faster machine keeps more context.
                matched_units = [u for u, h in zip(units, hit) if h]
                unmatched_count = sum(1 for h in hit if not h)
                
                facts_str = str(msgs[target].get("_facts") or "")
                relevant_parts = []
                if facts_str:
                    relevant_parts.append("FACTS: " + facts_str)
                if matched_units:
                    relevant_parts.append("RELEVANT: " + " ".join(matched_units))
                
                relevant = " | ".join(relevant_parts) if relevant_parts else "(no relevant content matched)"
                other_info = ""
                if unmatched_count > 0:
                    other_info = " | OTHER: %d sentences not shown; call leggi_nodo(%s) to re-read" % (unmatched_count, nid)
                
                keep = (" " + relevant + other_info + ".") if (relevant_parts or other_info) else ""
                msgs[target]["content"] = ("[branch %s evicted from context.%s Text stays on disk; "
                                           "ask leggi_nodo for %s again]" % (nid, keep, nid))
            else:
                preview = old[:EVICT_PREVIEW_MAX].replace("\n", " ").strip()
                preview_info = f" Preview: {preview}{'...' if len(old) > EVICT_PREVIEW_MAX else ''}." if preview else ""
                if len(old) > EVICT_PREVIEW_MAX:
                    ev["preview_tagliate"] += 1
                    ev["preview_tagliate_char"] += len(old) - EVICT_PREVIEW_MAX
                msgs[target]["content"] = ("[branch %s evicted from context.%s Text stays on disk; "
                                           "ask leggi_nodo for %s again]" % (nid, preview_info, nid))
            ev["stub_rami"] += 1
        else:
            msgs[target]["content"] = "[esito precedente rimosso per fare spazio; usa cerca_nodo o leggi_nodo se ti serve]"
            ev["stub_generici"] += 1
        msgs[target]["_stub"] = True
        removed += 1
        ev["stub_creati"] += 1
    
    # Second pass: if still over budget, compress older assistant reasoning
    while (cost(msgs) if cost is not None else _msg_tokens(msgs, cpt, per_msg)) > budget:
        # Find the last assistant message to keep it intact
        last_ai = max((i for i, m in enumerate(msgs) if m.get("role") == "assistant"), default=-1)
        target_ai = None
        for i, m in enumerate(msgs):
            if i < last_ai and m.get("role") == "assistant" and not m.get("_archived") and m.get("content"):
                target_ai = i
                break
        
        if target_ai is None:
            break  # Nothing left to compress
            
        original_content = msgs[target_ai].get("content", "")
        original_len = len(original_content)
        msgs[target_ai]["_archived_content"] = original_content
        msgs[target_ai]["content"] = f"[previous reasoning archived; {original_len} chars processed]"
        msgs[target_ai]["_archived"] = True
        removed += 1
        ev["ragionamenti_archiviati"] += 1

    ultimo_evict.update(ev)
    return removed


def _level_ids(tree: "DocTree", session: str, node_id: Optional[str] = None) -> List[str]:
    if node_id is None:
        return [str(n["id"]) for n in (tree.index(session).get("nodes") or [])]
    return [str(c["id"]) for c in (tree.keys(session).get(node_id, {}).get("children") or [])]


_CERCA = {"type": "function", "function": {
    "name": "cerca_nodo",
    "description": "Search ids, labels, summaries AND the verbatim text of every branch. Returns full ids. Use it when what you need is not on the visible page.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}

_SFOGLIA = {"type": "function", "function": {
    "name": "sfoglia_pagina",
    "description": "Show the next page of branches at the current level. Use when the index says more branches are available.",
    "parameters": {"type": "object", "properties": {
        "offset": {"type": "integer", "description": "the offset value from the index message"}},
    "required": ["offset"]}}}



_LEGGI_RAMO = {"type": "function", "function": {
    "name": "leggi_ramo",
    "description": "Read the full content of a branch that was spilled to disk. Use when you see '[content on disk: id=...]' in a message.",
    "parameters": {"type": "object", "properties": {
        "id": {"type": "string", "description": "the branch id from the placeholder message"},
        "offset": {"type": "integer", "description": "character offset to start reading from (default 0)"},
        "limit": {"type": "integer", "description": "max characters to read (default: calculated from available budget)"}},
        "required": ["id"]}}}

def _cerca(tree: "DocTree", session: str, query: str, limit=None) -> Tuple[str, List[str]]:
    """Matrioska-aware fuzzy search.

    Search ids, labels, summaries and verbatim leaf text. The model paraphrases:
    do not require an exact phrase. Prefer leaves over containers, because opening
    a container only burns a navigation step.

    I punteggi/preview CERCA_* (punto 07s) sono politica dichiarata, non
    misura; il default limit=CERCA_LIMIT_DEFAULT (8) e' dichiarato (naviga
    passa NAVIGA_RICERCA_LIMIT). Evidenza additiva in ``ultimo_cerca``
    (attributo modulo, come ultimo_fatti): query, limit usato e sorgente,
    candidati totali/mostrati/omessi, punteggi grezzi dei mostrati.
    Decisioni e ordinamento identici al default storico.
    """
    _src_limit = "default_dichiarato" if limit is None else "parametro"
    if limit is None:
        limit = CERCA_LIMIT_DEFAULT
    ev = {"query": query, "limit": int(limit), "limit_usato": max(1, int(limit)),
          "sorgente_limit": _src_limit,
          "candidati_totali": 0, "candidati_dopo_taglio_punteggio": 0,
          "mostrati": 0, "omessi": 0, "punteggi_grezzi": [], "preview_tagliate": 0}
    ultimo_cerca.clear()
    ultimo_cerca.update(ev)
    q = (query or "").strip().lower()
    if not q:
        return "[empty query]", []

    def norm(s: str) -> str:
        return re.sub(r"[\W_]+", "", (s or "").lower())

    stop = {
        "qual", "quale", "quali", "what", "which", "the", "and", "for",
        "with", "from", "this", "that", "della", "delle", "dello", "degli",
        "del", "dei", "gli", "una", "uno", "per", "con", "che", "non",
        "sono", "nel", "nella", "nelle", "negli", "alla", "allo", "agli",
    }

    raw_words = re.findall(r"[a-z0-9à-ù]{3,}", q)
    words: List[str] = []
    for w in raw_words:
        if w in stop:
            continue
        if w not in words:
            words.append(w)
    if not words and q:
        words = [q]

    nq = norm(q)
    keys = tree.keys(session)
    candidates = []

    for k in sorted(keys):
        node = keys[k]
        is_container = bool(node.get("children"))
        meta = " ".join([
            str(k),
            str(node.get("label", "")),
            str(node.get("summary", "")),
        ])
        text = ""
        if not is_container:
            try:
                text = tree.load(session, k)
            except TreeError:
                continue

        hay = meta + "\n" + text
        low = hay.lower()
        nh = norm(hay)
        score = 0
        matched: List[str] = []

        if q and q in low:
            score += CERCA_PUNTEGGIO_FRASE
        if nq and len(nq) >= 3 and nq in nh:
            score += CERCA_PUNTEGGIO_NORMALIZZATA

        for w in words:
            c = low.count(w)
            if c:
                score += min(c, CERCA_OCCORRENZE_MAX) * (CERCA_PESO_FOGLIA if not is_container else CERCA_PESO_CONTENITORE)
                matched.append(w)

        if score <= 0:
            continue

        # Prefer actual text leaves over macro containers.
        if not is_container:
            score += CERCA_BONUS_FOGLIA

        preview = str(node.get("summary") or node.get("label") or "")
        pos = -1
        low_text = text.lower()
        for w in matched or words:
            pos = low_text.find(w)
            if pos >= 0:
                break
        if pos >= 0:
            a, b = max(0, pos - CERCA_PREVIEW_PRIMA), min(len(text), pos + CERCA_PREVIEW_DOPO)
            preview = " ".join(text[a:b].split())

        candidates.append((score, 1 if is_container else 0, k, preview, is_container))

    candidates.sort(key=lambda x: (-x[0], x[1], x[2]))
    ev["candidati_totali"] = len(candidates)
    # Cut at the largest consecutive score drop: the boundary comes from
    # this query score distribution, not from a fixed threshold.
    _s = [c[0] for c in candidates]
    _d = [a - b for a, b in zip(_s, _s[1:])]
    if _d and max(_d) > 0:
        candidates = candidates[:_d.index(max(_d)) + 1]
    ev["candidati_dopo_taglio_punteggio"] = len(candidates)
    picked = candidates[:max(1, int(limit))]
    ev["mostrati"] = len(picked)
    ev["omessi"] = ev["candidati_totali"] - len(picked)
    ev["punteggi_grezzi"] = [c[0] for c in picked]
    ultimo_cerca.update(ev)

    if not picked:
        return "[no branch matches %r. Try another word.]" % query, []

    out = ["%d matches, showing %d. Read a LEAF." % (len(candidates), len(picked))]
    ids: List[str] = []
    for score, _cflag, k, preview, is_container in picked:
        tag = "CONTAINER" if is_container else "LEAF"
        if len(preview) > CERCA_PREVIEW_MAX:
            ev["preview_tagliate"] += 1
        out.append("- %s [%s] score=%d | %s" % (k, tag, score, preview[:CERCA_PREVIEW_MAX]))
        ids.append(k)
    ultimo_cerca.update(ev)
    return "\n".join(out), ids



def _parse_text_tool_calls(text: str, tools_available: list) -> list:
    """Parse tool calls from text content. Models may write <tool_call> as text instead of structured calls."""
    if not text:
        return []
    
    calls = []
    # Pattern 1: <function=name>args</function>
    for tool in tools_available:
        fname = tool.get("function", {}).get("name", "")
        if not fname:
            continue
        # Match <function=leggi_nodo>{"id": "sec_1"}</function> or similar
        pattern = rf'<function={re.escape(fname)}>(.*?)</function>'
        for match in re.finditer(pattern, text, re.DOTALL | re.IGNORECASE):
            try:
                args_str = match.group(1).strip()
                if not args_str:
                    continue
                # Try to parse as JSON
                try:
                    args = json.loads(args_str)
                except ValueError:
                    args = {}
                    param_pattern = r'<parameter=([\w\-]+)>\s*(.*?)\s*</parameter>'
                    for pm in re.finditer(param_pattern, args_str, re.DOTALL | re.IGNORECASE):
                        args[pm.group(1)] = pm.group(2).strip()
                    if not args:
                        continue
                calls.append({
                    "id": f"call_{fname}_{len(calls)}",
                    "type": "function",
                    "function": {
                        "name": fname,
                        "arguments": json.dumps(args)
                    }
                })
            except (ValueError, KeyError, TypeError):
                continue
    return calls


def naviga(client: Any, tree: "DocTree", session: str, question: str, *,
           budget_tokens: Optional[int] = None, chars_per_token: float = 3.2,
           max_hops: Optional[int] = None, max_repeats: int = 2, max_tokens: Optional[int] = None,
           temperature: float = TEMPERATURA_NAVIGA, require_read: bool = True, max_calls: Optional[int] = None) -> Dict[str, Any]:
    """The model navigates, Python informs and enforces the budget.

    ``temperature`` default TEMPERATURA_NAVIGA (0.2): politica di qualita'
    dichiarata (punto07p 4.1), non una misura.

    ``max_hops`` reads, then ONE final turn with no tools: the model answers with
    what it has, or says it does not know. An invented id is answered with the
    list of real ones, because a small model deduces ids instead of copying them.
    Eviction is declared and reversible: the text never leaves the disk.

    Le soglie/tetti NAVIGA_* (punto 07r) sono politica dichiarata, non misura:
    evict oltre NAVIGA_SOGLIA_EVICT del cognitivo fino a NAVIGA_EVICT_A; retry
    overflow con caratteri e token separati (non equivalenti); tagli di
    chiamate/nomi/candidati contati in meta. Omesso != assente: il testo
    integrale resta su disco. max_calls e' tenuto grezzo: fuori dall'intervallo
    storico 1..3 e' dichiarato sospetto in meta, mai clampato in silenzio.
    """
    budget = int(budget_tokens or client.working_budget(reserve=0))
    # 5.21: cpt misurato tenuto grezzo (mai tagliato dal parametro ne' da
    # un pavimento 1.0); senza misura vale il valore del chiamante, e un
    # valore non positivo e' dichiarato, non corretto in silenzio.
    _cpt_mis = None
    try:
        _v = float(getattr(client, "_hw", lambda: {})().get("cpt") or 0)
        _cpt_mis = _v if _v > 0 else None
    except Exception:
        _cpt_mis = None
    _cpt_note = ""
    if _cpt_mis is not None:
        cpt = _cpt_mis
    elif float(chars_per_token) > 0:
        cpt = float(chars_per_token)
    else:
        cpt = 3.2
        _cpt_note = ("cpt: misura assente e parametro %s non positivo, "
                     "default dichiarato 3.2" % (chars_per_token,))
    _prof = None
    if max_tokens is None:
        # 2 messaggi = minimo strutturale del percorso (system + domanda).
        _prof = matrioska_profile(client, n_messages=2)
        max_tokens = _prof["answer_tokens"]
    # Punto07m: overhead dal profilo solo se misura valida (finita > 0, bool
    # escluso); assente/invalida = fallback dichiarato (politica, non misura).
    _ovh_src = "fallback_dichiarato"
    try:
        _ovh_raw = client._hw().get("msg_overhead")
        if (isinstance(_ovh_raw, (int, float)) and not isinstance(_ovh_raw, bool)
                and float("-inf") < _ovh_raw < float("inf") and _ovh_raw > 0):
            ovh = float(_ovh_raw)
            _ovh_src = "misurato"
        else:
            ovh = OVERHEAD_MESSAGGIO_FALLBACK
    except Exception:
        ovh = OVERHEAD_MESSAGGIO_FALLBACK
    try:
        cog = int(client._cog_stored() or 0) or None
    except Exception:
        cog = None
    meta: Dict[str, Any] = {"hops": 0, "nodes_read": [], "evicted": 0, "repeats": 0,
                            "branches_cut": [], "unknown_ids": [], "forced_answer": False,
                            "answered_from_index": False, "stopped": "", "budget": budget,
                            "chars_per_token": cpt,
                            "chars_per_token_sorgente": "misura hw grezza" if _cpt_mis is not None else "parametro chiamante/default dichiarato",
                            "politica_output": "cap turno = ref//8, finale = ref//4 (frazioni politica dichiarata, ref = finestra cognitiva o budget); nessun pavimento: residuo reale, <1 = non fattibile dichiarato"}
    meta["overhead_per_messaggio"] = ovh
    meta["overhead_sorgente"] = _ovh_src
    meta["politica_naviga"] = {
        "soglia_evict": NAVIGA_SOGLIA_EVICT, "evict_a": NAVIGA_EVICT_A,
        "retry_risposta_max_char": NAVIGA_RETRY_RISPOSTA_MAX_CHAR,
        "retry_max_tokens": NAVIGA_RETRY_MAX_TOKENS,
        "cerca_nodo_max_turno": NAVIGA_CERCA_NODO_MAX_TURNO,
        "ricerca_limit": NAVIGA_RICERCA_LIMIT, "cache_id": NAVIGA_CACHE_ID,
        "nomi_suggeriti": NAVIGA_NOMI_SUGGERITI,
        "candidati_ambigui": NAVIGA_CANDIDATI_AMBIGUI,
        "max_calls_intervallo_storico": [1, 3],
    }
    if _cpt_note:
        meta.setdefault("degradazioni", []).append(_cpt_note)
    if budget <= 0:
        meta["stopped"] = "non fattibile: working_budget reale %d <= 0, nessuno spazio per il prompt" % budget
        return {"text": "", "meta": meta, "messages": []}
    if _prof is not None and not _prof.get("fattibile", True):
        meta["stopped"] = "non fattibile: " + _prof.get("motivo", "")
        return {"text": "", "meta": meta, "messages": []}
    # 5.22: output dal residuo reale (ref - prompt - overhead*2 messaggi
    # strutturali), cap frazione politica dichiarata in meta. Niente
    # pavimento 200: se il residuo e' < 1 il chiamante dichiara non
    # fattibile e NON chiama il modello con un numero inventato.
    def _eff_max(prompt_tokens: int, is_final: bool) -> int:
        ref = cog if cog else budget
        margin = int(ovh * 2)
        residual = ref - int(prompt_tokens) - margin
        cap = ref // 8 if not is_final else ref // 4
        if max_tokens is not None:
            cap = min(cap, int(max_tokens))
        return min(residual, cap)
    roots = tree.index(session).get("nodes") or []
    focus = None
    if len(roots) == 1 and roots[0].get("children"):
        focus = str(roots[0]["id"])        # bare container: show the useful level immediately
    shown = _level_ids(tree, session, focus)
    _c=sorted(v["chars"] for v in tree.keys(session).values()); rd=int(_c[len(_c)//2]/cpt) if _c else 0; rf=int(len(tree.vista(session, focus, budget_tokens=1, chars_per_token=cpt)["text"])/cpt)+1
    tools_now = [_LEGGI, _CERCA, _SFOGLIA] + ([_LEGGI_RAMO] if getattr(client, "spill", False) else [])
    vista = tree.vista(session, focus, budget_tokens=_budget_vista(budget, cpt, _tools_tokens(client, tools_now), max_tokens, rd, rf), chars_per_token=cpt)
    toks = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", question))
    _nomi_tutti = [k for k in tree.keys(session) if k.rsplit(".", 1)[-1] in toks]
    named = _nomi_tutti[:NAVIGA_NOMI_SUGGERITI]
    meta["nomi_suggeriti_omessi"] = len(_nomi_tutti) - len(named)
    hint = ("\n\nNomi della domanda presenti nell'albero (id completi): " + ", ".join(named)) if named else ""
    msgs: List[Dict[str, Any]] = [
        {"role": "system", "content": _REGOLE + "\n\n" + vista["text"] + hint},
        {"role": "user", "content": question}]
    seen: Dict[str, int] = {}
    answer = ""
    _mc_chiamante = max_calls is not None
    if max_hops is None or max_calls is None:
        _pc = _prof if _prof is not None else matrioska_profile(client, n_messages=2)
        _min_hops = _tree_depth(roots) + max_repeats + 1
        if max_hops is None:
            if _pc.get("max_hops") is None:
                max_hops = _min_hops
                meta.setdefault("degradazioni", []).append(
                    "max_hops: profilo sconosciuto, uso la sola profondita' dell'albero (%d)" % _min_hops)
            else:
                max_hops = max(_pc["max_hops"], _min_hops)
        if max_calls is None:
            if _pc.get("max_calls") is None:
                max_calls = 1
                meta.setdefault("degradazioni", []).append("max_calls: profilo sconosciuto, default dichiarato 1")
            else:
                max_calls = _pc["max_calls"]
    # 5.26: max_calls grezzo, nessun clamp silenzioso 1..3. Fuori intervallo
    # storico: sospetto dichiarato in meta, decisione col valore grezzo.
    max_calls = int(max_calls)
    meta["max_calls"] = max_calls
    meta["max_calls_sorgente"] = "parametro chiamante" if _mc_chiamante else "profilo"
    if not 1 <= max_calls <= 3:
        meta["max_calls_sospetto"] = True
        meta.setdefault("degradazioni", []).append(
            "max_calls=%d fuori intervallo storico 1..3 (sospetto): nessun clamp, "
            "uso il valore grezzo dichiarato%s"
            % (max_calls, "; negativo = 0 chiamate fisiche (semantica slice)" if max_calls < 0 else ""))
    hops = max(0, int(max_hops))
    for turn in range(hops + 1):
        if meta.get("_notice"):
            msgs.append({"role": "user", "content": meta.pop("_notice")})
        final = turn >= hops
        tools_now = None if final else [_LEGGI, _CERCA, _SFOGLIA] + ([_LEGGI_RAMO] if getattr(client, "spill", False) else [])
        tt = _tools_tokens(client, tools_now)
        # 5.23: budget evict reale, nessun pavimento 200 inventato.
        meta["evicted"] += _evict(msgs, budget - max_tokens, cpt, ovh, question, cost=lambda ms: _client_prompt_tokens(client, ms, tt, cpt, ovh))
        meta.setdefault("evict_evidenza", []).append(dict(ultimo_evict))
        try:
            tt = _tools_tokens(client, tools_now)
            pt = _client_prompt_tokens(client, msgs, tt, cpt, ovh)
        except Exception:
            pt = _msg_tokens(msgs, cpt, ovh) + tt
        if pt > budget:
            if meta["hops"] > 0 or meta["nodes_read"]:
                meta["stopped"] = "budget: prompt ~%d > %d (forced answer)" % (pt, budget)
                meta["forced_answer"] = True
                try:
                        eff = _eff_max(pt, True)
                        if eff < 1:
                            raise ValueError("non fattibile: residuo output reale %d < 1 (prompt ~%d, budget %d)" % (eff, pt, budget))
                        if cog and pt > int(cog * NAVIGA_SOGLIA_EVICT):
                            meta.setdefault("evict_cognitivo", []).append({
                                "prompt_tokens": pt, "cognitivo": cog,
                                "soglia": NAVIGA_SOGLIA_EVICT, "evict_a": NAVIGA_EVICT_A,
                                "soglia_token": int(cog * NAVIGA_SOGLIA_EVICT),
                                "target_token": int(cog * NAVIGA_EVICT_A)})
                            meta["evicted"] += _evict(msgs, int(cog * NAVIGA_EVICT_A), cpt, ovh, question,
                                                     cost=lambda ms: _client_prompt_tokens(client, ms, 0, cpt, ovh))
                            meta.setdefault("evict_evidenza", []).append(dict(ultimo_evict))
                        else:
                            meta["evicted"] += _evict(msgs, budget, cpt, ovh, question,
                                                     cost=lambda ms: _client_prompt_tokens(client, ms, 0, cpt, ovh))
                            meta.setdefault("evict_evidenza", []).append(dict(ultimo_evict))
                        r = client.chat_full(messages=msgs, tools=None, temperature=temperature,
                                            max_tokens=eff, continua=False)
                        if getattr(r, "finish_reason", "") == "length":
                            meta["truncated"] = meta.get("truncated", 0) + 1
                        answer = r.text
                except Exception as exc:
                    meta["stopped"] += "; error: %s" % exc
            else:
                meta["stopped"] = "budget: prompt ~%d > %d" % (pt, budget)
            break
        cap = _read_cap(client, msgs, tt, budget, max_tokens if final else 0, max_calls, cpt); meta.setdefault("caps",[]).append(cap)
        if final:
            meta["forced_answer"] = True
        try:
            cs = meta.get("_consecutive_searches", 0)
            if require_read and not meta["nodes_read"] and not final and cs >= 2:
                tc = {"type": "function", "function": {"name": "leggi_nodo"}}
            else:
                tc = "required" if (require_read and not meta["nodes_read"] and not final) else None
            eff = _eff_max(pt, final)
            if eff < 1:
                meta["stopped"] = ("non fattibile: residuo output reale %d < 1 "
                                   "(prompt ~%d, budget %d, max_tokens %s): modello non chiamato"
                                   % (eff, pt, budget, max_tokens))
                break
            if cog and pt > int(cog * NAVIGA_SOGLIA_EVICT):
                meta.setdefault("evict_cognitivo", []).append({
                    "prompt_tokens": pt, "cognitivo": cog,
                    "soglia": NAVIGA_SOGLIA_EVICT, "evict_a": NAVIGA_EVICT_A,
                    "soglia_token": int(cog * NAVIGA_SOGLIA_EVICT),
                    "target_token": int(cog * NAVIGA_EVICT_A)})
                meta["evicted"] += _evict(msgs, int(cog * NAVIGA_EVICT_A), cpt, ovh, question,
                                         cost=lambda ms: _client_prompt_tokens(client, ms, tt, cpt, ovh))
                meta.setdefault("evict_evidenza", []).append(dict(ultimo_evict))
            r = client.chat_full(messages=msgs, tools=tools_now, tool_choice=tc,
                                temperature=temperature, max_tokens=eff, continua=False)
            if getattr(r, "finish_reason", "") == "length":
                meta["truncated"] = meta.get("truncated", 0) + 1
        except Exception as exc:
            err_kind = getattr(exc, "kind", "")
            if err_kind == "cognitive_overflow" and not meta.get("_retry_overflow"):
                meta["_retry_overflow"] = True
                # Tronchiamo l'ultima risposta dell'assistente che ha gonfiato il contesto
                for i in range(len(msgs)-1, -1, -1):
                    if msgs[i].get("role") == "assistant":
                        msgs[i]["content"] = "[RISPOSTA PRECEDENTE TRONCATA PER OVERFLOW. RISCRIVILA IN MODO ESTREMAMENTE CONCISO]"
                        break
                msgs.append({"role": "user", "content": "ERRORE CONTESTO: riscrivi la risposta in massimo %d caratteri, rispondendo solo a: %s" % (NAVIGA_RETRY_RISPOSTA_MAX_CHAR, question)})
                # Caratteri e token non equivalenti: la richiesta al modello e'
                # in caratteri, max_tokens e' il tetto storico separato. La
                # conversione qui sotto e' solo evidenza stimata, col cpt usato.
                meta["retry_overflow"] = {
                    "risposta_max_char": NAVIGA_RETRY_RISPOSTA_MAX_CHAR,
                    "max_tokens": NAVIGA_RETRY_MAX_TOKENS,
                    "token_stimati_da_char": int(NAVIGA_RETRY_RISPOSTA_MAX_CHAR / cpt),
                    "cpt": cpt,
                    "cpt_sorgente": meta["chars_per_token_sorgente"]}
                try:
                    # Secondo giro: payload ridotto artificialmente, gabbia di stima non serve, max_tokens forzato a valore sicuro
                    r = client.chat_full(messages=msgs, tools=None, temperature=temperature, max_tokens=NAVIGA_RETRY_MAX_TOKENS, continua=False)
                    answer = r.text
                    meta["stopped"] = "retried_short"
                except Exception as exc2:
                    meta["stopped"] = "error: %s (retry fallito)" % exc2
                break
            meta["stopped"] = "error: %s" % exc
            break
        if not r.tool_calls:
            # Check if model wrote tool calls as text instead of structured calls
            text_calls = _parse_text_tool_calls(r.text, tools_now or [])
            if text_calls:
                # Model wrote tool calls as text, execute them
                r.tool_calls = text_calls
            else:
                if require_read and not meta["nodes_read"] and not final and not meta.get("nudged"):
                    meta["nudged"] = True
                    msgs.append({"role": "user", "content": "Non hai letto nessun ramo. L'indice non e' il documento: chiama cerca_nodo o leggi_nodo prima di rispondere."})
                    continue
                answer = r.text
                break
        meta["hops"] += 1
        calls = [c for c in r.tool_calls if str(c.get("function", {}).get("name")) == "cerca_nodo"][:NAVIGA_CERCA_NODO_MAX_TURNO] + [c for c in r.tool_calls if str(c.get("function", {}).get("name")) != "cerca_nodo"][:max(0, max_calls)]
        if len(r.tool_calls) > len(calls):
            meta["deferred"] = meta.get("deferred", 0) + len(r.tool_calls) - len(calls)
            meta["_notice"] = ("[%d calls asked, %d honoured; "
                               "ask the rest one per turn.]" % (len(r.tool_calls), len(calls)))
        _n_cerca = sum(1 for c in calls if str(c.get("function", {}).get("name")) == "cerca_nodo")
        meta.setdefault("chiamate_per_turno", []).append({
            "turno": turn, "richieste": len(r.tool_calls), "eseguite": len(calls),
            "cerca_nodo": _n_cerca, "altre": len(calls) - _n_cerca,
            "rimandate": len(r.tool_calls) - len(calls)})
        msgs.append({"role": "assistant", "content": r.text or "", "tool_calls": calls})
        valid = tree.keys(session)
        reads_turn = 0
        for call in calls:
            try:
                args = json.loads(call.get("function", {}).get("arguments") or "{}")
            except ValueError:
                args = {}
            fname = str(call.get("function", {}).get("name") or "")
            if fname == "cerca_nodo":
                q = str(args.get("query") or args.get("id") or "")
                qn = q.strip().lower()
                cache = meta.setdefault("_search_cache", {})
                if qn in cache:
                    body = "[repeat: %s] ids: %s. Read a LEAF." % (q, cache[qn] or "none")
                    _h = []
                else:
                    body, _h = _cerca(tree, session, q, NAVIGA_RICERCA_LIMIT)
                    cache[qn] = ", ".join(_h[:NAVIGA_CACHE_ID])
                meta.setdefault("searches", []).append(q)
                consecutive_searches = meta.get('_consecutive_searches', 0) + 1
                meta['_consecutive_searches'] = consecutive_searches
                msgs.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": body, "_node": ""})
                continue
            if fname == "sfoglia_pagina":
                off = int(args.get("offset") or 0)
                sub = tree.vista(session, focus, budget_tokens=_budget_vista(budget, cpt, _tools_tokens(client, tools_now), max_tokens, rd, rf), chars_per_token=cpt, offset=off)
                meta.setdefault("pages_browsed", []).append(off)
                msgs.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": sub["text"], "_node": ""})
                continue
            if fname == "leggi_ramo":
                branch_id = str(args.get("id") or "")
                if not branch_id:
                    msgs.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": "[branch not available]", "_node": ""})
                    continue
                from .rami import ensure_store, read_branch_page
                ensure_store(client)
                try:
                    cap = int(((cog or budget) - _client_prompt_tokens(client, msgs, _tools_tokens(client, tools_now), cpt, ovh) - max_tokens) * cpt)
                    if cap < 1:
                        msgs.append({"role": "tool", "tool_call_id": call.get("id") or "",
                                     "content": "[ramo %s NON letto: spazio reale %d caratteri < 1, budget esaurito]" % (branch_id, cap),
                                     "_node": ""})
                        continue
                    res = read_branch_page(client._store, branch_id, args, cap)
                    msgs.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": res["content"], "_node": branch_id})
                except Exception as exc:
                    msgs.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": f"[error reading branch: {exc}]", "_node": ""})
                continue
            if fname in ("leggi_nodo",):
                meta['_consecutive_searches'] = 0  # Reset contatore ricerche consecutive

            if fname not in ("", "leggi_nodo"):
                msgs.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": "[strumento sconosciuto: usa leggi_nodo o cerca_nodo]", "_node": ""})
                continue
            nid = str(args.get("id") or ""); o = max(0, int((re.findall(r"\d+", str(args.get("offset") or 0)) or ["0"])[0]))
            nf = ""
            if not nid:
                meta["empty_ids"] = meta.get("empty_ids", 0) + 1
                sug = ", ".join(named or shown) or "(nessuno)"
                msgs.append({"role": "tool", "tool_call_id": call.get("id") or "",
                             "content": "[id vuoto: chiama leggi_nodo con l'id completo di un ramo, es. %s]" % sug,
                             "_node": ""})
                continue
            if nid not in valid:
                bare = nid.rsplit(".", 1)[-1]
                cand = [k for k in valid if k.rsplit(".", 1)[-1] == bare]
                if len(cand) == 1:
                    meta.setdefault("resolved_names", []).append("%s -> %s" % (nid, cand[0]))
                    nid = cand[0]
                elif len(cand) > 1:
                    meta.setdefault("ambiguous", []).append(nid)
                    meta["candidati_ambigui_omessi"] = meta.get("candidati_ambigui_omessi", 0) + max(0, len(cand) - NAVIGA_CANDIDATI_AMBIGUI)
                    msgs.append({"role": "tool", "tool_call_id": call.get("id") or "",
                                 "content": "[nome ambiguo: usa l'id completo, uno di questi: %s]"
                                            % ", ".join(cand[:NAVIGA_CANDIDATI_AMBIGUI]), "_node": nid})
                    continue
            if nid not in valid:
                meta["unknown_ids"].append(nid)
                body = ("[il ramo %r NON ESISTE. Non inventare id: copia uno di questi, che sono "
                        "quelli elencati: %s]" % (nid, ", ".join(shown) or "(nessuno)"))
            elif seen.get((nid, o), 0) >= max_repeats and any((m.get("_node"), m.get("_off", 0))==(nid, o) and not m.get("_stub") for m in msgs):
                meta["repeats"] += 1
                body = ("[hai gia' letto il ramo %s %d volte: non te lo rimando. Usa quello che "
                        "hai, o chiedi un altro ramo.]" % (nid, seen.get((nid, o), 0)))
            elif cap < 1:
                meta["deferred"] = meta.get("deferred", 0) + 1
                body = ("[branch %s NOT read: spazio reale %d caratteri < 1, budget esaurito. "
                        "Ask for it again on the next turn.]" % (nid, cap))
            elif reads_turn and _msg_tokens(msgs, cpt, ovh) + int(min(cap, int(valid.get(nid, {}).get("chars") or cap)) / cpt) + ovh > budget - max_tokens:
                meta["deferred"] = meta.get("deferred", 0) + 1
                body = ("[branch %s NOT read: this turn already carries %d branch(es). "
                        "Ask for it again on the next turn.]" % (nid, reads_turn))
            else:
                reads_turn += 1
                try:
                    full = tree.load(session, nid)
                    meta["nodes_read"].append(nid)
                    seen[(nid, o)] = seen.get((nid, o), 0) + 1
                    body = full
                    nf = ", ".join("%s:%s" % (f["tipo"], f["valore"]) for f in trova_fatti(full))
                    if len(body) > cap:
                        body = full[o:o+cap] + (chr(10)+'[%d/%d chars; next leggi_nodo(id=%s, offset=%d)]' % (o+cap, len(full), nid, o+cap))
                        if o+cap >= len(full): body = full[o:] + (chr(10)+'[end of branch %s: %d chars]' % (nid, len(full)))
                        meta["branches_cut"].append(nid)
                    kids = valid.get(nid, {}).get("children")
                    if kids:
                        shown = [str(c["id"]) for c in kids]; focus = nid
                        sub = tree.vista(session, nid, budget_tokens=_budget_vista(budget, cpt, _tools_tokens(client, tools_now), max_tokens, rd, rf),
                                         chars_per_token=cpt)
                        body += ("\n\n[questo ramo e' un contenitore: chiama leggi_nodo con UNO "
                                 "di questi id]\n" + sub["text"])
                    elif not full.strip():
                        body = "[il ramo %s non contiene testo]" % nid
                except TreeError as exc:
                    body = "[ramo non leggibile: %s]" % exc
                    meta.setdefault("unreadable", []).append(nid)
            msgs.append({"role": "tool", "tool_call_id": call.get("id") or "",
                         "content": body, "_node": nid, "_off": o, "_facts": nf})
    if answer and not meta["nodes_read"]:
        meta["answered_from_index"] = True
    if not answer and not meta["stopped"]:
        meta["stopped"] = "no_answer"
    tt = _tools_tokens(client, tools_now)
    meta["evicted"] += _evict(msgs, budget, cpt, ovh, question, cost=lambda ms: _client_prompt_tokens(client, ms, tt, cpt, ovh))
    meta.setdefault("evict_evidenza", []).append(dict(ultimo_evict))
    return {"text": answer, "meta": meta, "messages": msgs}

_DEFNODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _span(n: ast.AST) -> Tuple[int, int]:
    starts = [n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])]
    return min(starts), int(getattr(n, "end_lineno", n.lineno))


def _sig(n: ast.AST) -> str:
    if isinstance(n, ast.ClassDef):
        return "class " + n.name
    a = n.args
    names = [x.arg for x in list(getattr(a, "posonlyargs", [])) + list(a.args)]
    if a.vararg:
        names.append("*" + a.vararg.arg)
    if a.kwarg:
        names.append("**" + a.kwarg.arg)
    kw = "async def " if isinstance(n, ast.AsyncFunctionDef) else "def "
    return kw + n.name + "(" + ", ".join(names) + ")"


def _calls(n: ast.AST) -> List[str]:
    out: List[str] = []
    for x in ast.walk(n):
        if isinstance(x, ast.Call):
            f = x.func
            nm = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if nm and nm not in out:
                out.append(nm)
    return out


def _nodo(lines: List[str], lo: int, hi: int, body: List[Any], ident: str,
          label: str, ast_node: Any, count: Callable[[str], int]) -> DocNode:
    """Partition by line range: the parent keeps every line no child covers.
    Lossless by construction -- each line belongs to exactly one node."""
    # Lossless: each line in [lo, hi] lands in exactly one node.
    # Spans are computed from the actual text of children, not AST end_lineno,
    # so trailing blank lines are never silently swallowed.
    spans = sorted((_span(n), n) for n in body if isinstance(n, _DEFNODES))
    kids = [_nodo(lines, a, b, getattr(n, "body", []), ident + "." + n.name + ":L" + str(n.lineno),
                  _sig(n), n, count) for (a, b), n in spans]
    # Approccio più robusto: ogni figlio occupa esattamente le righe che contiene il suo testo
    covered_real: set = set()
    for k in kids:
        if k._span_real:
            covered_real.update(k._span_real)
    own_lines = [lines[i - 1] for i in range(lo, hi + 1) if i not in covered_real]
    own = "\n".join(own_lines)
    doc = (ast.get_docstring(ast_node) or "") if ast_node is not None else ""
    doc_first = doc.strip().split("\n")[0] if doc.strip() else ""
    parts = []
    if doc_first:
        parts.append(doc_first[:CODICE_LABEL_MAX])
        ultimo_albero_codice["docstring_tagliate_char"] += max(0, len(doc_first) - CODICE_LABEL_MAX)
    calls = _calls(ast_node) if ast_node is not None else []
    if calls:
        parts.append("chiama: " + ", ".join(calls))
    full_summary = "; ".join(parts)
    node = DocNode(id=ident, label=label[:CODICE_LABEL_MAX], summary=full_summary[:CODICE_SUMMARY_MAX],
                   text=own, tokens=count(own), children=kids)
    ultimo_albero_codice["label_tagliate_char"] += max(0, len(label) - CODICE_LABEL_MAX)
    ultimo_albero_codice["summary_tagliate_char"] += len(full_summary) - len(node.summary)
    node._doc = doc_first[:CODICE_LABEL_MAX]
    node._span_real = list(range(lo, hi + 1))
    node._raw_calls = calls
    return node


def albero_codice(path: Any, counter: Optional[Callable[[str], int]] = None) -> List[DocNode]:
    """Build a tree from Python source with ast. NOTHING is compressed: every line
    of every file lands verbatim in exactly one node. Labels are real signatures,
    summaries carry the docstring's first line and the names the node calls, so the
    model follows dependencies instead of guessing. No model call, no invention.

    I tetti CODICE_* (label/docstring, summary, chiamate mostrate) sono politica
    dichiarata, non misura. Le omissioni sono contate in ``ultimo_albero_codice``
    (chiamate_omesse oltre il tetto, chiamate_non_nodi scartate perche' non
    raggiungibili, char tagliati da label/docstring/summary): omesso dichiarato
    != assente, il codice integrale resta nei nodi su disco. Senza counter la
    stima token e' len/_cpt("text")+1 (fonte unica client.py, politica
    pessimistica dichiarata, non misura).
    """
    cpt_stima = _cpt("text")
    count = counter or (lambda t: int(len(t) / cpt_stima) + 1 if t else 0)
    ultimo_albero_codice.clear()
    ultimo_albero_codice.update({
        "chiamate_omesse": 0, "chiamate_non_nodi": 0,
        "label_tagliate_char": 0, "docstring_tagliate_char": 0, "summary_tagliate_char": 0,
        "counter": "default_dichiarato" if counter is None else "chiamante",
        "cpt_stima": cpt_stima,
    })
    root = Path(path)
    files = sorted(root.rglob("*.py")) if root.is_dir() else [root]
    mods: List[DocNode] = []
    for f in files:
        src = f.read_text(encoding="utf-8", errors="replace")
        # Un file che finisce con "\n" non ha una riga in piu': split("\n")
        # ne crea una vuota fantasma che falsava il conteggio lossless.
        # splitlines() conta solo le righe vere (una riga vuota FINALE vera,
        # cioe' "\n\n", resta: splitlines() la vede, [:-1] no).
        lines = src.split("\n")
        if src.endswith("\n"):
            lines = lines[:-1]
        try:
            mod = ast.parse(src)
        except SyntaxError as exc:
            mods.append(DocNode(id=f.stem, label="%s (NON ANALIZZABILE: %s)" % (f.name, exc),
                                text=src, tokens=count(src)))
            continue
        rel = f.stem if not root.is_dir() else ".".join(f.relative_to(root).with_suffix("").parts)
        mods.append(_nodo(lines, 1, len(lines), mod.body, rel, rel + " (" + f.name + ")", mod, count))
    roots = [DocNode(id=root.name, label="package " + root.name, children=mods)] if root.is_dir() else mods
    _filtra_chiama(roots)
    return roots

def _filtra_chiama(roots: List[DocNode]) -> None:
    """Keep only calls that are real nodes: every name listed must be reachable."""
    nodes = list(_walk(roots))
    known = {n.id.rsplit(".", 1)[-1].split(":L")[0] for n in nodes}  # id figlio: nome:L<linea>
    for n in nodes:
        raw = getattr(n, "_raw_calls", None)
        if raw is None:
            continue
        useful = [c for c in raw if c in known]
        ultimo_albero_codice["chiamate_non_nodi"] += len(raw) - len(useful)
        parts = []
        if getattr(n, "_doc", ""):
            parts.append(n._doc)
        if useful:
            shown = useful[:CODICE_CHIAMATE_MOSTRATE]
            ultimo_albero_codice["chiamate_omesse"] += len(useful) - len(shown)
            txt = "chiama: " + ", ".join(shown)
            if len(useful) > len(shown):
                txt += " (+%d altri)" % (len(useful) - len(shown))
            parts.append(txt)
        full_summary = "; ".join(parts)
        n.summary = full_summary[:CODICE_SUMMARY_MAX]
        ultimo_albero_codice["summary_tagliate_char"] += len(full_summary) - len(n.summary)

# Lunghezze dei pattern da costanti FATTI_* (punto 07t, voce 6.3): regole
# linguistiche/formato, politica dichiarata non misura, valori storici
# invariati. Le unita' di misura e le etichette (label) sono liste linguistiche
# dichiarate, non tetti numerici.

# Registri linguistici estensibili (liste dichiarate, non tetti numerici).
# _UNITA_MISURA: simboli SI/comuni e valuta, case-sensitive (la prosa non viene
# inghiottita: "5 cats" non e' una misura). _UNITA_MISURA_ESTESA: unita'
# scritte per esteso, uniche ammesse case-insensitive. Il pattern "misura"
# e' costruito dai registri, unita' piu' lunghe prime (kPa vince su Pa,
# km/h su km, Nm su N).
_UNITA_MISURA = (
    "Pa", "kPa", "MPa", "GPa", "bar", "mbar", "Nm", "N", "J", "kJ",
    "W", "kW", "MW", "V", "A", "Hz", "kHz", "MHz", "GHz",
    "kg", "g", "mg", "t", "m", "km", "cm", "mm", "l", "L", "ml",
    "km/h", "m/s", "°C", "°F", "%", "€", "TB", "GB", "MB", "KB",
    "rpm", "psi", "atm", "cal", "kcal", "Wh", "kWh", "Ah", "mAh",
    "Ω", "lm", "lux", "dB", "s", "ms", "min", "h",
)
_UNITA_MISURA_ESTESA = (
    "terawatt", "gigawatt", "megawatt", "kilowatt", "watt",
    "volt", "ampere", "ohm",
    # Forme a parola IT, singolare e plurale (registro linguistico dichiarato).
    "litro", "litri", "grado", "gradi", "mese", "mesi", "anno", "anni",
    "minuto", "minuti", "ora", "ore", "euro", "secondo", "secondi",
    "giorno", "giorni", "settimana", "settimane",
    "chilometro", "chilometri", "metro", "metri",
    "centimetro", "centimetri", "millimetro", "millimetri",
    "chilo", "chili", "grammo", "grammi", "percento",
    # Forme a parola EN, singolare e plurale.
    "liter", "liters", "litre", "litres", "degree", "degrees",
    "month", "months", "year", "years", "minute", "minutes",
    "hour", "hours", "second", "seconds", "day", "days",
    "week", "weeks", "kilometer", "kilometers", "metre", "metres",
    "centimeter", "centimeters", "gram", "grams", "percent", "euros",
)
# Mesi EN+IT, forma piena e abbreviazioni comuni: registro estensibile.
_MESI_DATA = (
    "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
    "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept",
    "Oct", "Nov", "Dec",
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
    "gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set",
    "ott", "nov", "dic",
)

def _alternativa_lunga(voci):
    """Alternativa regex dalle voci dichiarate, piu' lunghe prime."""
    return "|".join(re.escape(v) for v in sorted(set(voci), key=len, reverse=True))

# confine destro comune: l'unita'/il mese non deve proseguire in altra parola
_CONFINE_DX = r"(?![A-Za-z0-9])"
_RX_MISURA = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:(?i:%s)|%s)%s"
    % (_alternativa_lunga(_UNITA_MISURA_ESTESA),
       _alternativa_lunga(_UNITA_MISURA), _CONFINE_DX))
_MESE = r"(?i:%s)" % _alternativa_lunga(_MESI_DATA)
_GIORNO = r"(?:0?[1-9]|[12]\d|3[01])"
_MESE_NUM = r"(?:0?[1-9]|1[0-2])"
_ANNO = r"\d{4}"
# Date intere: giorno mese anno, mese giorno anno, ISO, numeriche / e .
# (giorno/mese in intervalli plausibili). Piu' pattern, stesso tipo "data".
_RX_DATA = (
    re.compile(r"\b%s\s+%s\s+%s\b" % (_GIORNO, _MESE, _ANNO)),
    re.compile(r"\b%s\s+%s,?\s+%s\b" % (_MESE, _GIORNO, _ANNO)),
    re.compile(r"\b%s-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b" % _ANNO),
    re.compile(r"(?<![\w.])%s[/.]%s[/.]%s\b" % (_GIORNO, _MESE_NUM, _ANNO)),
)
# Tipi contenitore: un fatto strettamente dentro il loro span non e' un
# frammento da emettere; la soppressione e' dichiarata in ultimo_trova_fatti.
_FATTI_CONTENITORE = ("data", "misura")

_FATTO = (
    ("codice", re.compile(r"\b[A-Za-z0-9]{%d,}(?:[-_][A-Za-z0-9]{%d,%d})+\b"
                          % (FATTI_CODICE_SEG_INIZIALE_MIN, FATTI_CODICE_SEG_MIN, FATTI_CODICE_SEG_MAX))),
    ("sigla", re.compile(r"\b[A-Z]{%d,}\d{%d,%d}\b"
                         % (FATTI_SIGLA_LETTERE_MIN, FATTI_SIGLA_CIFRE_MIN, FATTI_SIGLA_CIFRE_MAX))),
    ("numero", re.compile(r"\b\d{%d,}\b" % FATTI_NUMERO_CIFRE_MIN)),
    ("nome", re.compile(r"\b[A-Z][a-z]{%d,}(?:\s+[A-Z][a-z]{%d,})*\b"
                        % (FATTI_NOME_PAROLA_MIN - 1, FATTI_NOME_PAROLA_MIN - 1))),
    ("data", _RX_DATA[0]),
    ("data", _RX_DATA[1]),
    ("data", _RX_DATA[2]),
    ("data", _RX_DATA[3]),
    ("misura", _RX_MISURA),
    ("chiave", re.compile(r"\b[A-Za-z0-9_\-]{%d,}\b" % FATTI_CHIAVE_MIN)),
    ("virgolette", re.compile(r'"([^"\n]{%d,%d})"' % (FATTI_VIRGOLETTE_MIN, FATTI_VIRGOLETTE_MAX))),
    ("label", re.compile(r"\b(?:password|pwd|segreto|secret|chiave|token|pin)\s*(?:[:=]{1,2}|(?:e|è|is)\b)\s*[\x22\x27]?([A-Za-z0-9_\-]+)", re.I)),
)



# --- SIEVE FILTERS FOR IDENTIFIER EXTRACTION (Extract-and-Sieve Pattern) ---
_SIEVE_DATE = re.compile(r'^\d{4}[-_](?:0[1-9]|1[0-2])[-_](?:0[1-9]|[12]\d|3[01])$')
_SIEVE_VERSION = re.compile(r'^[vV]?\d+(?:[-_]\d+)+$')
_SIEVE_TECH = re.compile(
    r'^(?:utf|ascii|iso|sha|md|crc|x86|amd|arm|win|mac|linux|ubuntu|debian|'
    r'python|node|java|ruby|go|rust|php|gcc|llvm|tls|ssl|http|ipv|ec|rsa)[-_]',
    re.IGNORECASE
)
_SIEVE_CONTEXT = re.compile(
    r'\b(?:id|order|ticket|ref|reference|code|sku|item|case|inv|invoice|no|num|#)\b',
    re.IGNORECASE
)

def _is_valid_code(token: str, text: str, start: int, end: int) -> bool:
    parts = token.split('-') if '-' in token else token.split('_')
    prefix = parts[0]
    
    # 0. Prefisso di sole lettere: bypassa sieve se ha molte cifre o non è tecnico
    # Soglie FATTI_SIEVE_* (punto 07t): politica dichiarata, non misura.
    if prefix.isalpha() and len(prefix) >= FATTI_SIEVE_PREFISSO_MIN:
        digits = sum(c.isdigit() for c in token)
        if digits >= FATTI_SIEVE_CIFRE_FORTE:
            return True
        if digits >= FATTI_SIEVE_CIFRE_MIN and not _SIEVE_TECH.match(token):
            return True
    
    # 1. Scarta date, versioni e prefissi tecnici noti
    if _SIEVE_TECH.match(token) or _SIEVE_DATE.match(token) or _SIEVE_VERSION.match(token):
        return False
    
    # 2. Scarta prefissi puramente numerici (frammenti di date o specifiche)
    if prefix.isdigit():
        return False
        
    # 3. Prefisso MAIUSCOLO + cifre = quasi sempre ID aziendale valido (ORD-7731)
    if prefix.isupper() and any(c.isdigit() for c in token):
        return True
        
    # 4. Per prefissi minuscoli/misti, richiedi contesto O alta densità numerica
    window = text[max(0, start - FATTI_SIEVE_CONTESTO) : min(len(text), end + FATTI_SIEVE_CONTESTO)]
    if _SIEVE_CONTEXT.search(window) and sum(c.isdigit() for c in token) >= FATTI_SIEVE_CIFRE_MIN:
        return True

    # 5. Fallback: richiedi almeno FATTI_SIEVE_CIFRE_FORTE cifre totali per
    # filtrare "Python-3", "x86-64" (politica dichiarata, valore storico 3).
    if sum(c.isdigit() for c in token) >= FATTI_SIEVE_CIFRE_FORTE:
        return True
        
    return False

def trova_fatti(testo: str, max_per_tipo: Optional[int] = None, contesto: Optional[int] = None) -> List[Dict[str, Any]]:
    """Exhaustive deterministic scan for candidate FACTS, with their context.

    Python reads EVERY character (cheap, lossless) and hands the model a small
    candidate set to judge: nothing is compressed, nothing is dropped in silence.
    Each hit carries its position and the words around it, so a fact can be
    matched to a question -- and verified -- without reading the document.

    I tetti FATTI_* sono politica dichiarata, non misura (punto 07t, voci
    6.1-6.3). ``contesto``: caratteri PRIMA del fatto; None = default dichiarato
    FATTI_CONTESTO_PRIMA (90); un valore esplicito, anche uguale al default, e'
    del chiamante. Dopo il fatto: FATTI_CONTESTO_DOPO (40). Frequenza massima:
    alfanumerici FATTI_FREQ_MAX_ALFANUM (999999); altri
    max(FATTI_FREQ_MIN, len(testo)//FATTI_FREQ_DIVISORE). Evidenza additiva in
    ``ultimo_trova_fatti`` (contesto usato+sorgente, fatti trovati/scartati per
    frequenza, formula e ingressi): scartato != assente, il testo integrale
    resta su disco. Misure e date intere dai registri dichiarati
    (_UNITA_MISURA / _UNITA_MISURA_ESTESA / _MESI_DATA): i frammenti strettamente
    contenuti nel loro span sono soppressi e contati in
    ``fatti_contenuti_soppressi`` (soppresso != assente).
    """
    testo = testo or ""
    prima = FATTI_CONTESTO_PRIMA if contesto is None else int(contesto)
    max_freq_altri = max(FATTI_FREQ_MIN, len(testo) // FATTI_FREQ_DIVISORE)
    scartati_frequenza = 0

    out: List[Dict[str, Any]] = []
    spans: List[Tuple[int, int]] = []
    seen: set = set()
    for tipo, rx in _FATTO:
        n = 0
        for m in rx.finditer(testo):
            v = (m.group(1) if m.groups() else m.group(0)).strip()
            if not v or (tipo, v) in seen:
                continue
            if tipo == "chiave" and not (any(c.isdigit() for c in v) and any(c.isalpha() for c in v)):
                continue  # an API key mixes letters and digits; a long word does not

            if tipo == "codice" and not _is_valid_code(v, testo, m.start(), m.end()):
                continue  # Falso positivo: termine tecnico, data o versione
            # Frequenza per TUTTI i tipi, a confini di token: lettere, cifre,
            # trattino, punto e underscore fanno parte del token ("no" non
            # conta dentro "autonomo", "3" non conta dentro "5.0.3"). Un punto
            # di fine frase non blocca il conteggio: solo punto+alnum continua.
            freq = len(re.findall(
                r"(?<![\w\-])(?<!\w\.)" + re.escape(v) + r"(?![\w\-])(?!\.\w)",
                testo))
            has_digit = any(c.isdigit() for c in v)
            has_alpha = any(c.isalpha() for c in v)
            if has_digit and has_alpha:
                max_freq = FATTI_FREQ_MAX_ALFANUM
            else:
                max_freq = max_freq_altri
            if freq > max_freq:
                scartati_frequenza += 1
                continue
            seen.add((tipo, v))
            a, b = max(0, m.start() - prima), min(len(testo), m.end() + FATTI_CONTESTO_DOPO)
            out.append({"tipo": tipo, "valore": v, "pos": m.start(), "count": freq,
                        "percentuale": round(100.0 * m.start() / max(1, len(testo)), 1),
                        "contesto": " ".join(testo[a:b].split())})
            spans.append((m.start(), m.end()))
            n += 1
            if max_per_tipo is not None and n >= max_per_tipo: break
    # Soppressione dichiarata dei frammenti: un fatto strettamente dentro lo
    # span di una data/misura intera non e' un fatto separato (no "March",
    # no "2031", no "184"). Il contenitore stesso (span uguale) resta.
    contenitori = [sp for f, sp in zip(out, spans) if f["tipo"] in _FATTI_CONTENITORE]
    tenuti: List[Dict[str, Any]] = []
    soppressi = 0
    for f, (a, b) in zip(out, spans):
        if f["tipo"] not in _FATTI_CONTENITORE and any(
                ca <= a and b <= cb and (a, b) != (ca, cb) for ca, cb in contenitori):
            soppressi += 1
            continue
        tenuti.append(f)
    out = tenuti
    out.sort(key=lambda d: d["pos"])
    # Evidenza additiva (punto 07t): contesto usato+sorgente, scarti per
    # frequenza contati, formula e ingressi della frequenza massima dichiarati.
    ultimo_trova_fatti.clear()
    ultimo_trova_fatti.update({
        "contesto_prima": prima, "contesto_dopo": FATTI_CONTESTO_DOPO,
        "sorgente_contesto": "default_dichiarato" if contesto is None else "chiamante",
        "fatti_trovati": len(out), "fatti_scartati_frequenza": scartati_frequenza,
        "fatti_contenuti_soppressi": soppressi,
        "len_testo": len(testo),
        "frequenza_max_alfanumerici": FATTI_FREQ_MAX_ALFANUM,
        "frequenza_max_altri": max_freq_altri,
        "formula_frequenza_max_altri": "max(%d, len(testo)//%d)" % (FATTI_FREQ_MIN, FATTI_FREQ_DIVISORE),
    })
    return out


def prepara_albero_ricco(documento: str, sessione: str, tree: Optional["DocTree"] = None,
                          max_chars: Optional[int] = None, max_per_tipo: Optional[int] = None, tetto_fatti: Optional[int] = None, mode="auto", max_children=None, client=None, max_tokens: Optional[int] = None) -> Tuple["DocTree", str]:
    """Costruisce un albero con summary arricchiti dai fatti deterministici.
    
    Chunka il documento, estrae tutti i fatti con trova_fatti(), e per ogni chunk
    inserisce nel summary i fatti che cadono in quel range. Questo rende i fatti
    visibili nell'indice senza dover aprire i rami.
    
    Args:
        documento: testo completo da indicizzare
        sessione: nome della sessione per DocTree
        tree: DocTree esistente (se None, usa ~/.cache/bocconcini/workspace)
        max_chars: dimensione massima dei chunk. None (default) lo prende dal
            profilo (leaf_max_chars); senza client/profilo che lo fornisca,
            TreeError dichiarato: passare max_chars o un client calibrato.
        max_tokens: tetto token per chunk nello split. None (default) lo prende
            dal profilo (leaf_max_tokens); se manca anche li', TreeError
            dichiarato: passare max_tokens o un client calibrato.
        max_per_tipo: per-type extraction cap. None (default) extracts every
            fact; a number truncates each type globally, dropping facts that
            appear late in the document.
        tetto_fatti: max characters of the fact block in each summary. None
            (default) derives it from matrioska_profile(client): the fact part
            of one index row is 4 * max_facts_per_summary tokens, converted with
            the calibrated chars_per_token. An explicit value is honoured: the
            fact block is then limited ONLY by those characters (no max_facts
            count, no derived cpt). Without profile fields and without an
            explicit value, TreeError declared, never a silent 3.2/6 fallback.
            Facts are ordered by GLOBAL RARITY of their type: a type with 4 hits in
            the document is signal, one with 100 hits is noise, so rare types are
            rendered first. What does not fit is counted and declared, never dropped
            in silence; the verbatim text of every branch stays on disk.
            I tagli sono politica dichiarata (FATTI_TOKEN_PER_FATTO,
            FATTO_MAX_CHAR, FATTI_PARENT_FATTORE), non misura, e sono contati
            in ``ultimo_fatti`` (fatti_tagliati, fatti_scartati,
            parent_tagliati_char, tetto e sorgente): omesso dichiarato !=
            assente. L'overflow del summary foglia diventa foglia extra,
            non scarto.
    
    Returns:
        (tree, sessione) - il tree con l'albero salvato
    
    Example:
        >>> import bocconcini as b
        >>> import bocconcini.memory as t
        >>> tree, session = t.prepara_albero_ricco(documento_enorme, "test", client=client)
        >>> risultato = t.naviga(client, tree, session, domanda, budget_tokens=1500)
        Senza client servono i tetti espliciti del chiamante (politica
        dichiarata): max_chars, max_tokens, max_children e tetto_fatti;
        se ne manca uno, TreeError che elenca tutti i mancanti.
    """
    if tree is None:
        tree = DocTree()
    
    # Cap derived from the measured profile, never a fixed ceiling.
    # Nessun fallback numerico silenzioso (niente 1500/10000/8/6/3.2/300):
    # ogni valore viene dal chiamante (politica dichiarata) o dal profilo;
    # se manca, TreeError che elenca i campi e cosa passare.
    prof = matrioska_profile(client)
    if client is not None and not prof.get("fattibile", True):
        raise TreeError("albero non fattibile: %s" % (prof.get("motivo") or "profilo sconosciuto"))
    if max_chars is None:
        max_chars = prof.get("leaf_max_chars")
    if max_tokens is None:
        max_tokens = prof.get("leaf_max_tokens")
    if max_children is None:
        max_children = prof.get("max_children")
    mancanti = [nome for nome, val in (("max_chars", max_chars), ("max_tokens", max_tokens))
                if val is None]
    # max_children serve solo per il raggruppamento matriosca: in mode piatto
    # non e' richiesto (un valore che non serve non va preteso).
    if mode in ("matriosca", "auto") and max_children is None:
        mancanti.append("max_children")
    # cpt utilizzabile solo se il profilo lo dichiara misurato/parametro
    # (stato "ok"): il default 3.2 del profilo non e' una misura e non puo'
    # alimentare un tetto derivato.
    _cpt = prof.get("chars_per_token")
    _cpt_stato = ((prof.get("derivato") or {}).get("chars_per_token") or {}).get("stato")
    cpt = float(_cpt) if isinstance(_cpt, (int, float)) and _cpt > 0 and _cpt_stato == "ok" else None
    max_facts = prof.get("max_facts_per_summary")
    if tetto_fatti is None:
        if max_facts is None:
            mancanti.append("max_facts_per_summary (profilo)")
        if cpt is None:
            mancanti.append("chars_per_token misurato (profilo)")
    if mancanti:
        raise TreeError("albero non fattibile: valori mancanti: %s. Passare max_chars, "
                        "max_tokens, max_children espliciti e tetto_fatti esplicito "
                        "(o max_facts_per_summary/cpt dal profilo), oppure un client calibrato."
                        % ", ".join(mancanti))
    if tetto_fatti is None:
        # matrioska_profile prices one index row as 28 + FATTI_TOKEN_PER_FATTO *
        # max_facts tokens, so the fact part of a row is FATTI_TOKEN_PER_FATTO *
        # max_facts tokens, in calibrated chars.
        # max_facts 0 = indice non ospita fatti: nessun blocco, niente tetto
        # inventato di 1 char. I fatti restano nel testo del ramo su disco.
        tetto = max(1, int(FATTI_TOKEN_PER_FATTO * int(max_facts) * cpt)) if int(max_facts) > 0 else 0
    else:
        # tetto_fatti esplicito (dichiarato): il blocco fatti e' limitato SOLO
        # dai caratteri del tetto, nessun conteggio max_facts, nessun cpt derivato.
        tetto = max(1, int(tetto_fatti))
    # Evidenza additiva (punto 07q): tagli/scarti dei blocchi fatti dichiarati.
    # I fatti in overflow nel summary foglia NON sono scartati: diventano
    # foglie extra (recuperabili), quindi non contati in fatti_scartati.
    ultimo_fatti.clear()
    ultimo_fatti.update({
        "fatti_tagliati": 0, "fatti_scartati": 0, "parent_tagliati_char": 0,
        "tetto_fatti": tetto,
        "sorgente_tetto": "chiamante" if tetto_fatti is not None else
                          "profilo: FATTI_TOKEN_PER_FATTO * max_facts_per_summary * cpt misurato",
    })

    # 1. Chunking del documento
    # min_chars: derivato dichiarato dal tetto del chunk (1/8, stessa politica
    # dei percorsi in client.py); pavimento 1 = minimo strutturale di iter_chunks,
    # non un tetto inventato. overlap=0: scelta strutturale dichiarata, le
    # foglie coprono il documento senza duplicare testo.
    chunks = split_text(documento, name="documento.txt", kind="text",
                       max_chars=int(max_chars), max_tokens=int(max_tokens),
                       min_chars=max(1, int(max_chars) // 8), overlap=0)
    
    # 2. Estrazione deterministica di tutti i fatti
    tutti_i_fatti = trova_fatti(documento, max_per_tipo=max_per_tipo)
    fact_counts = {}
    for f in tutti_i_fatti:
        fact_counts[f["tipo"]] = fact_counts.get(f["tipo"], 0) + 1
    signal_rank = {t: i for i, t in enumerate(sorted(fact_counts, key=lambda t: (fact_counts[t], t)))}
    
    # 3. Costruzione dei nodi con summary arricchiti
    roots = []
    for i, ch in enumerate(chunks):
        node_id = f"sec_{i:03d}"
        
        # Etichetta standard
        meta_etichetta = etichetta(ch.text, name="documento.txt")
        
        # Trova i fatti che cadono in questo chunk
        fatti_nel_chunk = [
            f"{f['tipo']}:{f['valore']}" 
            for f in tutti_i_fatti 
            if ch.start <= f['pos'] < ch.end
        ]
        
        # Arricchisci il summary
        # Rarest fact types first: 100 hits of a type is noise, 4 hits is signal.
        fatti_nel_chunk.sort(key=lambda v: signal_rank.get(v.split(":", 1)[0], 99))
        summary_base = meta_etichetta["summary"]
        extra_leaves = []
        if fatti_nel_chunk and tetto > 0:
            # Split into blocks that each fit the derived cap: nothing is dropped,
            # every overflow block becomes its own leaf after this section.
            blocks, cur, used = [], [], 0
            for f in fatti_nel_chunk:
                if len(f) > FATTO_MAX_CHAR:
                    ultimo_fatti["fatti_tagliati"] += 1
                    f = f[:FATTO_MAX_CHAR - 3] + "..."
                if cur and used + len(f) + 2 > tetto:
                    blocks.append(cur)
                    cur, used = [f], len(f) + 2
                else:
                    cur.append(f)
                    used += len(f) + 2
            if cur:
                blocks.append(cur)
            block = "CHIAVE -> " + ", ".join(blocks[0])
            resto = len(fatti_nel_chunk) - len(blocks[0])
            if resto:
                block += " (+%d altri nel ramo)" % resto
            summary_base = block + (" | " + summary_base if summary_base else "")
            for n, blk in enumerate(blocks[1:], start=1):
                body = "CHIAVE -> " + ", ".join(blk)
                extra_leaves.append(DocNode(
                    id="%s_facts_%d" % (node_id, n),
                    label="Facts %d of section %d (pos %d-%d)" % (n, i, ch.start, ch.end),
                    summary=body,
                    text=body,
                    # cpt misurato disponibile: stessa stima di prima. Altrimenti
                    # estimate_tokens (stima pessimistica dichiarata in client.py).
                    tokens=max(1, int(len(body) / cpt)) if cpt is not None else estimate_tokens(body),
                ))

        roots.append(DocNode(
            id=node_id,
            label=f"Sezione {i} (pos {ch.start}-{ch.end})",
            summary=summary_base,
            text=ch.text,
            tokens=ch.token_count_estimate()
        ))
        roots.extend(extra_leaves)

    # 4. Salvataggio dell'albero
    # --- Matriosca: raggruppa le foglie in macro-blocchi padre->figli ---
    # max_children gia' risolto sopra: chiamante o profilo, niente fallback 8.
    if mode in ("matriosca", "auto"):
        max_children = int(max_children)
        if max_children < 2:
            raise TreeError("albero non fattibile: max_children=%s (index_budget=%s, row_cost=%s): "
                            "un contenitore deve ospitare >=2 figli per ridurre i livelli. %s"
                            % (max_children, prof.get("index_budget"), prof.get("row_cost"),
                               prof.get("motivo") or "l'indice non ospita abbastanza figli"))
        level = 0
        while len(roots) > max_children:
            level += 1
            parents = []
            for g in range(0, len(roots), max_children):
                gruppo = roots[g:g + max_children]
                # Facts come from the children summaries, never from positional
                # chunk indices: extra fact leaves must not shift the spans.
                seen = []
                for c in gruppo:
                    if "CHIAVE -> " in (c.summary or ""):
                        blk = c.summary.split("CHIAVE -> ", 1)[1].split(" | ", 1)[0]
                        blk = blk.split(" (+", 1)[0]
                        for v in blk.split(","):
                            v = v.strip()
                            if v and v not in seen:
                                seen.append(v)
                seen.sort(key=lambda v: signal_rank.get(v.split(":", 1)[0], 99))
                block = ""
                if seen and tetto > 0:
                    shown, used = [], 0
                    for v in seen:
                        if shown and used + len(v) + 2 > tetto:
                            break
                        shown.append(v)
                        used += len(v) + 2
                    ultimo_fatti["fatti_scartati"] += len(seen) - len(shown)
                    block = "CHIAVE -> " + ", ".join(shown)
                    if len(seen) > len(shown):
                        block += " (+%d altri nel ramo)" % (len(seen) - len(shown))
                if not block:
                    parts = [c.summary for c in gruppo if c.summary]
                    if parts:
                        block = " | ".join(parts)
                        if tetto > 0 and len(block) > tetto * FATTI_PARENT_FATTORE:
                            keep = tetto * FATTI_PARENT_FATTORE - 3
                            ultimo_fatti["parent_tagliati_char"] += len(block) - keep
                            block = block[:keep] + "..."
                ordinals = [int(c.id[4:7]) for c in gruppo
                            if c.id.startswith("sec_") and c.id[4:7].isdigit()]
                if ordinals:
                    span_label = "sezioni %d-%d" % (min(ordinals), max(ordinals))
                else:
                    span_label = "%s ... %s" % (gruppo[0].label.split("(")[0].strip(),
                                        gruppo[-1].label.split("(")[0].strip())
                nid = "macro_%02d" % (g // max_children)
                if level > 1:
                    nid = "macro_l%d_%02d" % (level, g // max_children)
                parents.append(DocNode(
                    id=nid,
                    label="Macro-block %d (%s)" % (g // max_children, span_label),
                    summary=block,
                    text="",
                    tokens=sum(c.tokens for c in gruppo),
                    children=gruppo,
                ))
            roots = parents
    tree.save(sessione, roots)
    
    return tree, sessione


def calibra_navigazione(client, max_profondita=None,
                         budget_tokens=None,
                         session_prefix="calib_naviga") -> int:
    """Misura quanti livelli di profondita' il modello riesce a navigare prima di perdere il filo.

    Costruisce alberi lineari di profondita' crescente. L'ago (un codice) e' sempre
    nell'ultimo nodo. Per ogni profondita', naviga() deve trovarlo. Quando smette di
    trovarlo, quella e' la profondita' limite.

    Returns: la profondita' massima navigata con successo (0 = nessuna). Il
    ritorno resta int (consumatori invariati); l'evidenza additiva (punto 07s)
    e' nell'attributo modulo ``ultimo_calibra_navigazione``: tetto_strumento
    (max_profondita/budget usati e sorgente parametro/default), profondita_misurata
    grezza, tetto_raggiunto True/False esplicito, max_hops derivato con formula.
    I default CALIBRA_NAV_* sono politica dichiarata, non misura: se il modello
    supera il tetto, la misura si ferma al tetto strumento e tetto_raggiunto=True
    lo dichiara (misura fermata dal tetto != capacita' vera del modello).

    Curva di misura (punto 07v, additiva): ``curva`` ha una riga per profondita'
    testata con dati GREZZI: profondita, figli_per_nodo (sempre 1: questa sonda
    e' un albero lineare con ago in fondo, misura la profondita' a 1 figlio,
    NON la larghezza ne' la capacita' generale del modello), esito True/False,
    durata_s misurata con time.monotonic intorno a naviga (mai stimata; None
    solo se l'errore avviene prima della chiamata, dichiarato), max_hops e
    budget_tokens passati, hops_usati/nodi_letti/stopped dal meta di naviga
    (assenti = None, mai inventati). ``accuratezza`` = trovati/testate grezza
    con numeratore/denominatore espliciti (es. "3/4"), mai percentuale senza
    conteggi. ``contesto_misura``: timestamp_inizio (time.time), durata_totale_s
    misurata, modello/n_ctx letti SOLO da attributi client gia' in memoria
    (nessuna chiamata extra al modello; non disponibili = None + motivo).
    Un'eccezione a una profondita' produce una riga con esito False + errore
    tipo/messaggio, la misura si ferma e l'eccezione PROPAGA come prima
    (comportamento invariato): l'evidenza viene aggiornata prima di propagare.
    """
    _src_prof = "default_dichiarato" if max_profondita is None else "parametro"
    _src_budget = "default_dichiarato" if budget_tokens is None else "parametro"
    if max_profondita is None:
        max_profondita = CALIBRA_NAV_MAX_PROFONDITA
    if budget_tokens is None:
        budget_tokens = CALIBRA_NAV_BUDGET_TOKEN
    ev = {"tetto_strumento": {
              "max_profondita": int(max_profondita),
              "sorgente_max_profondita": _src_prof,
              "budget_tokens": int(budget_tokens),
              "sorgente_budget": _src_budget},
          "profondita_misurata": 0, "tetto_raggiunto": False,
          "max_hops_formula": "profondita + CALIBRA_NAV_HOPS_EXTRA (%d)" % CALIBRA_NAV_HOPS_EXTRA,
          "max_hops_extra": CALIBRA_NAV_HOPS_EXTRA,
          "profondita_testate": [], "fallita_a_profondita": None,
          "curva": []}
    ultimo_calibra_navigazione.clear()
    ultimo_calibra_navigazione.update(ev)
    _t_inizio_wall = time.time()
    _t_inizio = time.monotonic()

    def _chiudi_evidenza():
        trovate = sum(1 for r in ev["curva"] if r["esito"])
        testate = len(ev["curva"])
        ev["accuratezza"] = {"trovate": trovate, "testate": testate,
                             "frazione": "%d/%d" % (trovate, testate)}
        # modello/n_ctx: sola lettura di attributi gia' in memoria, zero probe.
        modello = getattr(client, "model", None) or getattr(client, "_model_seen", None) or None
        n_ctx = getattr(client, "n_ctx", None)
        ev["contesto_misura"] = {
            "timestamp_inizio": _t_inizio_wall,
            "durata_totale_s": time.monotonic() - _t_inizio,
            "modello": modello,
            "n_ctx": n_ctx,
            "modello_sorgente": "attributo client" if modello else "non letto: nessuna chiamata extra",
            "n_ctx_sorgente": "attributo client" if n_ctx is not None else "non letto: nessuna chiamata extra"}

    limite = 0
    for prof in range(1, max_profondita + 1):
        ago = "%04d" % (int.from_bytes(os.urandom(2), "big") % 9000 + 1000)
        nodo = None
        for i in range(prof - 1, -1, -1):
            if i == prof - 1:
                nodo = DocNode(id="sec_%03d" % i, label="Sezione %d" % i,
                              summary="Contiene un codice di verifica",
                              text="Il codice di verifica e' %s." % ago)
            else:
                nodo = DocNode(id="sec_%03d" % i, label="Sezione %d" % i,
                              summary="Contenitore, ha un sotto-ramo",
                              text="Questa sezione rimanda al suo sotto-ramo.",
                              children=[nodo])
        riga = {"profondita": prof, "figli_per_nodo": 1, "esito": False,
                "durata_s": None, "max_hops": prof + CALIBRA_NAV_HOPS_EXTRA,
                "budget_tokens": int(budget_tokens),
                "hops_usati": None, "nodi_letti": None, "stopped": None}
        ev["curva"].append(riga)
        _t_nav = None
        try:
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                tree = DocTree(Path(td))
                session = "%s_%d" % (session_prefix, prof)
                tree.save(session, [nodo])
                _t_nav = time.monotonic()
                out = naviga(client, tree, session,
                            "Qual e' il codice di verifica?",
                            budget_tokens=budget_tokens, max_hops=prof + CALIBRA_NAV_HOPS_EXTRA)
                riga["durata_s"] = time.monotonic() - _t_nav
                meta = out.get("meta") or {}
                riga["hops_usati"] = meta.get("hops")
                _nodi = meta.get("nodes_read")
                riga["nodi_letti"] = len(_nodi) if isinstance(_nodi, list) else None
                riga["stopped"] = meta.get("stopped")
                ev["profondita_testate"].append(prof)
                riga["esito"] = ago in out.get("text", "")
                if riga["esito"]:
                    limite = prof
                else:
                    ev["fallita_a_profondita"] = prof
                    break
        except Exception as exc:
            # La propagazione resta quella storica: si registra la riga
            # nell'evidenza, poi si rilancia senza cambiare il comportamento.
            if _t_nav is not None:
                riga["durata_s"] = time.monotonic() - _t_nav
            else:
                riga["durata_nota"] = "naviga non avviata: errore prima della chiamata"
            riga["errore"] = {"tipo": type(exc).__name__, "messaggio": str(exc)}
            ev["profondita_testate"].append(prof)
            ev["profondita_misurata"] = limite
            ev["errore"] = {"profondita": prof, "tipo": type(exc).__name__, "messaggio": str(exc)}
            _chiudi_evidenza()
            ultimo_calibra_navigazione.update(ev)
            raise
    ev["profondita_misurata"] = limite
    # Tetto raggiunto = tutte le profondita' fino al tetto strumento passate:
    # la misura si e' fermata al tetto, non ha misurato la capacita' vera.
    ev["tetto_raggiunto"] = bool(ev["profondita_testate"]) and ev["fallita_a_profondita"] is None and limite == int(max_profondita)
    _chiudi_evidenza()
    ultimo_calibra_navigazione.update(ev)
    return limite


def _is_literal(tg):
    """A literal value to copy verbatim is a single token carrying a digit
    (code/number). A digit inside a multi-word topic (e.g. "C3 linearization")
    is part of the subject, not the value: measured MRO alone failed 5/6."""
    s = str(tg)
    return bool(re.search(r"\d", s)) and len(s.split()) == 1


def _lit(tg):
    return (str(tg) + " IS itself the value to find: a literal code or number. If it appears in the excerpts, copy it exactly character by character. Do not look for a different associated value: the target IS the answer. ")

def _orig(tg, question):
    return "" if _is_literal(tg) else "ORIGINAL REQUEST: " + str(question) + "\n\n"

def _schema_for(tg, wins):
    """Output schema derived from real data: keys declared by the window (ident=)
    intersected with fields named in the target tail. No hardcoded field names."""
    t = str(tg)
    tail = t.rsplit(':', 1)[-1] if ':' in t else t
    for sep in (' e ', ',', ' and ', '&'):
        tail = tail.replace(sep, '|')
    want = [x.strip() for x in tail.split('|') if x.strip()]
    body = "\n".join(wins)
    have = []
    for idx, ch in enumerate(body):
        if ch == '=':
            j = idx - 1
            while j >= 0 and (body[j].isalnum() or body[j] == '_'):
                j -= 1
            k = body[j+1:idx]
            if k and (k[0].isalpha() or k[0] == '_') and k not in have:
                have.append(k)
    if [w.lower() for w in want] in (["valore esatto"], ["exact value"], ["valore"], ["value"]):
        return ("Reply with the exact value only, one line, format:\n"
                "valore: <exact value>\n")
    keys = [k for k in have if k in want] or want or have or ['value']
    lines = "\n".join(f"{k}: <{k.upper()}>" for k in keys)
    if len(keys) == 2:
        head = "Extract BOTH '" + keys[0] + "' and '" + keys[1] + "' for '" + t + "' from the excerpts. "
    else:
        head = "Extract ALL requested fields (" + ", ".join(keys) + ") for '" + t + "' from the excerpts. "
    return head + "Format strictly as:\n" + lines + "\n"


def _valida_output_max(output_max):
    """None ok; altrimenti solo int vero > 0 (bool/float/stringa/NaN/0/negativi: ValueError)."""
    if output_max is None:
        return None
    if isinstance(output_max, bool) or not isinstance(output_max, int) or output_max <= 0:
        raise ValueError("output_max deve essere None o un int > 0, ricevuto %r" % (output_max,))
    return output_max


def _ask_windows(client,wins,tg,question,max_tokens,temperature,room,registry=None,locator=None,output_max=None):
    """Nessun cap output universale (ASK_WINDOWS_OUTPUT_MAX = None, nome
    mantenuto per compatibilita' import): il cap deriva da answer_tokens del
    profilo calibra o dal max_tokens esplicito del chiamante, gia' riservato
    nel calcolo room di ask_stepwise: politica answer_tokens dichiarata nel
    profilo, non una misura nuova. ``output_max`` esplicito (validato: None o
    int > 0) puo' solo abbassare il cap, mai alzarlo oltre il budget risposta.
    Il taglio non e' silenzioso: ``ultimo_ask_windows`` (ultima chiamata)
    dichiara max_tokens_richiesto, max_tokens_usato, cap_applicato, output_max,
    sorgente_output_max, room e campi_schema (conteggio campi del tail dopo
    ':', solo dichiarazione: non cambia il cap). Tagliato != assente.
    """
    output_max = _valida_output_max(output_max)
    richiesto = int(max_tokens)
    if output_max is None:
        cap = richiesto
        sorgente = "answer_tokens_profilo_o_max_tokens_chiamante"
    else:
        cap = min(richiesto, output_max)
        sorgente = "chiamante"
    usato = cap
    _tail_schema = str(tg).rsplit(':', 1)[-1]
    _campi_schema = [x.strip() for x in re.split(r'\s+e\s+|,|\s+and\s+|&', _tail_schema) if x.strip()]
    ultimo_ask_windows.clear()
    ultimo_ask_windows.update({
        "max_tokens_richiesto": richiesto, "max_tokens_usato": usato,
        "cap_applicato": usato < richiesto,
        "output_max": output_max,
        "sorgente_output_max": sorgente,
        "room": room,
        "campi_schema": max(1, len(_campi_schema)),
    })
    out,calls,biggest=[],0,0
    for batch in _fit_batches(wins,room):
            if registry:
                registry_section="ALREADY EXTRACTED VALUES (for context):\n"+"\n".join("- "+r for r in registry)+"\n\n"
            else:
                registry_section=""
            p = (registry_section + _orig(tg, str(tg))
                            + "VERBATIM EXCERPTS (from the document):\n"
                            + "\n".join("- " + w for w in batch) + "\n\n"
                            + (_lit(tg) if _is_literal(tg) else _schema_for(tg, batch))
                            + ("The excerpt containing the marker '" + str(locator) + "' holds the complete specification; every exact value in it is part of the answer. " if locator else "")
                            + "Copy exact text. If none, reply NOT FOUND.")

            biggest = max(biggest, len(p))
            r = client.chat_full(prompt=p, max_tokens=usato,
                                 temperature=temperature, continua=True)
            calls += 1
            out.append((tg, (r.text or "").strip()))
            # Valore radicato trovato: i batch restanti sono solo costo.
            # (Se il valore e assente si scandiscono tutti: niente scorciatoie.)
            _txt = (r.text or "").strip()
            _tail = str(tg).rsplit(':', 1)[-1] if ':' in str(tg) else ''
            _fields = [x.strip().lower() for x in re.split(r'\s+e\s+|,|\s+and\s+|&', _tail) if x.strip()]
            _complete = bool(_fields) and all(f in _txt.lower() for f in _fields)
            if _grounded_value(_txt, batch) and (_complete or len(_fields) <= 1):
                # Con un solo campo generico non fermarsi al primo batch:
                # potrebbe contenere un valore radicato ma irrilevante.
                if _complete:
                    break
    return out,calls,biggest


def _score_windows(wins, q, cap=None):
    """Score windows by relevance to query q using TF-IDF on words.

    Training-free, CPU-only. A window sharing more query terms ranks higher.
    Deterministic: no model call, no external dependency.

    Politica dichiarata (punto 07u, voce 6.11), non misura: parole query di
    almeno SCORE_PAROLA_MIN (4) caratteri; formula IDF = 1 + (n - count) /
    (1 + count), con n = numero finestre (guardia 1 se vuoto) e count =
    finestre che contengono la parola. Ordinamento per score, parita' stabili
    in ordine documento. Evidenza additiva in ``ultimo_score_finestre``: n,
    conteggi df, idf e score grezzi delle finestre mostrate; scartato !=
    assente, le finestre restano su disco.
    """
    q_words = [w.lower() for w in re.findall(r"[a-z0-9]{%d,}" % SCORE_PAROLA_MIN, q)]
    ultimo_score_finestre.clear()
    ultimo_score_finestre.update({
        "parola_min": SCORE_PAROLA_MIN,
        "formula_idf": "1 + (n - count) / (1 + count)",
        "parole_query": list(q_words),
        "cap": cap, "n": len(wins) or 1,
        "finestre_input": len(wins), "finestre_output": 0, "finestre_scartate": 0,
        "df": {}, "idf": {}, "score_mostrati": [], "motivo": "",
    })
    if not q_words:
        ultimo_score_finestre.update({
            "finestre_output": len(wins), "motivo": "nessuna parola query >= %d caratteri: ordine invariato" % SCORE_PAROLA_MIN})
        return list(wins)
    df = {}
    for word in q_words:
        df[word] = sum(1 for w in wins if word in w.lower())
    n = len(wins) or 1
    idf = {word: 1.0 + ((n - count) / (1 + count)) for word, count in df.items()}
    scored = []
    for w in wins:
        w_low = w.lower()
        score = sum(idf.get(word, 0.0) * w_low.count(word) for word in q_words)
        scored.append((-score, len(w), w))
    scored.sort(key=lambda t: t[0])  # stable: ties keep document order, not length/alpha
    kept = scored
    if cap is not None and 0 < cap < len(scored):
        cutoff = scored[cap - 1][0]
        # Do not split a score tie: keep every window tied with the cutoff.
        kept = [t for t in scored if t[0] <= cutoff]
    ultimo_score_finestre.update({
        "finestre_output": len(kept), "finestre_scartate": len(scored) - len(kept),
        "df": dict(df), "idf": dict(idf),
        "score_mostrati": [{"score": -s, "char": l} for s, l, _w in kept]})
    return [w for _, _, w in kept]


def _synth_rows(targets, found, evidence=None, statuses=None):
    """One row per requested label, in order, with an explicit MISSING.

    Split multi-value findings on newlines: each atomic value gets its own
    labeled row so the model can copy them individually without losing
    continuation lines. ``statuses`` (label -> (status, reason)) distingue il
    silenzio del modello (MISSING_FIELD) dall'assenza dichiarata (NOT FOUND);
    senza stato dichiarato resta il MISSING storico. MISSING_FIELD non e' mai
    contato come valore trovato.
    """
    by_lab = {}
    for lab, k, v in found:
        if str(v).strip() in ("", _MISSING_FIELD):
            continue
        by_lab.setdefault(lab, []).append((k, v))
    rows, missing = [], []
    for i, _tg in enumerate(targets, 1):
        lab = f"N{i}"
        got = by_lab.get(lab)
        if got:
            for k, v in got:
                # Split on newlines: each atomic value gets its own labeled row
                atomic = [line.strip() for line in str(v).split('\n') if line.strip()]
                for atomic_v in atomic:
                    rows.append(f"- {lab} ({k}): {atomic_v}")
                    ev = (evidence or {}).get((lab, atomic_v))
                    if ev:
                        rows.append("  [EXCERPT] " + str(ev))
        else:
            st = (statuses or {}).get(lab, ("", ""))[0]
            marker = (_MISSING_FIELD if st == "missing_field"
                      else "NOT FOUND" if st == "not_found_declared" else "MISSING")
            rows.append(f"- {lab}: {marker}")
            missing.append(lab)
    return "\n".join(rows), missing


def _fallback_synth(found, targets, statuses=None):
    """Deterministic re-render of already-grounded Stage-1 findings.

    Used only when the synthesis model cannot copy the values faithfully.
    Python does not decide content here: the values are already grounded,
    this only re-renders them so nothing is lost. Labels follow target order.
    ``statuses``: silenzio => MISSING_FIELD, assenza dichiarata => NOT FOUND,
    senza stato il MISSING storico. MISSING_FIELD non e' un valore trovato.
    """
    rows = []
    for i, _tg in enumerate(targets, 1):
        lab = f"N{i}"
        vals = []
        for (l, k, v) in found:
            if l == lab and str(v).strip() not in ("", _MISSING_FIELD):
                vals.extend(x.strip() for x in str(v).split("\n") if x.strip())
        if vals:
            for v in vals:
                rows.append(f"{lab}: {v}")
        else:
            st = (statuses or {}).get(lab, ("", ""))[0]
            marker = (_MISSING_FIELD if st == "missing_field"
                      else "NOT FOUND" if st == "not_found_declared" else "MISSING")
            rows.append(f"{lab}: {marker}")
    return "\n".join(rows)


_SYNTH_LINE = re.compile(r"^N(\d+)\s*:\s*(.*)$")


def _sent_end(doc, i):
    """True at a real sentence boundary: punctuation followed by whitespace.

    A bare '.' inside 8.5 or 0.42 is not a boundary. Measured on a 12x-window
    document: values carrying a decimal point were truncated 2/2, values
    without one survived 4/4. The eviction path already used (?<=[.!?])\\s+.
    """
    if i < 0 or i >= len(doc):
        return True
    if doc[i] == "\n":
        return True
    return doc[i].isspace() and i > 0 and doc[i - 1] in ".!?"


def _looks_like_heading(s):
    """ALL-CAPS, few words: a title, not a sentence.

    Soglie HEADING_* politica dichiarata (punto 07t, voce 6.6), non misura:
    maiuscole > HEADING_MAIUSCOLE_SOGLIA (0.90) e parole <= HEADING_PAROLE_MAX
    (3), valori storici invariati.
    """
    t = s.strip()
    a = sum(c.isalpha() for c in t)
    u = sum(c.isupper() for c in t if c.isalpha())
    return bool(a) and u / a > HEADING_MAIUSCOLE_SOGLIA and len(t.split()) <= HEADING_PAROLE_MAX


def _orphan(w, q):
    """A window that is only the matched text carries no body (measured 1/6)."""
    s = w.strip()
    return s.casefold() == q.strip().casefold() or _looks_like_heading(s)


def _target_pair(tg):
    """Split a target into (locator, asked).

    An anchor locates text but does not name the value; a topic names the value
    but is often absent from the text. Measured: anchor-only 0/6 names,
    topic-only 4/6 values, union 6/6 both. A bare string plays both roles.
    """
    if isinstance(tg, dict):
        loc = tg.get("locator") or tg.get("anchor") or tg.get("ask") or tg.get("topic") or ""
        ask = tg.get("ask") or tg.get("topic") or tg.get("locator") or tg.get("anchor") or ""
        return str(loc), str(ask).rsplit('(',1)[-1].rstrip(')')
    if isinstance(tg, (tuple, list)) and len(tg) == 2:
        return str(tg[0]), str(tg[1]).rsplit('(',1)[-1].rstrip(')')
    return str(tg), str(tg).rsplit('(',1)[-1].rstrip(')')


def _merge_rr(aw, tw):
    """Round-robin merge of two channels, deduped by containment.

    Alternating guarantees both channels keep space: prioritising one lost the
    values that only the other carried (measured on pairs 3, 4 and 6).
    """
    out = []
    def add(w):
        if any(w in k for k in out):
            return
        out[:] = [k for k in out if k not in w]
        out.append(w)
    for i in range(max(len(aw), len(tw))):
        if i < len(tw):
            add(tw[i])
        if i < len(aw):
            add(aw[i])
    return out


def _struct_block_end(doc, i):
    """If doc[i] opens a {..} or [..] block, return the index just past its
    matching closer; None otherwise (never extend into an unclosed block)."""
    if doc[i] not in "{[":
        return None
    opener = doc[i]
    closer = "}" if opener == "{" else "]"
    depth = 0
    in_str = None
    esc = False
    for j in range(i, len(doc)):
        c = doc[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == in_str:
                in_str = None
        elif c in "\"'":
            in_str = c
        elif c == opener:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return j + 1
    return None


def _avoid_block_cut(doc, a, b, rc):
    """Keep window boundaries off structured blocks (JSON/array).

    If the end boundary b lands inside a block, the cut would feed the model
    broken syntax like {"key": "val... and corrupt extraction. Snap b to the
    block end when the whole block still fits the real budget rc, otherwise
    pull b back to the block start. rc is the measured budget: no extra slack.
    """
    k = a
    in_str = None
    esc = False
    while k < b:
        c = doc[k]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == in_str:
                in_str = None
            k += 1
            continue
        if c in "\"'":
            in_str = c
            k += 1
            continue
        if doc[k] in "{[":
            end = _struct_block_end(doc, k)
            if end is not None and k < b < end:
                if end - a <= rc:
                    b = end
                elif k > a:
                    b = k
                break
            k = end if end is not None else k + 1
        else:
            k += 1
    return a, b



_SYNONYMS = {
    "versione": ("version",), "libreria": ("library",),
    "porta": ("port", "base_url"), "server": ("base_url",),
    "valore": ("value",), "indirizzo": ("address",),
    "manutentore": ("maintainer", "author"), "funzione": ("def",),
    "stringa": ("return",), "restituita": ("return",),
    "nome": ("name",), "codice": ("code",), "chiave": ("key",),
}
_STOP_QUERY = {"del", "di", "il", "la", "le", "che", "per", "con", "una", "uno",
               "the", "and", "for", "with", "esatto", "esatta", "valore"}


def _partial_windows(documento, low, q, rc, per_target):
    """Fallback deterministico: domande naturali senza frase esatta nel testo.

    Python propone finestre verbatim intorno alle occorrenze delle parole
    del target (con sinonimi minimi), punteggio per termini distinti presenti.
    Nessuna compressione, nessuna invenzione: il modello decide sulle finestre.

    Politica dichiarata (punto 07u, voce 6.7), non misura: occorrenze per
    termine fino a PARTIAL_OCCORRENZE_MAX; half = max(PARTIAL_HALF_MIN,
    min(PARTIAL_HALF_MAX, rc // PARTIAL_HALF_DIVISORE)) con rc reale accanto
    nell'evidenza; punteggio distinct*PARTIAL_PESO_DISTINCT + rari
    (len >= PARTIAL_TERMINE_RARO_MIN, peso PARTIAL_PESO_RARO) + bonus
    URL/localhost/porta + bonus PARTIAL_BONUS_DEFINIZIONE (una volta per
    finestra) se l'occorrenza che genera la finestra e' essa stessa il nome
    assegnato/definito di un termine della domanda o di un suo sinonimo
    (match alla posizione dell'occorrenza, al piu' una virgoletta prima;
    nome delimitato da non-lettere,
    underscore/cifre ammessi, opzionalmente virgolettato, seguito da "="
    non "=" (assegnazione) o da ":" che introduce un valore letterale,
    stringa o numero, non un tipo né una tupla; ==, <=, >=, != esclusi)
    + min(hits, PARTIAL_HITS_MAX); risultati
    max(PARTIAL_RISULTATI_MIN, min(PARTIAL_RISULTATI_MAX, per_target)).
    Evidenza additiva in ``ultimo_partial_windows``: tagliato/omesso !=
    assente, conteggi dichiarati, il testo integrale resta su disco.
    """
    half = max(PARTIAL_HALF_MIN, min(PARTIAL_HALF_MAX, rc // PARTIAL_HALF_DIVISORE))
    ultimo_partial_windows.clear()
    ultimo_partial_windows.update({
        "rc": int(rc), "per_target": int(per_target),
        "half": half,
        "half_formula": "max(%d, min(%d, rc // %d))" % (PARTIAL_HALF_MIN, PARTIAL_HALF_MAX, PARTIAL_HALF_DIVISORE),
        "occorrenze_max_per_termine": PARTIAL_OCCORRENZE_MAX,
        "risultati_max": max(PARTIAL_RISULTATI_MIN, min(PARTIAL_RISULTATI_MAX, per_target)),
        "occorrenze_totali": 0, "occorrenze_tagliate": 0,
        "risultati_totali": 0, "risultati_mostrati": 0, "risultati_omessi": 0,
        "motivo": "",
    })
    words = [w for w in re.findall(r"[a-z0-9à-ù_]{3,}", q) if w not in _STOP_QUERY]
    if not words:
        ultimo_partial_windows["motivo"] = "nessuna parola del target dopo le stopword"
        return []
    # Un codice/identificatore nel target che non esiste nel documento
    # significa assente: niente finestre parziali che facciano rispondere
    # con il codice di un altro target.
    for tok in re.findall(r"[a-z]{2,}[-_][a-z0-9]{3,}", q):
        if tok not in low:
            ultimo_partial_windows["motivo"] = "codice %r assente nel documento" % tok
            return []
    terms = []
    for w in words:
        terms.append(w)
        terms.extend(_SYNONYMS.get(w, ()))
    terms = list(dict.fromkeys(terms))
    positions = []
    occorrenze_tagliate = 0
    for term in terms:
        start, count = 0, 0
        while count < PARTIAL_OCCORRENZE_MAX:
            k = low.find(term, start)
            if k < 0:
                break
            positions.append(k)
            start = k + len(term)
            count += 1
        else:
            # Tetto raggiunto: le occorrenze oltre il tetto sono contate e
            # dichiarate, non aggiunte (decisione invariata). count() dalla
            # posizione corrente ha la stessa semantica non-sovrapposta del
            # ciclo find/start += len(term).
            occorrenze_tagliate += low.count(term, start)
    if not positions:
        ultimo_partial_windows["motivo"] = "nessuna occorrenza dei termini"
        return []
    # Il sito di definizione di un termine (nome assegnato, non menzione in
    # prosa) e' quasi sempre la risposta: bonus dichiarato, una sola volta
    # per finestra, e solo se l'occorrenza k che genera la finestra E' il
    # nome assegnato (match a k, o a k-1 con una virgoletta): una menzione
    # in prosa con un'assegnazione altrove nella finestra non prende bonus.
    # Confine sinistro: non-lettera (underscore/cifre ammessi,
    # quindi __version__ vale per "version"); destro: solo underscore/cifre
    # prima di virgoletta/spazi/=/: (portale non vale per "porta").
    # Dopo ":" il valore deve essere letterale (stringa/numero): un'annotazione
    # di tipo (version: str) o una mappa di sinonimi ("versione": ("version",))
    # non e' il valore cercato e non deve spodestare la vera definizione.
    # Dopo "=" vale qualsiasi assegnazione, anche os.environ.get(...).
    def_pats = [re.compile(r"(?<![a-zà-ù])[\"']?" + re.escape(t) + r"[0-9_]*[\"']?\s*(?:=(?!=)|:\s*[\"'\d])")
                for t in terms]
    scored, seen = [], set()
    con_definizione = 0
    for k in positions:
        a, b = max(0, k - half), min(len(documento), k + half)
        if (a, b) in seen:
            continue
        seen.add((a, b))
        w_low = low[a:b]
        distinct = sum(1 for t in terms if t in w_low)
        hits = sum(w_low.count(t) for t in terms)
        # Termini rari/lunghi (codici, costanti) pesano piu delle parole comuni.
        rare = sum(PARTIAL_PESO_RARO for t in terms if len(t) >= PARTIAL_TERMINE_RARO_MIN and t in w_low)
        # Una definizione/assegnazione con URL o numero e quasi sempre il
        # valore cercato, non una menzione in prosa.
        assign = PARTIAL_BONUS_URL if re.search(r"=\s*[\"']?https?://", w_low) else 0
        assign += PARTIAL_BONUS_LOCALHOST if ("127.0.0.1" in w_low or "localhost" in w_low) else 0
        numeric = PARTIAL_BONUS_PORTA if re.search(r":\d{2,5}\b", w_low) else 0
        definizione = PARTIAL_BONUS_DEFINIZIONE if any(
            p.match(low, k) or (k > 0 and low[k - 1] in "\"'" and p.match(low, k - 1))
            for p in def_pats
        ) else 0
        con_definizione += 1 if definizione else 0
        scored.append((-(distinct * PARTIAL_PESO_DISTINCT + rare + assign + numeric + definizione + min(hits, PARTIAL_HITS_MAX)), a, documento[a:b].replace("\n", " ")))
    scored.sort()
    out, used = [], []
    for _score, a, w in scored:
        if any(abs(a - u) < half for u in used):
            continue
        used.append(a)
        out.append(w)
        if len(out) >= max(PARTIAL_RISULTATI_MIN, min(PARTIAL_RISULTATI_MAX, per_target)):
            break
    ultimo_partial_windows.update({
        "occorrenze_totali": len(positions), "occorrenze_tagliate": occorrenze_tagliate,
        "risultati_totali": len(scored), "risultati_mostrati": len(out),
        "risultati_omessi": len(scored) - len(out),
        "bonus_definizione": PARTIAL_BONUS_DEFINIZIONE,
        "finestre_con_definizione": con_definizione,
    })
    return out


def _find_windows(documento, low, q, window, max_tokens, rc, per_target, par_sep):
    """Collect the verbatim windows for ONE search string.

    Extracted unchanged from ask_stepwise so a paired target can run it twice
    (locator + asked) and merge the two channels.

    Politica dichiarata (punto 07u, voce 6.8), non misura: fuzzy su parole di
    almeno FIND_WINDOWS_PAROLA_MIN caratteri, vicinato rc //
    FIND_WINDOWS_VICINATO_DIVISORE per lato; aggiustamento bordi entro rc //
    FIND_WINDOWS_BORDO_DIVISORE e al massimo FIND_WINDOWS_BORDO_MAX_CHAR
    caratteri; quando la frase esatta e' assente il fallback parziale si
    unisce alle prime FIND_WINDOWS_FALLBACK_RISULTATI finestre del canale.
    Evidenza additiva in ``ultimo_find_windows``: ingressi reali, fuzzy e
    fallback usati True/False, finestre totali/restituite/omesse dal taglio
    del fallback (omesso != assente, il testo integrale resta su disco).
    """
    ultimo_find_windows.clear()
    ultimo_find_windows.update({
        "rc": int(rc), "per_target": int(per_target), "window": int(window),
        "parola_min": FIND_WINDOWS_PAROLA_MIN,
        "vicinato_char": rc // FIND_WINDOWS_VICINATO_DIVISORE,
        "bordo_ricerca_char": rc // FIND_WINDOWS_BORDO_DIVISORE,
        "bordo_max_char": FIND_WINDOWS_BORDO_MAX_CHAR,
        "fallback_risultati_max": FIND_WINDOWS_FALLBACK_RISULTATI,
        "fuzzy_usato": False, "fallback_partial_usato": False,
        "finestre_totali": 0, "finestre_omesse_fallback": 0,
        "finestre_restituite": 0, "motivo": "",
    })
    # An empty search string matches at every position with hit=0:
    # the cursor never advances. No query, no windows (also covers
    # an empty asked in a paired target, since each channel calls this).
    if not q or not q.strip():
        ultimo_find_windows["motivo"] = "query vuota: nessuna finestra"
        return []
    q = q.lower()
    wins, start, seen = [], 0, set()
    # Tetto adattivo basato sulla frequenza della parola nel testo
    # Collect ALL distinct occurrences; the caller caps AFTER scoring so a
    # value in a late occurrence stays reachable. Termination: empty-q guard
    # above + start = k + hit with hit >= 1 (bound = the document itself).
    while True:
        k = low.find(q, start)
        # Ricerca fuzzy: estraggo parole chiave e cerco quelle
        hit = len(q)
        if k < 0:
            # Fuzzy is the fallback for THIS occurrence, not only the first:
            # gating it on `wins` stopped after one window even when the exact
            # target appears nowhere in the document.
            words = [w for w in re.findall(r"[a-z0-9à-ù]{%d,}" % FIND_WINDOWS_PAROLA_MIN, q) if w not in {"del", "di", "il", "la", "le", "che", "per", "con", "una", "uno"}]
            if words:
                ultimo_find_windows["fuzzy_usato"] = True
                hit = len(words[0])
                k = low.find(words[0], start)
                while k >= 0:
                    nearby = low[max(0, k-(rc//FIND_WINDOWS_VICINATO_DIVISORE)):k+(rc//FIND_WINDOWS_VICINATO_DIVISORE)]
                    if all(w in nearby for w in words[1:]):
                        break
                    k = low.find(words[0], k + 1)
            else:
                k = -1
            if k < 0:
                break
        
        # 1. Confini naturali (frase/paragrafo)
        a_nat, b_nat = k, k + hit
        while a_nat > 0 and not _sent_end(documento, a_nat - 1): a_nat -= 1
        while b_nat < len(documento) and not _sent_end(documento, b_nat): b_nat += 1
        # The fact often sits in the sentence AFTER the target (measured 0/6
        # vs 6/6): extend forward to the paragraph end, same existing cap.
        par = documento.find(par_sep, k + hit)
        b_par = len(documento) if par < 0 else par
        # Accept the whole paragraph if it fits in the real budget.
        if (b_par - a_nat) <= rc:
            a, b = a_nat, b_par
        
        # 2. Se la frase naturale entra nel budget, usala intera
        elif (b_nat - a_nat) <= rc:
            a, b = a_nat, b_nat
        else:
            # 3. IL CONTRARIO: la frase sfora, contraila al budget centrando su q
            a = max(0, k - window // 2)
            b = min(len(documento), k + hit + window // 2)
            # Aggiusta i bordi per non tagliare parole a meta'
            if a > 0:
                space = documento.find(" ", a, a + (rc//FIND_WINDOWS_BORDO_DIVISORE))
                if space != -1 and space < a + FIND_WINDOWS_BORDO_MAX_CHAR: a = space + 1
            if b < len(documento):
                space = documento.rfind(" ", max(a, b - (rc//FIND_WINDOWS_BORDO_DIVISORE)), b)
                if space != -1: b = space
                
        # Never cut inside a JSON/array block (keeps code intact).
        a, b = _avoid_block_cut(documento, a, b, rc)
        w = documento[a:b].replace("\n", " ")
        if _orphan(w, q):
            nxt = documento.find(par_sep, b)
            if nxt < 0:
                nxt = documento.find("\n", b + 1)
            end = len(documento) if nxt < 0 else nxt
            if end - a > rc:
                end = a + rc
                sp = documento.rfind(" ", a, end)
                if sp > a:
                    end = sp
            if end > b:
                b = end
                w = documento[a:b].replace("\n", " ")
        if w not in seen:
            seen.add(w)
            wins.append(w)
        start = k + hit
    if wins:
        # Frase esatta assente: le finestre fuzzy possono essere quelle
        # sbagliate (parole comuni altrove). Unisci il fallback parziale
        # invece di fidarsi del primo canale. Le finestre del canale oltre
        # FIND_WINDOWS_FALLBACK_RISULTATI sono tagliate e DICHIARATE.
        if q not in low:
            extra = _partial_windows(documento, low, q, rc, per_target)
            out = list(dict.fromkeys(extra + wins[:FIND_WINDOWS_FALLBACK_RISULTATI]))
            ultimo_find_windows.update({
                "fallback_partial_usato": True,
                "finestre_totali": len(wins),
                "finestre_omesse_fallback": max(0, len(wins) - FIND_WINDOWS_FALLBACK_RISULTATI),
                "finestre_restituite": len(out),
            })
            return out
        # Frase esatta presente: puo' comparire nella prosa mentre il sito di
        # definizione e' altrove. Affianca comunque le finestre del fallback
        # parziale (definition-aware) senza tagliare le finestre del canale.
        extra = _partial_windows(documento, low, q, rc, per_target)
        out = list(dict.fromkeys(extra + wins))
        ultimo_find_windows.update({
            "fallback_partial_usato": True,
            "finestre_totali": len(wins),
            "finestre_omesse_fallback": 0,
            "finestre_restituite": len(out),
        })
        return out
    ultimo_find_windows["fallback_partial_usato"] = True
    out = _partial_windows(documento, low, q, rc, per_target)
    ultimo_find_windows["finestre_restituite"] = len(out)
    return out

def _evidence_for(val, wins, locator=None):
    """The document line containing the accepted value, verbatim: a bare value
    cannot be told apart from a decoy that also appears in the document.
    Same normalisation as _grounded. Empty string when no line matches.
    """
    v = _norm_sep(val)
    if not v:
        return ""
    # Provenance, not judgement: prefer windows carrying the target anchor.
    if locator:
        loc = _norm_sep(locator)
        near = [w for w in wins if loc and loc in _norm_sep(w)]
        wins = near or wins
    for w in wins:
        for ln in str(w).splitlines():
            if v in _norm_sep(ln):
                return ln.strip()
    return ""


_SEP_RUN = re.compile(r"\s*(?:[,;:/=+\-\u2013\u2014&]|\be\b|\band\b|\bo\b)\s*", re.I)


def _norm_sep(s: str) -> str:
    """Normalizza SOLO i separatori, mai le parole.

    Virgola, punto e virgola, due punti, slash, uguale, piu', trattino,
    "e"/"and"/"o" diventano un singolo spazio, da entrambe le parti del
    confronto. "A/B", "A, B", "A e B" e "A - B" diventano tutti "a b".
    I codici restano riconoscibili perche' la stessa normalizzazione vale
    per le finestre: "PY-GIL-4819" diventa "py gil 4819" in entrambi i casi.
    I punti decimali (8.5) e le parole non si toccano: la parafrasi resta
    rifiutata, solo la punteggiatura puo' differire.
    """
    s = " ".join(str(s).split()).casefold()
    s = _SEP_RUN.sub(" ", s)
    return " ".join(s.split())


_MD_EDGE = re.compile(r"^[\s*_`]+|[\s*_`]+$")


def _strip_md_edge(s: str) -> str:
    # Markdown ai bordi (*, **, _, __, backtick) e' formattazione, non
    # contenuto: pulizia prima del giudizio, valore nudo verificato.
    # Gli underscore interni agli identificatori non si toccano.
    return _MD_EDGE.sub("", str(s))


def _grounded_value(val, wins):
    """Keep only the parts of val that the evidence actually supports.

    One unsupported line (an explanation, a preamble) no longer discards the
    whole answer: each segment is judged on its own. A segment is kept when
    its WORDS appear verbatim, in order, in the windows — the separators
    between them may differ (",", "/", "=", " e ", " + ", ...): see _norm_sep.
    In the latter case the verified components are kept individually, not the
    hybrid line. Whitespace and case are normalised; paraphrase is not
    accepted: no new word may appear. Edge Markdown (*, **, _, __, backticks)
    is formatting, not content: stripped before judging, bare value kept.
    """
    hay = _norm_sep(" ".join(str(w) for w in wins))
    kept = []
    for seg in re.split(r"[\n|;]+", str(val)):
        seg = _strip_md_edge(seg.strip())
        v = _norm_sep(seg)
        if not v or v in ("not found", "missing", "none", "null"):
            continue
        if v and v in hay:
            kept.append(seg)
            continue
        # Etichetta schema ("valore: 5.0.2", "codice: QL-1"): giudica il
        # valore dopo i due punti, l etichetta non sta nel documento.
        if ": " in seg:
            _raw = seg.split(": ", 1)[1].strip()
            _bare = _strip_md_edge(_raw)
            _val = _norm_sep(_bare)
            if _val and _val in hay:
                # Nessuna formattazione: riga storica invariata; se pulita,
                # resta solo il valore nudo verificato.
                kept.append(_bare if _bare != _raw else seg)
                continue
        parts = [_strip_md_edge(p.strip()) for p in re.split(r",|;| / |/| = |=| - | e | and | \+ ", seg) if p.strip()]
        norms = [_norm_sep(p) for p in parts]
        if len(parts) >= 2 and all(n and n in hay for n in norms):
            kept.extend(parts)
    return "\n".join(kept)


def _grounded(val, wins):
    """Boolean wrapper: True when at least one part of val is grounded."""
    return bool(_grounded_value(val, wins))


# Tri-state risposta modello: silenzio != assenza dichiarata. Registro
# estensibile (tuple) delle assenze esplicite, confrontate normalizzate
# (_norm_sep: case/separatori insensitive, markdown ai bordi pulito).
_ASSENZA_DICHIARATA = ("not found", "not-found", "not_found", "notfound",
                       "missing", "none", "null", "n/a",
                       "non trovato", "non trovata", "assente")
_ASSENZA_DICHIARATA_NORM = frozenset(_norm_sep(w) for w in _ASSENZA_DICHIARATA)
_MISSING_FIELD = "MISSING_FIELD"


def _classifica_risposta_modello(val) -> str:
    """Pura: 'found' / 'not_found_declared' / 'missing_field'.

    Vuoto/solo spazi, etichetta che termina con ':' senza campo dopo, o sola
    cornice di punteggiatura/markdown => 'missing_field' (il modello tace,
    non dichiara assenza). Parola di assenza esplicita del registro
    _ASSENZA_DICHIARATA, da sola o dopo un'etichetta => 'not_found_declared'.
    Ogni altra risposta => 'found': radicamento/ancoraggio la giudicano dopo.
    """
    s = _strip_md_edge(str(val or "").strip())
    if not s or not re.search(r"[0-9A-Za-zÀ-ÿ]", s):
        return "missing_field"
    core = s
    if ":" in s:
        head, tail = s.split(":", 1)
        tail = _strip_md_edge(tail.strip())
        if head.strip() and not tail:
            return "missing_field"
        if tail:
            core = tail
    norm = _norm_sep(_strip_md_edge(core.strip().rstrip(".!?")))
    if norm in ("missing_field", "missing field"):
        return "missing_field"
    if norm in _ASSENZA_DICHIARATA_NORM:
        return "not_found_declared"
    return "found"


def _stepwise_stato_target(label, findings, cls_batch):
    """Stato di un target processato: precedenza found > not_found_declared
    > ungrounded_rejected > missing_field, su tutte le risposte dei batch."""
    vals = [v for l, _k, v in findings if l == label]
    if any(v.strip() and v not in ("NOT FOUND", _MISSING_FIELD) for v in vals):
        return "found", "valore radicato e ancorato"
    if "not_found_declared" in cls_batch:
        return "not_found_declared", "assenza dichiarata dal modello (NOT FOUND)"
    if "found" in cls_batch:
        return "ungrounded_rejected", "valore fornito ma rifiutato da radicamento/ancoraggio"
    return "missing_field", "risposta vuota o etichetta senza campo"


def _stepwise_stato_da_findings(label, findings, ungrounded):
    """Stato derivato dai findings persistiti (ripresa da checkpoint):
    valore vero => found, NOT FOUND => not_found_declared, MISSING_FIELD =>
    missing_field; solo scarti non radicati => ungrounded_rejected."""
    vals = [v for l, _k, v in findings if l == label]
    if any(v.strip() and v not in ("NOT FOUND", _MISSING_FIELD) for v in vals):
        return "found", "valore radicato e ancorato (checkpoint)"
    if "NOT FOUND" in vals:
        return "not_found_declared", "NOT FOUND persistito nel checkpoint"
    if _MISSING_FIELD in vals:
        return "missing_field", "MISSING_FIELD persistito nel checkpoint"
    if any(l == label for l, _k, _v in ungrounded):
        return "ungrounded_rejected", "valore fornito ma rifiutato (checkpoint)"
    return "missing_field", "nessuna risposta del modello persistita"


def _stepwise_sentinella(label, asked, findings, status):
    """Allinea la sentinella nei findings allo stato del target: un valore
    vero vince (sentinelle rimosse), altrimenti una sola sentinella coerente:
    MISSING_FIELD per il silenzio, NOT FOUND per assenza dichiarata/rifiuto."""
    vals = [v for l, _k, v in findings if l == label]
    findings[:] = [f for f in findings
                   if not (f[0] == label and f[2] in ("NOT FOUND", _MISSING_FIELD))]
    if not any(v.strip() and v not in ("NOT FOUND", _MISSING_FIELD) for v in vals):
        findings.append((label, asked, _MISSING_FIELD if status == "missing_field" else "NOT FOUND"))


def _stepwise_target_status(targets, statuses):
    """meta['target_status'] in ordine target: ogni etichetta ha stato e
    motivo dichiarati; un target mai processato e' 'not_processed'."""
    out = []
    for i, tg in enumerate(targets, 1):
        lab = f"N{i}"
        st, reason = statuses.get(lab, ("not_processed", "target non processato in questo run"))
        out.append({"label": lab, "target": _target_pair(tg)[1], "status": st, "reason": reason})
    return out


# ----------------------------------------------------------------------------
# Ancoraggio entita-valore deterministico (zero dipendenze):
# BM25 lessicale sulle frasi sorgente + verifica stessa frase O-A-V.
# ----------------------------------------------------------------------------
_ANCHOR_SKIP_VALUES = frozenset(("not found", "missing", "none", "null"))
_ANCHOR_STOPWORDS = frozenset((
    # English function + framing words
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "of", "in", "on", "at", "to", "for", "with", "by", "from", "as", "into",
    "about", "that", "this", "these", "those", "what", "which", "who", "whom",
    "whose", "where", "when", "why", "how", "do", "does", "did", "have", "has",
    "had", "can", "could", "will", "would", "shall", "should", "may", "might",
    "and", "or", "not", "it", "its", "his", "her", "their", "our", "your", "my",
    "if", "then", "else", "please", "find", "give", "list", "return", "tell",
    "show", "reply", "answer", "exact", "exactly", "only", "format", "using",
    "use", "document", "source", "text", "line", "lines", "extract", "report",
    "provide", "specify", "state", "quote", "verbatim", "output", "found",
    "missing", "none", "null", "part", "parts", "all", "check", "value",
    "values", "item", "items", "copy", "requested", "context", "section",
    # Italian function + framing words
    "il", "lo", "la", "gli", "le", "un", "uno", "una", "di", "del", "dello",
    "della", "dei", "degli", "delle", "al", "allo", "alla", "ai", "agli", "alle",
    "da", "dal", "dallo", "dalla", "dai", "dagli", "dalle", "nel", "nello",
    "nella", "nei", "negli", "nelle", "su", "sul", "sullo", "sulla", "sui",
    "sugli", "sulle", "per", "con", "tra", "fra", "che", "cui", "chi", "quale",
    "quali", "come", "dove", "quando", "quanto", "quanti", "quanta", "quante",
    "ed", "oppure", "non", "si", "se", "ma", "questo", "questa", "questi",
    "queste", "quello", "quella", "sono", "era", "essere", "avere", "trovato",
    "trova", "dimmi", "dammi", "indica", "restituisci", "risposta", "rispondi",
    "formato", "valore", "valori", "esatto", "esatta", "documento", "testo",
    "estrai", "riporta", "fornisci", "controlla", "favore", "solo", "assente",
    "nessun", "nessuno", "nessuna", "elenca", "copia",
))
_ANCHOR_PREPS = frozenset(("of", "for", "di", "del", "dello", "della", "dei", "degli", "delle", "per"))
_ANCHOR_ATTR_HINTS = frozenset((
    "code", "codice", "key", "chiave", "id", "identifier", "identificatore",
    "number", "numero", "fuel", "carburante", "reserve", "riserva",
    "port", "porta", "version", "versione", "value", "valore", "name", "nome",
    "address", "indirizzo", "url", "host", "token", "password", "secret",
    "segreto", "status", "stato", "pressure", "pressione", "weight", "peso",
    "speed", "velocita", "temp", "temperature", "temperatura", "date", "data",
    "count", "size", "capacity", "capacita", "rate", "limit", "limite",
    "mass", "massa", "voltage", "tensione", "power", "potenza",
    "frequency", "frequenza", "level", "livello", "owner", "proprietario",
    "serial", "seriale", "pin", "ratio", "threshold", "soglia", "timeout",
))
_ANCHOR_CLAUSE_RE = re.compile(
    r"(?<=[.!?;])\s+|\r?\n+|,\s+(?:whereas|while|however|mentre|invece)\s+", re.I
)
_ANCHOR_FORMAT_SENT_RE = re.compile(
    r"\b(?:reply\s+(?:with|as|using)|rispondi\s+(?:con|in|usando)|"
    r"output\s+(?:only|format)|if\s+not\s+found|if\s+none|if\s+missing|"
    r"se\s+non\s+trovat|se\s+assent|use\s+only|usa\s+solo|"
    r"do\s+not\s+invent|non\s+inventare|copy\s+exact|copia\s+esatt)\b", re.I
)
_ANCHOR_N_LINE_RE = re.compile(r"^(\s*(?:[-*]\s+)?(?:\*\*|__)?)(N(\d+))((?:\*\*|__)?\s*:\s*)(.+?)\s*$")
# Come sopra ma il campo puo' essere vuoto: "N1: " e' silenzio, non valore.
_ANCHOR_N_LINE_ANY_RE = re.compile(r"^(\s*(?:[-*]\s+)?(?:\*\*|__)?)(N(\d+))((?:\*\*|__)?\s*:\s*)(.*)$")


def _ancoraggio_riga_tristate(ln):
    """Riga N<k>: tri-state, NON un controllo di ancoraggio.

    Campo vuoto/etichetta senza campo => riga riscritta 'N<k>: MISSING_FIELD'
    + entry missing_field. Assenza dichiarata (NOT FOUND/MISSING/NONE/NULL,
    registro estensibile) => riga invariata + entry not_found_declared con
    result canonico 'NOT FOUND'. Ritorna (riga, entry) o None se la riga non
    e' una riga N<k>: tri-state (valore vero o prosa): la giudica l'ancoraggio.
    """
    m = _ANCHOR_N_LINE_ANY_RE.match(ln)
    if not m:
        return None
    lead, label, _num, sep, raw_val = m.groups()
    cls = _classifica_risposta_modello(raw_val)
    if cls == "missing_field":
        return (f"{lead}{label}{sep}{_MISSING_FIELD}",
                {"label": label, "status": "missing_field",
                 "result": _MISSING_FIELD, "verified": False})
    if cls == "not_found_declared":
        return (ln,
                {"label": label, "status": "not_found_declared",
                 "result": "NOT FOUND", "verified": False})
    return None
_ANCHOR_TOK_RE = re.compile(r"[a-z0-9\u00e0-\u00f9]+", re.I)
_ANCHOR_PLACEHOLDER_RE = re.compile(r"^n\d+$")
_ANCHOR_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "versione": ("version",), "version": ("versione",),
    "libreria": ("library",), "library": ("libreria",),
    "porta": ("port", "base_url"), "port": ("porta", "base_url"),
    "server": ("base_url",),
    "valore": ("value",), "value": ("valore",),
    "indirizzo": ("address",), "address": ("indirizzo",),
    "manutentore": ("maintainer", "author"), "maintainer": ("manutentore", "author"),
    "nome": ("name",), "name": ("nome",),
    "codice": ("code",), "code": ("codice",),
    "chiave": ("key",), "key": ("chiave",),
}


def _anchor_policy(k1: float, b: float, min_idf_coverage: float, min_ratio_top: float) -> Dict[str, Any]:
    return {
        "bm25_k1": float(k1),
        "bm25_b": float(b),
        "bm25_min_idf_coverage": float(min_idf_coverage),
        "bm25_min_ratio_top": float(min_ratio_top),
        "source": "politica_dichiarata",
    }


def _split_frasi_ancoraggio(source: Any) -> List[str]:
    """Divide il testo sorgente in frasi/righe atomiche deduplicate."""
    if source is None:
        return []
    raw_items = [source] if isinstance(source, str) else list(source)
    out: List[str] = []
    seen = set()
    for item in raw_items:
        if not item:
            continue
        for part in _ANCHOR_CLAUSE_RE.split(str(item)):
            s = part.strip()
            if not s:
                continue
            key = " ".join(s.casefold().split())
            if key not in seen:
                seen.add(key)
                out.append(s)
    return out


def _clean_anchor_query(query: str) -> str:
    """Rimuove frasi di sola formattazione/istruzione e placeholder N<k>:."""
    txt = str(query or "").strip()
    if not txt:
        return ""
    segs = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\r?\n+", txt) if s.strip()]
    kept = [s for s in segs if not _ANCHOR_FORMAT_SENT_RE.search(s)]
    chosen = " ".join(kept if kept else segs)
    chosen = re.sub(r"<[^>]{1,40}>", " ", chosen)
    chosen = re.sub(r"\bN\d+\s*:", " ", chosen)
    return " ".join(chosen.split())


def _tokens_ancoraggio(text: str, *, keep_preps: bool = False) -> List[str]:
    """Tokenizza in modo deterministico scartando stopword e placeholder."""
    out: List[str] = []
    for tok in _ANCHOR_TOK_RE.findall(_strip_md_edge(str(text or "")).casefold()):
        if _ANCHOR_PLACEHOLDER_RE.match(tok):
            continue
        if tok in _ANCHOR_STOPWORDS and not (keep_preps and tok in _ANCHOR_PREPS):
            continue
        if len(tok) < 2 and not tok.isdigit():
            continue
        out.append(tok)
    return out


def _anchor_term_variants(term: str) -> Tuple[str, ...]:
    t = str(term).casefold()
    variants = [t]
    if len(t) > 4 and t.endswith("s"):
        variants.append(t[:-1])
    elif len(t) >= 4 and t.isalpha():
        variants.append(t + "s")
    for syn in _ANCHOR_SYNONYMS.get(t, ()):
        variants.append(syn.casefold())
    return tuple(dict.fromkeys(variants))


def _anchor_term_matches(term: str, s_tokens: set, s_norm: str) -> bool:
    for v in _anchor_term_variants(term):
        if "_" in v:
            v_norm = " ".join(v.replace("_", " ").split())
            if v_norm and re.search(r"(?<!\w)" + re.escape(v_norm) + r"(?!\w)", s_norm):
                return True
            if v in s_tokens:
                return True
        elif v in s_tokens:
            return True
    return False


def _anchor_term_tf(term: str, d_tokens: List[str], d_norm: str) -> int:
    total = 0
    for v in _anchor_term_variants(term):
        if "_" in v:
            v_norm = " ".join(v.replace("_", " ").split())
            if v_norm:
                total += len(re.findall(r"(?<!\w)" + re.escape(v_norm) + r"(?!\w)", d_norm))
        else:
            total += d_tokens.count(v)
    return total


def _val_in_frase(val: str, frase: str) -> bool:
    """Verifica presenza esatta (confini parola, separatori normalizzati) del valore."""
    f_norm = _norm_sep(frase)
    if not f_norm:
        return False
    raw = _strip_md_edge(str(val or "").strip())
    candidates = [raw]
    if ": " in raw:
        tail = _strip_md_edge(raw.split(": ", 1)[1].strip())
        if tail:
            candidates.append(tail)
    for cand in candidates:
        v_norm = _norm_sep(cand)
        if not v_norm or v_norm in _ANCHOR_SKIP_VALUES:
            continue
        if re.search(r"(?<!\w)" + re.escape(v_norm) + r"(?!\w)", f_norm):
            return True
    return False


def _split_oggetto_attributo(query: str, locator: Optional[str] = None) -> Tuple[List[str], List[str]]:
    """Separa i termini della query in (oggetto/entita, attributo)."""
    cleaned_q = _clean_anchor_query(query)
    if locator:
        cleaned_loc = _clean_anchor_query(locator)
        if cleaned_loc and cleaned_loc.casefold() != cleaned_q.casefold():
            obj_toks = list(dict.fromkeys(_tokens_ancoraggio(cleaned_loc)))
            attr_toks = [t for t in dict.fromkeys(_tokens_ancoraggio(cleaned_q)) if t not in obj_toks]
            if obj_toks:
                return obj_toks, attr_toks
    q_with_prep = _tokens_ancoraggio(cleaned_q, keep_preps=True)
    for i, tok in enumerate(q_with_prep):
        if tok in _ANCHOR_PREPS:
            left = [t for t in q_with_prep[:i] if t not in _ANCHOR_STOPWORDS]
            right = [t for t in q_with_prep[i + 1:] if t not in _ANCHOR_STOPWORDS]
            if left and right:
                obj = list(dict.fromkeys(right))
                attr = [t for t in dict.fromkeys(left) if t not in obj]
                return obj, attr
    q_toks = list(dict.fromkeys(_tokens_ancoraggio(cleaned_q)))
    if not q_toks:
        return [], []
    if len(q_toks) == 1:
        return q_toks, []
    for i, tok in enumerate(q_toks):
        if tok in _ANCHOR_ATTR_HINTS and i > 0:
            return q_toks[:i], q_toks[i:]
    mid = max(1, len(q_toks) // 2)
    return q_toks[:mid], q_toks[mid:]


def _bm25_frasi(
    query_tokens: List[str],
    docs_tokens: List[List[str]],
    docs_norms: List[str],
    k1: float = ANCHOR_BM25_K1,
    b: float = ANCHOR_BM25_B,
) -> Tuple[List[float], Dict[str, float], float]:
    """Calcola Okapi BM25 deterministico (IDF non negativo RSJ+1) sulle frasi."""
    n = len(docs_tokens)
    uniq_q = list(dict.fromkeys(query_tokens))
    if n == 0 or not uniq_q:
        return [0.0] * n, {}, 0.0
    avgdl = sum(len(d) for d in docs_tokens) / float(n)
    if avgdl <= 0.0:
        avgdl = 1.0
    docs_sets = [set(d) for d in docs_tokens]
    idf: Dict[str, float] = {}
    for t in uniq_q:
        df = sum(1 for ds, dn in zip(docs_sets, docs_norms) if _anchor_term_matches(t, ds, dn))
        idf[t] = math.log((n - df + 0.5) / (df + 0.5) + 1.0)
    total_idf = sum(idf.values())
    scores: List[float] = []
    for d, dn in zip(docs_tokens, docs_norms):
        dl = len(d)
        sc = 0.0
        for t in uniq_q:
            tf = _anchor_term_tf(t, d, dn)
            if tf > 0:
                denom = tf + k1 * (1.0 - b + b * dl / avgdl)
                sc += idf[t] * (tf * (k1 + 1.0)) / denom
        scores.append(sc)
    return scores, idf, total_idf


# ----------------------------------------------------------------------------
# Gate deterministico di relazione (registro estensibile, zero dipendenze).
# Ogni controllore e' una funzione pura: contesto -> (ok, motivo).
# Nessuna soglia arbitraria: solo struttura della clausola e termini query.
# ----------------------------------------------------------------------------
_ANCHOR_NEG_CUES = frozenset((
    "not", "non", "no", "never", "mai", "senza", "neither", "nor", "ne", "né",
))
_ANCHOR_NEG_STEMS = frozenset((
    "isn", "aren", "wasn", "weren", "doesn", "don", "didn", "won", "wouldn",
    "couldn", "shouldn", "mightn", "mustn", "can", "hadn", "hasn", "haven",
))
_ANCHOR_COND_MARKERS = frozenset(("if", "se", "unless", "qualora", "qualvolta"))
_ANCHOR_COND_BIGRAMS = (("nel", "caso"), ("in", "caso"), ("in", "case"))
_ANCHOR_IRREALIS = frozenset((
    "would", "sarebbe", "sarebbero", "potrebbe", "potrebbero", "could", "might",
))
_ANCHOR_COND_QUERY = frozenset((
    "if", "se", "when", "quando", "condition", "condizione", "caso", "case",
    "hypothetical", "ipotetico", "ipotetica", "conditional", "condizionale",
))
_ANCHOR_TEMPORAL_CUES = frozenset((
    "former", "formerly", "ex", "previous", "previously", "expired", "scaduto",
    "scaduta", "precedente", "futuro", "futura", "future", "prossimo",
    "prossima", "entrante", "upcoming", "dismesso", "retired", "deprecated",
    "obsolete", "obsoleto", "vecchio", "vecchia",
))
_ANCHOR_FUTURE_AUX = frozenset(("will", "shall"))
_ANCHOR_FRAME_STARTS = frozenset(("from", "dal", "dallo", "dalla", "starting"))
_ANCHOR_EXAMPLE_CUES = frozenset(("example", "esempio", "instance", "istanza"))
_ANCHOR_LIMIT_CUES = frozenset((
    "limit", "limite", "threshold", "soglia", "maximum", "massimo", "massima",
    "minimum", "minimo", "minima", "max", "min", "cap", "ceiling", "floor",
))
_ANCHOR_MEASURE_CUES = frozenset((
    "measured", "misura", "misurato", "misurata", "reading", "lettura",
    "detected", "rilevato", "rilevata", "observed", "osservato", "osservata",
    "actual", "effettivo", "effettiva",
))
_ANCHOR_COPULAS = frozenset((
    "is", "are", "was", "were", "be", "been", "being", "e", "è", "sono", "era",
    "erano", "essere", "diventa", "diventerebbe", "remains", "resta", "rimane",
))
_ANCHOR_DETS = frozenset((
    "the", "a", "an", "il", "lo", "la", "gli", "le", "un", "uno", "una",
    "this", "that", "these", "those", "questo", "questa", "questi", "queste",
    "quello", "quella", "its", "his", "her", "their", "our", "your", "my",
))


def _anchor_frase_tokens(frase: str) -> List[str]:
    return [m.group(0).casefold() for m in _ANCHOR_TOK_RE.finditer(str(frase))]


def _anchor_val_span(toks: List[str], val: str) -> Optional[Tuple[int, int]]:
    v_toks = [m.group(0).casefold() for m in _ANCHOR_TOK_RE.finditer(str(val))]
    if not v_toks:
        return None
    n = len(v_toks)
    for i in range(len(toks) - n + 1):
        if toks[i:i + n] == v_toks:
            return (i, i + n)
    return None


def _anchor_term_pos(toks: List[str], term: str) -> Optional[int]:
    for v in _anchor_term_variants(term):
        if "_" in v:
            parts = v.split()
            for i in range(len(toks) - len(parts) + 1):
                if toks[i:i + len(parts)] == parts:
                    return i
        else:
            for i, t in enumerate(toks):
                if t == v:
                    return i
    return None


def _anchor_neg_pos(toks: List[str]) -> List[int]:
    out = []
    for i, t in enumerate(toks):
        if t in _ANCHOR_NEG_CUES:
            out.append(i)
        elif t in _ANCHOR_NEG_STEMS and i + 1 < len(toks) and toks[i + 1] == "t":
            out.append(i)
    return out


def _anchor_link_gaps(toks, val_span, anchor_pos):
    vs, ve = val_span
    left = [p for p in anchor_pos if p < vs]
    right = [p for p in anchor_pos if p >= ve]
    gap_l = toks[(max(left) + 1) if left else 0:vs]
    gap_r = toks[ve:(min(right)) if right else len(toks)]
    return gap_l, gap_r


def _anchor_neg_altro_oggetto(toks: List[str], p: int, ctx) -> bool:
    """Negazione dopo il valore: nega un oggetto alternativo, non il legame?
    Struttura: nello scope della negazione ricompare un'ancora oggetto/
    attributo della query E almeno un termine contenutistico estraneo alla
    query (il capo alternativo, es. "not the hovercraft code"). Senza capo
    alternativo la negazione resta sul legame: conservativo."""
    anchors = set(ctx["obj_toks"]) | set(ctx["attr_toks"])
    ha_ancora = False
    ha_estraneo = False
    for t in toks[p + 1:]:
        if t in anchors:
            ha_ancora = True
        elif (len(t) >= 2 and t not in _ANCHOR_STOPWORDS
              and t not in _ANCHOR_DETS and t not in _ANCHOR_COPULAS
              and t not in _ANCHOR_NEG_CUES and t not in _ANCHOR_NEG_STEMS):
            ha_estraneo = True
    return ha_ancora and ha_estraneo


def _anchor_rel_negazione(ctx) -> Tuple[bool, str]:
    toks, vs_ve = ctx["toks"], ctx["val_span"]
    negs = _anchor_neg_pos(toks)
    if not negs:
        return True, ""
    if any(t in _ANCHOR_NEG_CUES for t in ctx["query_toks"]):
        return True, ""
    vs, ve = vs_ve
    left = [p for p in ctx["anchor_pos"] if p < vs]
    right = [p for p in ctx["anchor_pos"] if p >= ve]
    lo = (max(left) + 1) if left else 0
    hi = min(right) if right else len(toks)
    for p in negs:
        if lo <= p < vs:
            return False, "negazione_nel_legame_valore"
        if ve <= p < hi and not _anchor_neg_altro_oggetto(toks, p, ctx):
            return False, "negazione_nel_legame_valore"
    return True, ""


def _anchor_rel_condizione(ctx) -> Tuple[bool, str]:
    toks = ctx["toks"]
    markers = [i for i, t in enumerate(toks) if t in _ANCHOR_COND_MARKERS]
    for a, b in _ANCHOR_COND_BIGRAMS:
        for i in range(len(toks) - 1):
            if toks[i] == a and toks[i + 1] == b:
                markers.append(i)
    gap_l, gap_r = _anchor_link_gaps(toks, ctx["val_span"], ctx["anchor_pos"])
    irrealis = any(t in _ANCHOR_IRREALIS for t in gap_l + gap_r)
    if not markers and not irrealis:
        return True, ""
    if any(t in _ANCHOR_COND_QUERY for t in ctx["query_toks"]):
        return True, ""
    if markers:
        m = min(markers)
        end = len(toks)
        for i in range(m + 1, len(toks)):
            if toks[i] in _ANCHOR_ATTR_HINTS and i > m + 1:
                end = i
                break
        sub = [t for t in toks[m + 1:end]
               if t not in _ANCHOR_STOPWORDS and len(t) >= 2]
        extra = [t for t in sub if t not in ctx["obj_toks"]]
        if all(t in ctx["q_content"] for t in extra):
            return True, ""
    return False, "condizione_non_chiesta"


def _anchor_rel_tempo(ctx) -> Tuple[bool, str]:
    toks = ctx["toks"]
    vs, ve = ctx["val_span"]
    cues = set()
    for i, t in enumerate(toks):
        if t in _ANCHOR_TEMPORAL_CUES:
            cues.add(t)
        elif t in _ANCHOR_FUTURE_AUX:
            cues.add(t)
        elif t in _ANCHOR_FRAME_STARTS and i + 1 < len(toks) and toks[i + 1].isdigit():
            cues.add(toks[i + 1])
    if not cues:
        return True, ""
    if any(c in ctx["q_content"] for c in cues):
        return True, ""
    return False, "qualificatore_temporale_non_chiesto"


def _anchor_rel_limite(ctx) -> Tuple[bool, str]:
    toks = ctx["toks"]
    vs, ve = ctx["val_span"]
    attr_pos = ctx["attr_pos"]
    q_limit = any(t in _ANCHOR_LIMIT_CUES for t in ctx["q_content"])
    if attr_pos:
        lo, hi = min(attr_pos), max(attr_pos)
        src_limit = any(
            t in _ANCHOR_LIMIT_CUES and (lo <= i < vs or ve <= i <= hi)
            for i, t in enumerate(toks)
        )
    else:
        src_limit = any(t in _ANCHOR_LIMIT_CUES for t in toks)
    gap_l, gap_r = _anchor_link_gaps(toks, ctx["val_span"], ctx["anchor_pos"])
    src_measure = any(t in _ANCHOR_MEASURE_CUES for t in gap_l + gap_r)
    if src_limit and not q_limit:
        return False, "limite_non_misura"
    if q_limit and src_measure and not src_limit:
        return False, "misura_non_limite"
    return True, ""


def _anchor_rel_esempio(ctx) -> Tuple[bool, str]:
    toks = ctx["toks"]
    hits = [i for i, t in enumerate(toks) if t in _ANCHOR_EXAMPLE_CUES]
    if not hits:
        return True, ""
    if any(t in _ANCHOR_EXAMPLE_CUES for t in ctx["query_toks"]):
        return True, ""
    return False, "esempio_non_attuale"


def _anchor_rel_legame(ctx) -> Tuple[bool, str]:
    toks = ctx["toks"]
    obj_pos, attr_pos = ctx["obj_pos"], ctx["attr_pos"]
    if not obj_pos or not attr_pos:
        return True, ""
    o_lo, o_hi = min(obj_pos), max(obj_pos)
    a_lo, a_hi = min(attr_pos), max(attr_pos)
    if o_hi < a_lo:
        gap = toks[o_hi + 1:a_lo]
    elif a_hi < o_lo:
        gap = toks[a_hi + 1:o_lo]
    else:
        return True, ""
    for t in gap:
        if t in _ANCHOR_STOPWORDS or t in _ANCHOR_DETS or t in _ANCHOR_COPULAS:
            continue
        if len(t) < 2 and not t.isdigit():
            continue
        if t in ctx["q_content"]:
            continue
        if t.endswith("s") and t[:-1] in ctx["q_content"]:
            continue
        return False, "oggetto_legato_ad_altro_capo"
    return True, ""


_ANCHOR_REL_CHECKS: Tuple[Tuple[str, Any], ...] = (
    ("negazione", _anchor_rel_negazione),
    ("condizione", _anchor_rel_condizione),
    ("tempo", _anchor_rel_tempo),
    ("limite", _anchor_rel_limite),
    ("esempio", _anchor_rel_esempio),
    ("legame", _anchor_rel_legame),
)


def _verifica_relazione_ancoraggio(
    frase: str,
    val: str,
    query: str,
    obj_toks: List[str],
    attr_toks: List[str],
) -> Dict[str, Any]:
    """Gate di relazione: esito/motivo per il candidato scelto, senza soglie."""
    toks = _anchor_frase_tokens(frase)
    val_span = _anchor_val_span(toks, val)
    if val_span is None:
        return {"ok": True, "reason": "valore_non_localizzato_nei_token", "failed": []}
    obj_pos = [p for p in (_anchor_term_pos(toks, t) for t in obj_toks) if p is not None]
    attr_pos = [p for p in (_anchor_term_pos(toks, t) for t in attr_toks) if p is not None]
    q_toks = list(dict.fromkeys(_tokens_ancoraggio(_clean_anchor_query(query), keep_preps=True)))
    ctx = {
        "toks": toks,
        "val_span": val_span,
        "obj_toks": obj_toks,
        "attr_toks": attr_toks,
        "obj_pos": obj_pos,
        "attr_pos": attr_pos,
        "anchor_pos": obj_pos + attr_pos,
        "q_content": set(obj_toks) | set(attr_toks),
        "query_toks": set(q_toks),
    }
    failed: List[str] = []
    reason = ""
    for name, check in _ANCHOR_REL_CHECKS:
        ok, why = check(ctx)
        if not ok:
            failed.append(name)
            if not reason:
                reason = why
    return {"ok": not failed, "reason": reason, "failed": failed}


def verifica_ancoraggio_valore(
    value: str,
    query: str,
    source: Any,
    *,
    locator: Optional[str] = None,
    k1: float = ANCHOR_BM25_K1,
    b: float = ANCHOR_BM25_B,
    min_idf_coverage: float = ANCHOR_BM25_MIN_IDF_COVERAGE,
    min_ratio_top: float = ANCHOR_BM25_MIN_RATIO_TOP,
) -> Dict[str, Any]:
    """Doppio controllo deterministico entita-valore su frasi sorgente.

    1) BM25 lessicale sulle frasi sorgente (copertura IDF + rapporto col top).
    2) Verifica stessa frase oggetto / attributo / valore.
    3) Gate di relazione (negazione, condizione, tempo, limite, esempio,
       legamento soggetto-valore): esito dichiarato in meta["relation"].
    """
    policy = _anchor_policy(k1, b, min_idf_coverage, min_ratio_top)
    val_clean = _strip_md_edge(str(value or "").strip())
    obj_toks, attr_toks = _split_oggetto_attributo(query, locator=locator)
    q_toks = list(dict.fromkeys(obj_toks + attr_toks))
    base: Dict[str, Any] = {
        "query": str(query or ""),
        "value": val_clean,
        "verified": False,
        "bm25_ok": False,
        "same_sentence_ok": False,
        "bm25_score": 0.0,
        "bm25_top_score": 0.0,
        "bm25_ratio": 0.0,
        "idf_coverage": 0.0,
        "object_tokens": obj_toks,
        "attribute_tokens": attr_toks,
        "missing_object": list(obj_toks),
        "missing_attribute": list(attr_toks),
        "matched_sentence": "",
        "sentences_total": 0,
        "reason": "",
        "relation": {"ok": False, "reason": "", "failed": []},
        "policy": policy,
    }
    if not val_clean or _norm_sep(val_clean) in _ANCHOR_SKIP_VALUES:
        base["verified"] = True
        base["reason"] = "valore_skip"
        return base
    if not q_toks:
        base["verified"] = True
        base["reason"] = "nessun_termine_query"
        return base
    frasi = _split_frasi_ancoraggio(source)
    base["sentences_total"] = len(frasi)
    if not frasi:
        base["reason"] = "sorgente_vuota"
        return base
    docs_tokens = [_ANCHOR_TOK_RE.findall(f.casefold()) for f in frasi]
    # BM25 uses content tokens + underscore-friendly norms
    docs_space_norms = [" ".join(f.replace("_", " ").casefold().split()) for f in frasi]
    scores, idf, total_idf = _bm25_frasi(q_toks, docs_tokens, docs_space_norms, k1=k1, b=b)
    top_score = max(scores) if scores else 0.0
    base["bm25_top_score"] = round(top_score, 6)

    cand_indices = [i for i, f in enumerate(frasi) if _val_in_frase(val_clean, f)]
    if not cand_indices:
        base["reason"] = "valore_assente_in_frasi_sorgente"
        return base

    best_info: Optional[Dict[str, Any]] = None
    best_rank = None
    for idx in cand_indices:
        s_set = set(docs_tokens[idx])
        s_snorm = docs_space_norms[idx]
        missing_obj = [t for t in obj_toks if not _anchor_term_matches(t, s_set, s_snorm)]
        missing_attr = [t for t in attr_toks if not _anchor_term_matches(t, s_set, s_snorm)]
        same_ok = (not missing_obj) and (not missing_attr)
        matched_idf = sum(idf[t] for t in q_toks if _anchor_term_matches(t, s_set, s_snorm))
        idf_cov = (matched_idf / total_idf) if total_idf > 0 else 0.0
        sc = scores[idx]
        ratio = (sc / top_score) if top_score > 0 else 0.0
        bm25_ok = (sc > 0.0) and (idf_cov >= min_idf_coverage) and (ratio >= min_ratio_top)
        rel = _verifica_relazione_ancoraggio(frasi[idx], val_clean, query, obj_toks, attr_toks)
        rel_ok = rel["ok"]
        verified = bm25_ok and same_ok and rel_ok
        rank = (1 if verified else 0, 1 if rel_ok else 0, 1 if same_ok else 0, 1 if bm25_ok else 0, idf_cov, sc)
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_info = {
                "verified": verified,
                "bm25_ok": bm25_ok,
                "same_sentence_ok": same_ok,
                "bm25_score": round(sc, 6),
                "bm25_ratio": round(ratio, 6),
                "idf_coverage": round(idf_cov, 6),
                "missing_object": missing_obj,
                "missing_attribute": missing_attr,
                "matched_sentence": frasi[idx],
                "relation": rel,
            }
    assert best_info is not None
    base.update(best_info)
    if base["verified"]:
        base["reason"] = "ancoraggio_verificato"
    elif not base["bm25_ok"] and not base["same_sentence_ok"]:
        base["reason"] = "bm25_e_stessa_frase_falliti"
    elif not base["same_sentence_ok"]:
        base["reason"] = "stessa_frase_oav_fallita"
    elif not base["relation"]["ok"]:
        base["reason"] = "relazione_non_dimostrata:" + base["relation"]["reason"]
    else:
        base["reason"] = "bm25_fallito"
    return base


def verifica_ancoraggio_n1(
    text: str,
    query: str,
    source: Any,
    *,
    k1: float = ANCHOR_BM25_K1,
    b: float = ANCHOR_BM25_B,
    min_idf_coverage: float = ANCHOR_BM25_MIN_IDF_COVERAGE,
    min_ratio_top: float = ANCHOR_BM25_MIN_RATIO_TOP,
) -> Tuple[str, Dict[str, Any]]:
    """Verifica le righe ``N<k>: <valore>`` di una risposta Matrioska finale.

    Ogni riga il cui legame entita-valore non supera il doppio controllo
    (BM25 + stessa frase O-A-V) viene sostituita con ``N<k>: NOT FOUND``.
    Le righe senza prefisso ``N<k>:`` (es. header [LEAF ...] o prosa) restano
    intatte.

    Tri-state (non e' un controllo di ancoraggio, non conta in checked_count):
    una riga ``N<k>: `` vuota/solo etichetta e' riscritta ``N<k>: MISSING_FIELD``
    con entry status="missing_field"; un'assenza dichiarata (NOT FOUND/MISSING/
    NONE/NULL, registro estensibile) resta invariata con entry
    status="not_found_declared", result="NOT FOUND". Conteggi additivi in meta:
    ``missing_field_count``, ``not_found_declared_count``.
    """
    policy = _anchor_policy(k1, b, min_idf_coverage, min_ratio_top)
    cleaned_q = _clean_anchor_query(query)
    raw_targets = _targets_deterministic(query) if query else []
    target_map: Dict[str, Tuple[Optional[str], str]] = {}
    for i, tg in enumerate(raw_targets, 1):
        loc, ask = _target_pair(tg)
        target_map[f"N{i}"] = (loc if loc != ask else None, ask)
    # Tri-state anche senza termini query: silenzio/assenza dichiarata non
    # sono controlli di ancoraggio, non servono termini per classificarli.
    no_terms = not cleaned_q and not target_map

    lines = str(text or "").splitlines()
    out_lines: List[str] = []
    entries: List[Dict[str, Any]] = []
    checked = verified = rejected = 0
    missing_fields = not_found_decls = 0
    for ln in lines:
        tri = _ancoraggio_riga_tristate(ln)
        if tri is not None:
            new_ln, tri_entry = tri
            out_lines.append(new_ln)
            entries.append(tri_entry)
            if tri_entry["status"] == "missing_field":
                missing_fields += 1
            else:
                not_found_decls += 1
            continue
        if no_terms:
            out_lines.append(ln)
            continue
        m = _ANCHOR_N_LINE_RE.match(ln)
        if not m:
            out_lines.append(ln)
            continue
        lead, label, _num, sep, raw_val = m.groups()
        val_norm = _norm_sep(_strip_md_edge(raw_val))
        if not val_norm or val_norm in _ANCHOR_SKIP_VALUES:
            out_lines.append(ln)
            continue
        loc, tg_q = target_map.get(label, (None, cleaned_q or str(query or "")))
        if not _tokens_ancoraggio(tg_q) and not (loc and _tokens_ancoraggio(loc)):
            out_lines.append(ln)
            continue
        res = verifica_ancoraggio_valore(
            raw_val, tg_q, source, locator=loc,
            k1=k1, b=b, min_idf_coverage=min_idf_coverage, min_ratio_top=min_ratio_top,
        )
        checked += 1
        entry = dict(res)
        entry["label"] = label
        if res["verified"]:
            verified += 1
            entry["result"] = raw_val.strip()
            out_lines.append(ln)
        else:
            rejected += 1
            entry["result"] = "NOT FOUND"
            out_lines.append(f"{lead}{label}{sep}NOT FOUND")
        entries.append(entry)

    meta = {
        "enabled": True,
        "applied": checked > 0,
        "method": "bm25+same_sentence_oav+relation",
        "policy": policy,
        "checked_count": checked,
        "verified_count": verified,
        "rejected_count": rejected,
        "replaced_with_not_found": rejected,
        "missing_field_count": missing_fields,
        "not_found_declared_count": not_found_decls,
        "entries": entries,
        "reason": ("nessun_termine_query" if no_terms else
                   "verificato" if checked > 0 else "nessuna_riga_N_valore"),
    }
    ultimo_ancoraggio.clear()
    ultimo_ancoraggio.update(meta)
    new_text = "\n".join(out_lines)
    if str(text or "").endswith("\n") and not new_text.endswith("\n"):
        new_text += "\n"
    return new_text, meta


_TARGET_LINE = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(.+?)\s*$")
_TARGET_PAIR = re.compile(r"^([A-Za-z0-9_]+)\s*\(([^()]+)\)\s*:\s*(.+)$")


def _targets_deterministic(question: str) -> List[Any]:
    """Elenco dei target gia' scritto nella domanda: Python lo legge, niente modello.

    Righe elenco ("- ", "* ", "1.", "1)") diventano target; una riga
    "ID (ancora): richiesta" diventa la coppia (ancora, richiesta).

    Politica dichiarata (punto 07u, voce 6.9), non misura: item da
    TARGET_ITEM_MIN a TARGET_ITEM_MAX caratteri, massimo TARGET_MAX target
    (le coppie ancora/richiesta non hanno filtro lunghezza, come sempre).
    Gli scarti sono contati e dichiarati in ``ultimo_target`` (ricevuti/tenuti/
    scartati per lunghezza o numero): scartato != assente. La scansione
    continua oltre il tetto solo per contare gli scarti: la lista restituita
    e' identica a quella storica.
    """
    out: List[Any] = []
    righe_elenco, coppie, scartati_lunghezza, scartati_numero = 0, 0, 0, 0
    for ln in str(question or "").splitlines():
        m = _TARGET_LINE.match(ln)
        if not m:
            continue
        righe_elenco += 1
        item = m.group(1).strip()
        p = _TARGET_PAIR.match(item)
        if p:
            coppie += 1
            if len(out) >= TARGET_MAX:
                scartati_numero += 1
                continue
            out.append((p.group(2).strip(), p.group(3).strip()))
        elif TARGET_ITEM_MIN <= len(item) <= TARGET_ITEM_MAX:
            if len(out) >= TARGET_MAX:
                scartati_numero += 1
                continue
            out.append(item)
        else:
            scartati_lunghezza += 1
    ultimo_target.clear()
    ultimo_target.update({
        "sorgente": "deterministico",
        "ricevuti": righe_elenco, "tenuti": len(out),
        "scartati_lunghezza": scartati_lunghezza, "scartati_numero": scartati_numero,
        "coppie": coppie,
        "item_min": TARGET_ITEM_MIN, "item_max": TARGET_ITEM_MAX,
        "target_max": TARGET_MAX,
    })
    return out


def _stepwise_dir() -> Optional[Path]:
    try:
        env = os.environ.get("BOCCONCINI_CACHE")
        base = Path(env) if env else Path.home() / ".cache" / "bocconcini"
        return base / "stepwise"
    except Exception:
        return None


# Registri whitelist estensibili (tuple di nomi, nessun tetto fisso): quali
# attributi del client e quali campi del profilo cambiano i risultati e quindi
# entrano nell'identita' del checkpoint. Mai api_key o altri segreti, mai
# vars(client) in blocco.
_STEPWISE_CLIENT_CONFIG_ATTRS = (
    "n_ctx", "cognitive_limit", "ctx_margin", "auto_reduce", "auto_reduce_mode",
    "auto_max_tokens", "spill", "spill_chars", "document_guarantee",
    "max_output_chars", "max_reasoning_chars",
)
_STEPWISE_PROFILE_IDENTITY_FIELDS = (
    "usable_budget", "chars_per_token", "answer_tokens",
    "window_max_chars", "windows_per_target",
)


def _stepwise_normalize_base_url(base_url) -> Optional[str]:
    """base_url canonica per l'identita': scheme/host minuscoli, userinfo,
    query e fragment rimossi. I segreti (userinfo) non entrano mai
    nell'identita'/checkpoint/meta. URL non interpretabile => None dichiarato."""
    if base_url is None:
        return None
    raw = str(base_url).strip()
    if not raw:
        return None
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(raw)
        if not parts.netloc and "@" in raw.split("/", 1)[0]:
            # Senza scheme "//" l'userinfo finirebbe nel path: riparsa come authority.
            parts = urlsplit("//" + raw)
        host = (parts.hostname or "").lower()
        if ":" in host:
            host = "[%s]" % host
        if parts.port is not None:
            host = "%s:%d" % (host, parts.port)
        return urlunsplit((parts.scheme.lower(), host, parts.path, "", ""))
    except ValueError:
        return None


def _stepwise_client_identity(client, profile=None, client_id=None) -> Dict[str, Any]:
    """Identita' dichiarata del client per il manifest v2 del checkpoint.

    Pura, deterministica, JSON-serializzabile, whitelist estensibile:
    versione Bocconcini, tipo client, modello (``model`` o ``_model_seen``;
    ignoto => None dichiarato, mai inventato), base_url normalizzata senza
    userinfo/query/fragment, attributi di configurazione che cambiano i
    risultati (solo se presenti, mai segreti), campi del profilo che cambiano
    i risultati, e identita' esterna dichiarata via ``client_id``. Cio' che sta
    fuori dal processo non e' visibile da qui: ``client_id`` e' una
    dichiarazione, non una prova di cio' che il server esegue davvero.
    """
    from .ram_guard import _identity_value
    cls = type(client)
    model = getattr(client, "model", None) or getattr(client, "_model_seen", None) or None
    config = {name: _identity_value(getattr(client, name))
              for name in _STEPWISE_CLIENT_CONFIG_ATTRS if hasattr(client, name)}
    prof: Dict[str, Any] = {}
    if isinstance(profile, dict):
        prof = {name: _identity_value(profile[name])
                for name in _STEPWISE_PROFILE_IDENTITY_FIELDS if name in profile}
    return {
        "bocconcini_version": __version__,
        "client_type": "%s.%s" % (cls.__module__, cls.__qualname__),
        "model": _identity_value(model),
        "base_url": _stepwise_normalize_base_url(getattr(client, "base_url", None)),
        "config": config,
        "profile": prof,
        "declared": _identity_value(client_id) if client_id is not None else None,
    }


def _stepwise_manifest_base(documento, question, targets, max_tokens, window,
                            per_target, temperature, output_max=None) -> Dict[str, Any]:
    """Campi storici del manifest, condivisi da id v2 e id legacy."""
    return {"doc": hashlib.sha256(str(documento).encode("utf-8", "replace")).hexdigest(),
            "question": str(question),
            "targets": [list(t) if isinstance(t, (tuple, list)) else t for t in targets],
            "max_tokens": max_tokens, "window": window, "per_target": per_target,
            "temperature": temperature, "output_max": output_max}


def _stepwise_legacy_job_id(documento, question, targets, max_tokens, window,
                            per_target, temperature, output_max=None) -> str:
    """Id storico (manifest v1, senza identita' client): formula esatta
    pre-fix, usata SOLO per rilevare checkpoint legacy, mai per riprenderli."""
    manifest = _stepwise_manifest_base(documento, question, targets, max_tokens,
                                       window, per_target, temperature, output_max)
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False)
                          .encode("utf-8", "replace")).hexdigest()[:24]


def _stepwise_job_id(documento, question, targets, max_tokens, window, per_target,
                     temperature, output_max=None, client_identity=None) -> str:
    """Manifest v2: campi storici + manifest_version + identita' client.
    Stessi ingressi => stesso id; ogni differenza di identita' (modello,
    versione, configurazione, profilo, dichiarato) => id diverso, quindi un
    checkpoint scritto da un altro modello/config non viene mai ripreso."""
    manifest = _stepwise_manifest_base(documento, question, targets, max_tokens,
                                       window, per_target, temperature, output_max)
    manifest["manifest_version"] = 2
    manifest["client"] = client_identity
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False)
                          .encode("utf-8", "replace")).hexdigest()[:24]


def _checkpoint_status(load: str = "not_started") -> Dict[str, Any]:
    """Fabbrica pura dello stato checkpoint dichiarato in meta.

    save_ok parte False (nessun salvataggio riuscito dichiarato): diventa True
    solo dopo un salvataggio riuscito e torna False a ogni errore, che viene
    aggiunto a save_errors (tipo + messaggio), mai ingoiato. La lista e'
    limitata solo dai salvataggi tentati dal run stesso, nessun tetto fisso.
    identity parte None (ritorni anticipati): diventa il dict identita' del
    client appena il profilo e' noto, anche a checkpoint disabilitato.
    """
    return {"enabled": False, "load": load, "load_error": None,
            "save_ok": False, "save_errors": [], "quarantined_path": None,
            "identity": None}


def _checkpoint_early_status() -> Dict[str, Any]:
    """Stato per i ritorni anticipati: il checkpoint non e' mai partito."""
    disabled = os.environ.get("BOCCONCINI_NO_CHECKPOINT") == "1"
    return _checkpoint_status("disabled" if disabled else "not_started")


def _quarantine_checkpoint(cp_path: Path) -> Tuple[Optional[str], Optional[str]]:
    """Sposta il checkpoint corrotto a lato preservandone i byte.

    Nome deterministico: nome originale + hash sha256 del contenuto (se il
    contenuto non e' leggibile, timestamp ns). Se il nome esiste gia' (stesso
    contenuto gia' quarantato) si aggiunge il timestamp ns: nessuna collisione,
    nessun tetto di tentativi. Ritorna (percorso_quarantena, errore): su errore
    il file corrotto NON viene toccato.
    """
    try:
        try:
            suffix = hashlib.sha256(cp_path.read_bytes()).hexdigest()[:16]
        except OSError:
            suffix = str(time.time_ns())
        dest = cp_path.with_name(cp_path.name + ".corrupt-" + suffix)
        if dest.exists():
            dest = cp_path.with_name(dest.name + "-" + str(time.time_ns()))
        cp_path.rename(dest)
        return str(dest), None
    except Exception as exc:
        return None, "%s: %s" % (type(exc).__name__, exc)


def ask_stepwise(client, documento: str, question: str, *, targets=None,
                 max_tokens: Optional[int] = None, window: Optional[int] = None, per_target: Optional[int] = None,
                 temperature: float = TEMPERATURA_STEPWISE, output_max: Optional[int] = None,
                 client_id=None) -> Dict[str, Any]:
    """One target at a time, each in a FRESH context. Python keeps the findings.

    ``temperature`` default TEMPERATURA_STEPWISE (0.0): politica di qualita'
    dichiarata (punto07p 4.1), non una misura.

    ``output_max`` keyword pubblico (None o int > 0, validato subito con
    ValueError prima di ogni chiamata modello): passato a entrambe le chiamate
    finestre, puo' solo abbassare il cap derivato da answer_tokens/room, mai
    alzarlo. Entra nel manifest del checkpoint: cap diversi non si mescolano.
    meta["ask_windows"] = dict(ultimo_ask_windows) in tutti i ritorni dopo le
    chiamate finestre (found/NOT FOUND/stopped); nei ritorni non fattibile e'
    {"cap_applicato": False, "sorgente_output_max": "non_chiamato"} (scelta
    dichiarata: cap non applicato, modello mai chiamato).

    Tri-state per target: meta["target_status"] (lista in ordine target di
    {"label", "target", "status", "reason"}) distingue il silenzio del modello
    (risposta vuota/etichetta senza campo => "missing_field", resa come
    "N<k>: MISSING_FIELD") dall'assenza dichiarata ("not_found_declared", resa
    come NOT FOUND) dal valore trovato ("found"); altri stati onesti:
    "ungrounded_rejected", "no_windows", "not_processed". Precedenza tra
    batch/supplemento: found > not_found_declared > ungrounded_rejected >
    missing_field. Conteggi additivi in ogni ritorno:
    meta["missing_field_count"], meta["not_found_declared_count"].

    The model never has to remember what it already did: every sub-task starts
    with an empty history and sees only the verbatim windows for ITS target.
    The answers accumulate outside the model, so nothing is ever evicted.

    Deterministic parents where possible: the target list is read from the
    question when it is already enumerated there, and the final synthesis is
    Python re-rendering the grounded values (no model copy call). Every
    completed target is checkpointed atomically (ram_guard); a strong error
    (connection/http/server/overflow) cuts the run at once and returns the
    grounded findings so far with meta["stopped"], and an identical later call
    resumes an INTERRUPTED run from the checkpoint (a completed run is marked
    complete and never replayed). BOCCONCINI_NO_CHECKPOINT=1 disables it.

    Checkpoint errors are DECLARED, never silent: every return carries
    meta["checkpoint_status"] = {"enabled", "load" (absent/resumed/complete/
    mismatch/corrupt/disabled/setup_error/not_started), "load_error",
    "save_ok", "save_errors" (one entry per failed save, type + message),
    "quarantined_path", "identity"}. A failed save is logged (logger
    "bocconcini") and recorded, the run continues with its in-memory findings.
    A corrupt checkpoint is quarantined (renamed aside, bytes preserved)
    before a fresh one is written; if the quarantine rename fails, saving is
    disabled for this run and the corrupt file is left untouched.

    Checkpoint IDENTITY (manifest v2): the job id includes the model, the
    Bocconcini version, the client configuration, the result-affecting profile
    fields and the declared ``client_id``. An unknown model is declared None,
    never invented; an external model behind a generic wrapper is not visible
    from here and must be DECLARED via ``client_id=`` (e.g. "modello-x:v2").
    The identity is a declaration, not proof of what the server actually runs.
    It is recorded in meta["checkpoint_status"]["identity"] (also when
    checkpointing is disabled; early non-fattibile returns may carry None) and
    in every checkpoint save ("client_identity", "manifest_version": 2). An
    incomplete checkpoint is resumed ONLY if job id, total parts AND stored
    client identity all match; a missing or different stored identity is
    declared load="mismatch" and the run proceeds fresh. Legacy checkpoints
    (pre-fix manifest, no identity) are declared load="mismatch", their bytes
    are preserved untouched, they are never resumed, and the fresh run writes
    the new-identity checkpoint. Secrets never enter the identity: base_url is
    normalized with userinfo/query/fragment stripped and api_key is never read.
    """
    output_max = _valida_output_max(output_max)
    low = documento.lower()
    # 1 messaggio = prompt singolo per batch di finestre (chat_full senza system).
    _p = matrioska_profile(client, n_messages=1)
    # Identita' dichiarata del client (manifest v2): modello/versione/config/
    # profilo/client_id entrano nel job id, un checkpoint di un altro modello
    # o configurazione non viene mai ripreso in silenzio.
    identity = _stepwise_client_identity(client, profile=_p, client_id=client_id)
    if not _p.get("fattibile", True):
        return {"text": "", "meta": {"targets": [], "label_map": {}, "findings": [],
                                     "sub_calls": 0, "biggest_prompt_chars": 0,
                                     "found_count": 0, "not_found_count": 0, "ungrounded_count": 0,
                                     "target_status": [], "missing_field_count": 0, "not_found_declared_count": 0,
                                     "synth_tokens": 0, "supplement_calls": 0, "repair_calls": 0,
                                     "synth_valid": False, "fattibile": False,
                                     "stopped": "non fattibile: " + _p.get("motivo", ""),
                                     "ask_windows": {"cap_applicato": False, "sorgente_output_max": "non_chiamato"},
                                     "checkpoint_resumed": 0, "checkpoint_path": None,
                                     "checkpoint_status": _checkpoint_early_status()}}
    # 6.10: nessun fallback 2000/12: valori espliciti del chiamante sempre
    # rispettati; campo profilo None/mancante senza parametro => non fattibile
    # dichiarato con i nomi dei campi, modello NON chiamato.
    if max_tokens is None:
        max_tokens = _p.get("answer_tokens")
    if window is None:
        window = _p.get("window_max_chars")
    if per_target is None:
        per_target = _p.get("windows_per_target")
    mancanti = [(campo, param) for campo, param, val in (
        ("answer_tokens", "max_tokens", max_tokens),
        ("window_max_chars", "window", window),
        ("windows_per_target", "per_target", per_target)) if val is None]
    if mancanti:
        return {"text": "", "meta": {"targets": [], "label_map": {}, "findings": [],
                                     "sub_calls": 0, "biggest_prompt_chars": 0,
                                     "found_count": 0, "not_found_count": 0, "ungrounded_count": 0,
                                     "target_status": [], "missing_field_count": 0, "not_found_declared_count": 0,
                                     "synth_tokens": 0, "supplement_calls": 0, "repair_calls": 0,
                                     "synth_valid": False, "fattibile": False,
                                     "stopped": ("non fattibile: il profilo non fornisce %s; "
                                                 "passare %s espliciti o un client calibrato"
                                                 % (", ".join(c for c, _ in mancanti),
                                                    ", ".join(p for _, p in mancanti))),
                                     "ask_windows": {"cap_applicato": False, "sorgente_output_max": "non_chiamato"},
                                     "checkpoint_resumed": 0, "checkpoint_path": None,
                                     "checkpoint_status": _checkpoint_early_status()}}
    if int(per_target) < 1 or int(window) < 1:
        return {"text": "", "meta": {"targets": [], "label_map": {}, "findings": [],
                                     "sub_calls": 0, "biggest_prompt_chars": 0,
                                     "found_count": 0, "not_found_count": 0, "ungrounded_count": 0,
                                     "target_status": [], "missing_field_count": 0, "not_found_declared_count": 0,
                                     "synth_tokens": 0, "supplement_calls": 0, "repair_calls": 0,
                                     "synth_valid": False, "fattibile": False,
                                     "stopped": ("non fattibile: windows_per_target=%s, window_max_chars=%s "
                                                 "(usable_budget=%s): nessuna finestra presentabile"
                                                 % (per_target, window, _p.get("usable_budget"))),
                                     "ask_windows": {"cap_applicato": False, "sorgente_output_max": "non_chiamato"},
                                     "checkpoint_resumed": 0, "checkpoint_path": None,
                                     "checkpoint_status": _checkpoint_early_status()}}
    if targets:
        # Target del chiamante: nessun filtro storico, nulla scartato qui.
        targets = list(targets)
        ultimo_target.clear()
        ultimo_target.update({"sorgente": "chiamante", "ricevuti": len(targets),
                              "tenuti": len(targets),
                              "scartati_lunghezza": 0, "scartati_numero": 0})
    else:
        # Genitore deterministico: se la domanda elenca gia' i punti, Python
        # li legge; il modello serve solo quando l'elenco non c'e'.
        # (evidenza in ultimo_target, scritta da _targets_deterministic)
        targets = _targets_deterministic(question)
    if not targets:
        # 6.9: max_tokens e filtri da costanti dichiarate; gli scarti sono
        # contati e dichiarati in ultimo_target, mai persi in silenzio.
        r = client.chat_full(prompt=("List the distinct items to find in this request, "
                                     "one per line, no numbering, no explanation.\nRequest: "
                                     + question), max_tokens=TARGET_MODELLO_MAX_TOKENS, temperature=TEMPERATURA_STEPWISE, continua=False)
        righe = [re.sub(r"^\d+[\.\)\-]\s*", "", ln).strip(" -\t.") for ln in (r.text or "").splitlines()]
        validi = [x for x in righe if TARGET_MODELLO_ITEM_MIN <= len(x) <= TARGET_MODELLO_ITEM_MAX]
        targets = validi[:TARGET_MAX]
        ultimo_target.clear()
        ultimo_target.update({
            "sorgente": "modello",
            "ricevuti": len(righe), "tenuti": len(targets),
            "scartati_lunghezza": len(righe) - len(validi),
            "scartati_numero": len(validi) - len(targets),
            "item_min": TARGET_MODELLO_ITEM_MIN, "item_max": TARGET_MODELLO_ITEM_MAX,
            "target_max": TARGET_MAX, "max_tokens_modello": TARGET_MODELLO_MAX_TOKENS,
        })
    targets = list(targets)
    findings, calls, biggest = [], 0, 0
    # Tri-state per target: label -> (status, reason); cls_by_label accumula
    # le classificazioni delle risposte modello su primo passaggio+supplemento
    # (precedenza: found > not_found_declared > ungrounded_rejected > missing_field).
    statuses = {}
    cls_by_label = {}
    first_pass_windows = {}
    evidence = {}
    ungrounded = []
    anchor_events = []
    _tl=[_LEGGI,_CERCA,_SFOGLIA]+([_LEGGI_RAMO] if getattr(client,"spill",False) else [])
    # 6.10: room reale, nessun pavimento 64: se non entra nessuna
    # finestra, non fattibile dichiarato con i numeri, modello non chiamato.
    room=_p["usable_budget"]+furniture_tokens(client,_tl)-furniture_tokens(client,[])-int(max_tokens)
    if room < 1:
        return {"text": "", "meta": {"targets": targets, "label_map": {}, "findings": [],
                                     "sub_calls": 0, "biggest_prompt_chars": 0,
                                     "found_count": 0, "not_found_count": 0, "ungrounded_count": 0,
                                     "target_status": [], "missing_field_count": 0, "not_found_declared_count": 0,
                                     "target_status": _stepwise_target_status(targets, {}),
                                     "missing_field_count": 0, "not_found_declared_count": 0,
                                     "synth_tokens": 0, "supplement_calls": 0, "repair_calls": 0,
                                     "synth_valid": False, "fattibile": False,
                                     "stopped": ("non fattibile: room reale %d token < 1 "
                                                 "(usable_budget=%s, max_tokens=%s): nessuna finestra presentabile"
                                                 % (room, _p.get("usable_budget"), max_tokens)),
                                     "ask_windows": {"cap_applicato": False, "sorgente_output_max": "non_chiamato"},
                                     "checkpoint_resumed": 0, "checkpoint_path": None,
                                     "checkpoint_status": _checkpoint_early_status()}}
    rc=int(room*_p["chars_per_token"])
    # Paragraph separator as found in THIS document: blank line, else newline
    par_sep = "\n\n" if "\n\n" in documento else "\n"
    # Checkpoint foglia: ogni target completato e' salvato atomicamente; una
    # chiamata identica riprende da dove si era interrotta (errore forte incluso).
    cp_path, completed_t, job_id = None, {}, ""
    resumed = 0
    stopped = ""
    cp_status = _checkpoint_early_status()
    cp_status["identity"] = identity
    if os.environ.get("BOCCONCINI_NO_CHECKPOINT") != "1":
        try:
            from .ram_guard import load_checkpoint
            job_id = _stepwise_job_id(documento, question, targets, max_tokens, window, per_target, temperature, output_max,
                                      client_identity=identity)
            cdir = _stepwise_dir()
            if cdir is None:
                raise RuntimeError("directory checkpoint non determinabile (_stepwise_dir)")
            cp_path = cdir / (job_id + ".json")
        except Exception as exc:
            cp_path, completed_t, job_id = None, {}, ""
            cp_status["load"] = "setup_error"
            cp_status["load_error"] = "%s: %s" % (type(exc).__name__, exc)
            log.warning("ask_stepwise: setup checkpoint fallito: %s", cp_status["load_error"])
        else:
            cp_status["enabled"] = True
            try:
                old = load_checkpoint(cp_path)
            except Exception as exc:
                old = None
                cp_status["load"] = "corrupt"
                cp_status["load_error"] = "%s: %s" % (type(exc).__name__, exc)
                log.warning("ask_stepwise: checkpoint corrotto (%s): %s", cp_path, cp_status["load_error"])
                qpath, qerr = _quarantine_checkpoint(cp_path)
                cp_status["quarantined_path"] = qpath
                if qerr is not None:
                    # Quarantena fallita: niente salvataggi, il file corrotto
                    # non viene sovrascritto (i byte restano al chiamante).
                    cp_status["enabled"] = False
                    cp_status["load_error"] += "; quarantena fallita: " + qerr
                    log.warning("ask_stepwise: quarantena checkpoint fallita (%s): %s", cp_path, qerr)
            if old is None:
                if cp_status["load"] != "corrupt":
                    cp_status["load"] = "absent"
                    # Checkpoint legacy (manifest v1 senza identita'): se il
                    # file al vecchio id esiste, mismatch dichiarato, byte
                    # preservati, mai ripreso; il run riparte da zero.
                    legacy_path = cdir / (_stepwise_legacy_job_id(
                        documento, question, targets, max_tokens, window,
                        per_target, temperature, output_max) + ".json")
                    if legacy_path.exists():
                        cp_status["load"] = "mismatch"
                        cp_status["load_error"] = (
                            "checkpoint legacy senza identita' modello/client (%s): "
                            "non ripreso, byte preservati" % legacy_path)
            elif old.get("complete"):
                cp_status["load"] = "complete"
            elif old.get("job_id") != job_id or int(old.get("total_parts") or 0) != len(targets):
                cp_status["load"] = "mismatch"
            elif old.get("client_identity") != identity:
                # Identita' memorizzata assente o diversa (modello/versione/
                # config/profilo/dichiarato): mai ripreso, run fresco.
                cp_status["load"] = "mismatch"
                cp_status["load_error"] = (
                    "checkpoint senza identita' client: non ripreso"
                    if "client_identity" not in old else
                    "identita' client del checkpoint diversa da quella corrente: non ripreso")
            else:
                cp_status["load"] = "resumed"
                completed_t = dict(old.get("completed_parts") or {})
                calls = int(old.get("calls") or 0)
                biggest = int(old.get("biggest") or 0)

    def _save_t(done=False):
        if cp_path is None or not cp_status["enabled"]:
            return
        try:
            from .ram_guard import save_checkpoint
            save_checkpoint(cp_path, {"job_id": job_id, "total_parts": len(targets),
                                      "completed_parts": completed_t,
                                      "calls": calls, "biggest": biggest,
                                      "complete": bool(done),
                                      "manifest_version": 2,
                                      "client_identity": identity})
        except Exception as exc:
            msg = "%s: %s" % (type(exc).__name__, exc)
            cp_status["save_ok"] = False
            cp_status["save_errors"].append(msg)
            log.warning("ask_stepwise: salvataggio checkpoint fallito (%s): %s", cp_path, msg)
        else:
            if not cp_status["save_errors"]:
                cp_status["save_ok"] = True

    def _mark(label):
        completed_t[label] = {
            "findings": [list(f) for f in findings if f[0] == label],
            "evidence": [[l, v, e] for (l, v), e in evidence.items() if l == label],
            "ungrounded": [list(u) for u in ungrounded if u[0] == label],
            "anchor_events": [dict(e) for e in anchor_events if e.get("label") == label],
            "windows": sorted(first_pass_windows.get(label, set())),
        }
        _save_t()

    def _check_and_record(label, tg_key, gv, src_wins, loc):
        kept_vals = []
        loc_arg = loc if loc and loc != tg_key else None
        for atomic in [x.strip() for x in str(gv).split("\n") if x.strip()]:
            ares = verifica_ancoraggio_valore(atomic, tg_key, documento, locator=loc_arg)
            ev = dict(ares)
            ev["label"] = label
            if ares["verified"]:
                ev["result"] = atomic
                kept_vals.append(atomic)
            else:
                ev["result"] = "NOT FOUND"
                ungrounded.append((label, tg_key, atomic))
            anchor_events.append(ev)
        if kept_vals:
            joined = "\n".join(kept_vals)
            findings.append((label, tg_key, joined))
            evidence.setdefault((label, joined), _evidence_for(joined, src_wins, loc))
        else:
            findings.append((label, tg_key, "NOT FOUND"))

    for idx, tg in enumerate(targets, 1):
        label = f"N{idx}"
        entry = completed_t.get(label)
        if isinstance(entry, dict):
            findings.extend(tuple(f) for f in entry.get("findings") or [])
            for ev in entry.get("evidence") or []:
                evidence.setdefault((ev[0], ev[1]), ev[2])
            ungrounded.extend(tuple(u) for u in entry.get("ungrounded") or [])
            anchor_events.extend(dict(e) for e in entry.get("anchor_events") or [])
            first_pass_windows[label] = set(entry.get("windows") or [])
            statuses[label] = _stepwise_stato_da_findings(label, findings, ungrounded)
            # La dichiarazione persistita partecipa alla precedenza tra
            # passaggi: un supplemento vuoto non cancella un NOT FOUND salvato.
            cls_by_label[label] = ["found" if statuses[label][0] in ("found", "ungrounded_rejected")
                                   else statuses[label][0]]
            resumed += 1
            continue
        locator, asked = _target_pair(tg)
        q = locator.lower().strip()
        wins = _find_windows(documento, low, q, window, max_tokens, rc, per_target, par_sep)
        qa = asked.lower().strip()
        if qa != q:
            wins = _merge_rr(wins, _find_windows(documento, low, qa, window, max_tokens, rc, per_target, par_sep))
        if not wins:
            findings.append((label, asked, "NOT FOUND"))
            statuses[label] = ("no_windows", "nessuna finestra del documento per il target")
            _mark(label)
            continue
        wins = list(dict.fromkeys(wins))
        if q in low or qa in low:
            wins = _score_windows(wins, qa, cap=per_target)
        else:
            wins = wins[:per_target]  # ordine di punteggio parziale, non riordinare
        first_pass_windows[label] = set(wins)  # cap must not split a score tie
        # Nessun dedup qui: Python informa il modello di TUTTE le finestre,
        # il modello decide cosa usare con contesto completo
        # Count by ACTUAL lengths, not nominal: if windows are smaller than expected,
        # more of them fit in rc.
        # B2: nessun taglio delle finestre oltre rc qui. Tagliarle
        # buttava quelle finali, dove sta il valore condizionato.
        # _ask_windows() le divide in batch da room token: piu' chiamate
        # solo quando serve, nessuna finestra persa.
        registry=[f"{lab} ({k}): {v}" for lab,k,v in findings if v and v.strip() and v not in ("NOT FOUND", _MISSING_FIELD)]
        try:
            v,n,g=_ask_windows(client,wins,asked,question,max_tokens,temperature,room,registry,locator=locator,output_max=output_max)
        except ModelError as exc:
            if getattr(exc, "kind", "") not in _STRONG_ERROR_KINDS:
                raise
            # Taglio errore forte: server giu'/errore HTTP => stop subito.
            # I target gia' completati restano nel checkpoint e nei findings.
            stopped = "error: %s: %s" % (exc.kind, exc)
            break
        calls+=n;biggest=max(biggest,g)
        cls_batch = []
        for tg_key, val in v:
            cls = _classifica_risposta_modello(val)
            cls_batch.append(cls)
            if cls != "found":
                # Silenzio/assenza dichiarata: nessun valore da radicare. Le
                # parole dell'etichetta stanno nel documento, ma un'etichetta
                # senza campo non e' una risposta con contenuto.
                continue
            gv = _grounded_value(val, wins)
            if gv:
                _check_and_record(label, tg_key, gv, wins, locator)
            else:
                ungrounded.append((label, tg_key, val))
        cls_by_label[label] = cls_batch
        statuses[label] = _stepwise_stato_target(label, findings, cls_batch)
        _stepwise_sentinella(label, asked, findings, statuses[label][0])
        _mark(label)

    # Filter NOT FOUND and present only found values
    # Coverage-aware supplement: retry ONLY the labels with no grounded value.
    # The precise channel gets the whole budget: that is what differs from the
    # union pass, where a long anchor window could crowd it out.
    have = {lab for lab, _k, _v in findings if _v not in ("NOT FOUND", _MISSING_FIELD) and _v.strip()}
    supp = 0
    for idx, tg in enumerate(targets, 1):
        if stopped:
            break
        label = f"N{idx}"
        if label in have:
            continue
        _loc, asked = _target_pair(tg)
        qa = asked.lower().strip()
        if qa == _loc.lower().strip():
            continue  # identical channel already covered (with scoring) in the first pass
        w2 = _find_windows(documento, low, qa, window, max_tokens, rc, per_target, par_sep)  # B2: niente pack, le finestre vanno tutte in _ask_windows
        if not w2 or set(w2) <= first_pass_windows.get(label, set()):
            continue  # stesse finestre gia scandite: ripeterle e solo costo
        registry2=[f"{lab} ({k}): {v}" for lab,k,v in findings if v and v.strip() and v not in ("NOT FOUND", _MISSING_FIELD)]
        try:
            v2, n2, g2 = _ask_windows(client, w2, asked, question, max_tokens, temperature, room, registry2,locator=_loc,output_max=output_max)
        except ModelError as exc:
            if getattr(exc, "kind", "") not in _STRONG_ERROR_KINDS:
                raise
            stopped = "error: %s: %s" % (exc.kind, exc)
            break
        calls += n2; biggest = max(biggest, g2); supp += 1
        cls_batch = []
        for tg_key, val in v2:
            cls = _classifica_risposta_modello(val)
            cls_batch.append(cls)
            if cls != "found":
                continue
            gv = _grounded_value(val, w2)
            if gv:
                _check_and_record(label, tg_key, gv, w2, _loc)
            else:
                ungrounded.append((label, tg_key, val))
        # Precedenza tra passaggi: found vince su tutto; un NOT FOUND esplicito
        # in un passaggio qualsiasi batte i batch vuoti; missing_field solo se
        # ogni risposta e' stata vuota/etichetta senza campo.
        cls_all = cls_by_label.get(label, []) + cls_batch
        cls_by_label[label] = cls_all
        statuses[label] = _stepwise_stato_target(label, findings, cls_all)
        _stepwise_sentinella(label, asked, findings, statuses[label][0])
        _mark(label)

    found = [(lab, k, v) for lab, k, v in findings
             if v not in ("NOT FOUND", _MISSING_FIELD) and v.strip() != ""]
    found=list(dict.fromkeys(found))
    target_status = _stepwise_target_status(targets, statuses)
    missing_field_count = sum(1 for e in target_status if e["status"] == "missing_field")
    not_found_declared_count = sum(1 for e in target_status if e["status"] == "not_found_declared")
    # Run senza errori: checkpoint marcato complete (mai riprodotto).
    # Run tagliato da errore forte: resta incompleto, la prossima chiamata riprende.
    _save_t(not stopped)
    anchor_verified = sum(1 for e in anchor_events if e.get("verified"))
    anchor_rejected = sum(1 for e in anchor_events if not e.get("verified"))
    anchor_meta = {
        "enabled": True,
        "applied": bool(anchor_events),
        "method": "bm25+same_sentence_oav+relation",
        "policy": _anchor_policy(ANCHOR_BM25_K1, ANCHOR_BM25_B, ANCHOR_BM25_MIN_IDF_COVERAGE, ANCHOR_BM25_MIN_RATIO_TOP),
        "checked_count": len(anchor_events),
        "verified_count": anchor_verified,
        "rejected_count": anchor_rejected,
        "replaced_with_not_found": anchor_rejected,
        "entries": anchor_events,
    }
    if not found:
        # Silenzio del modello: la riga MISSING_FIELD deve restare visibile,
        # mai un "NOT FOUND" piatto che lo confonderebbe con assenza dichiarata.
        nf_text = (_fallback_synth(found, targets, statuses)
                   if missing_field_count else "NOT FOUND")
        return {"text": nf_text, "meta": {"targets": list(targets), "label_map": {f"N{i}": t for i, t in enumerate(targets, 1)}, "findings": findings,
                                               "sub_calls": calls, "biggest_prompt_chars": biggest,
                                               "found_count": 0, "not_found_count": len(targets),
                                               "ungrounded_count": len(ungrounded),
                                               "target_status": target_status,
                                               "missing_field_count": missing_field_count,
                                               "not_found_declared_count": not_found_declared_count,
                                               "stopped": stopped, "checkpoint_resumed": resumed,
                                               "ask_windows": dict(ultimo_ask_windows),
                                               "entity_anchoring": anchor_meta,
                                               "checkpoint_path": str(cp_path) if cp_path else None,
                                               "checkpoint_status": cp_status}}

    righe, missing = _synth_rows(targets, found, evidence, statuses)
    not_found_count = len(missing)

    # Sintesi DETERMINISTICA (genitore senza modello quando possibile).
    # I valori sono gia' radicati e validati da Python: _fallback_synth li
    # rende in "N1: valore / N2: MISSING" senza perdita. Il vecchio compito
    # di COPIA affidato al modello aggiungeva 1-2 chiamate e il rischio di
    # deragliamento (meta-testo inglese) senza aggiungere informazione:
    # ora la risposta e' il draft stesso, nessuna chiamata, nessuna repair.
    text = _fallback_synth(found, targets, statuses)
    synth_valid, synth_call, repair_calls = True, 0, 0
    _pf = matrioska_profile(client, n_messages=1)
    _pt = int(len(text) / _pf["chars_per_token"]) + furniture_tokens(client, [])
    synth_tokens = max(1, min(_pf["answer_tokens"], _pf["usable_budget"] - _pt))
    return {"text": text, "meta": {"targets": list(targets), "label_map": {f"N{i}": t for i, t in enumerate(targets, 1)}, "findings": findings,
                                    "sub_calls": calls + synth_call + repair_calls, "biggest_prompt_chars": biggest,
                                    "found_count": len(found), "not_found_count": not_found_count, "ungrounded_count": len(ungrounded), "synth_tokens": synth_tokens, "supplement_calls": supp, "repair_calls": repair_calls, "synth_valid": synth_valid,
                                    "target_status": target_status,
                                    "missing_field_count": missing_field_count,
                                    "not_found_declared_count": not_found_declared_count,
                                    "stopped": stopped, "checkpoint_resumed": resumed,
                                    "ask_windows": dict(ultimo_ask_windows),
                                    "entity_anchoring": anchor_meta,
                                    "checkpoint_path": str(cp_path) if cp_path else None,
                                    "checkpoint_status": cp_status}}


def matrioska_profile(client=None, chars_per_token=None, n_messages=None, politica=None):
    """Raw measurements + derived profile, every field with formula/inputs/provenance.

    "grezzo" holds the measurements actually used (sorgente/timestamp), reusing
    client.profilo_grezzo() when available (zero cost, no probes). "derivato"
    describes EVERY derived field: formula, ingressi, provenienza
    (misurato/dichiarato/politica/assente) and stato. The flat fields keep their
    names for existing callers, without hidden clamps.

    No silent fallbacks: without client/n_ctx/cognitive the window is UNKNOWN
    (raw None, fattibile False), never derived from 1200. Overhead is the real
    measured per-message cost or assente (no fallback 8, no clamp 0..64);
    reserve = furniture + overhead * n_messages, where n_messages is the real
    message count declared by the calling path (None = not declared: the
    missing components are listed in derivato["reserve"]). cpt keeps a measured
    value above 3.2; physical validation is finite >0 and bool is never a
    measure: an invalid hw measure is discarded and declared, an invalid
    explicit chars_per_token raises ValueError. window_max_chars is a TOKEN
    budget (usable//window_token_divisore, declared policy) converted with
    the measured/declared cpt; without a valid cpt it is None (declared
    infeasible for ask_stepwise unless window is explicit), never usable*2
    with an implicit cpt. leaf_max_chars is likewise None without cpt.
    max_facts/max_children/max_hops/max_calls/windows_per_target grow with
    usable; their coefficients are named PROFILO_* POLICY defaults until
    calibra_navigazione provides the measured curve, overridable per call
    via politica={...} (validated, provenance in politica_profilo/derivato).
    leaf_coeff = (usable - answer - usable//10) / usable, no clamp, no
    64-token floor, no 0.35 fallback: leaf_room <= 0 is non fattibile.
    """
    import os
    pol, pol_src = _valida_politica_profilo(politica)
    raw = None
    cog = None
    n_ctx = 0
    hw = {}
    source = "assente"
    pg = {}
    if client is not None:
        try:
            info = client._info()
            n_ctx = int(info.get("n_ctx") or 0)
        except Exception:
            info = {}
        try:
            hw = dict(client._hw())
        except Exception:
            hw = {}
        if callable(getattr(client, "profilo_grezzo", None)):
            try:
                pg = client.profilo_grezzo()
            except Exception:
                pg = {}
    frazione_ctx = getattr(client, "ctx_margin", CTX_MARGIN)
    if os.environ.get("BOCCONCINI_NO_COGNITIVE") == "1":
        raw = finestra_utilizzabile(n_ctx, frazione_politica=frazione_ctx)["usable"] if n_ctx else None
        source = "n_ctx" if n_ctx else "assente"
    else:
        try:
            cog = client._cog_stored()
        except Exception:
            cog = None
        try:
            wb = int(client.working_budget(reserve=0))
            if cog:
                raw, source = wb, "cognitive"
            elif n_ctx:
                raw, source = wb, "n_ctx"
            else:
                raw, source = None, "assente"
        except Exception:
            raw = finestra_utilizzabile(n_ctx, frazione_politica=frazione_ctx)["usable"] if n_ctx else None
            source = "n_ctx" if n_ctx else "assente"

    # Overhead: real measured per-message cost, no fallback 8, no clamp 0..64.
    ovh_ts = hw.get("ts")
    if "msg_overhead" not in hw:
        overhead, ovh_src = None, "assente"
    else:
        overhead = float(hw["msg_overhead"])
        if overhead < 0:
            overhead, ovh_src = None, "assente (scarto: misura negativa)"
        elif overhead > 64.0:
            ovh_src = "misurato_degradato"
        else:
            ovh_src = "misurato"

    # cpt: measured value stays as-is (a measure > 3.2 is NOT cut); physical
    # validation finite >0, bool never a measure. Invalid hw measure ->
    # discarded and declared; invalid explicit parameter -> ValueError.
    # Without valid cpt: chars_per_token keeps the declared 3.2 estimate for
    # token estimation only, but window_max_chars/leaf_max_chars are None.
    cpt_scarto = ""
    if chars_per_token is not None:
        cpt_raw = _cpt_valido(chars_per_token)
        if cpt_raw is None:
            raise ValueError("chars_per_token=%r non valido (numero finito > 0, "
                             "bool non e' una misura)" % (chars_per_token,))
        cpt_src = "dichiarato (parametro)"
    elif "cpt" in hw:
        cpt_raw = _cpt_valido(hw["cpt"])
        if cpt_raw is None:
            cpt_scarto = "cpt hw=%r scartato (validazione fisica: finito > 0, bool mai misura)" % (hw["cpt"],)
            cpt_src = "assente (scarto)"
        else:
            cpt_src = "misurato"
    else:
        cpt_raw, cpt_src = None, "assente"
    if cpt_raw is None:
        cpt = 3.2
        cpt_prov = "dichiarato (default stima estimate_tokens; window/leaf chars None senza cpt)"
    else:
        cpt, cpt_prov = cpt_raw, cpt_src

    n_msg = None if n_messages is None else max(0, int(n_messages))
    tl = [_LEGGI, _CERCA, _SFOGLIA] + ([_LEGGI_RAMO] if getattr(client, "spill", False) else [])
    furn = furniture_tokens(client, tl)
    msg_part = int(overhead * n_msg) if (overhead is not None and n_msg is not None) else 0
    reserve = furn + msg_part
    reserve_parziale = overhead is None or n_msg is None

    if raw is None:
        usable = index_budget = max_facts = row_cost = max_children = None
        answer_tokens = leaf_tokens = leaf_chars = None
        max_hops = max_calls = windows_per_target = window_max_chars = window_max_tokens = None
        leaf_coeff = None
        fattibile = False
        motivo = ("profilo sconosciuto: nessuna finestra misurata o dichiarata "
                  "(client assente o senza n_ctx/cognitivo); nessun fallback 1200")
    else:
        usable = int(raw) - reserve
        index_budget = usable // pol["index_divisore"]
        # token/fatto e row_base+row_per_fatto*fatti sono POLITICA dichiarata
        # (nessuna misura per-fatto disponibile qui): niente minimo inventato.
        max_facts = max(0, index_budget // pol["token_per_fatto"])
        row_cost = pol["row_base"] + pol["row_per_fatto"] * max_facts
        max_children = max(0, index_budget // row_cost) if row_cost > 0 else 0
        answer_tokens = usable // pol["answer_divisore"]
        # Coefficiente derivato, non fisso: spazio reale dopo risposta e
        # margine usable//10 (frazione politica dichiarata, niente
        # pavimento 64). Niente clamp 0.10..0.85, niente 0.35 se usable 0:
        # leaf_room <= 0 resta negativo/zero e fattibile=False sotto.
        # RAM puo' ridurlo nel router da picco/budget veri (punto06).
        leaf_room = usable - answer_tokens - usable // pol["margine_divisore"]
        leaf_coeff = (leaf_room / usable) if usable else None
        leaf_tokens = int(usable * leaf_coeff) if leaf_coeff is not None else None
        leaf_chars = int(leaf_tokens * cpt_raw) if (leaf_tokens is not None and cpt_raw is not None) else None
        # Politica dichiarata in attesa della curva di calibra_navigazione (0.5):
        # crescono con usable, calano sotto i vecchi minimi su finestra piccola.
        max_hops = max(0, pol["hops_base"] + usable // pol["hops_divisore"])
        max_calls = max(0, pol["calls_base"] + usable // pol["calls_divisore"])
        windows_per_target = max(0, usable // pol["windows_divisore"])
        # Budget finestra in TOKEN (politica) x cpt misurato/dichiarato.
        window_max_tokens = max(0, usable // pol["window_token_divisore"])
        window_max_chars = (int(window_max_tokens * cpt_raw)
                            if cpt_raw is not None else None)
        fattibile = usable > 0 and answer_tokens > 0 and (leaf_tokens or 0) > 0
        motivo = ""
        if not fattibile:
            motivo = ("spazio reale insufficiente: raw=%d - reserve=%d = usable=%d; "
                      "answer_tokens=%s, leaf_tokens=%s" % (int(raw), reserve, usable, answer_tokens, leaf_tokens))

    def _d(valore, formula, ingressi, provenienza, stato="ok", **extra):
        d = {"valore": valore, "formula": formula, "ingressi": ingressi,
             "provenienza": provenienza, "stato": stato}
        d.update(extra)
        return d

    stato_finestra = "ok" if fattibile else ("sconosciuto" if raw is None else "non fattibile")
    raw_prov = "misurato" if source == "cognitive" else ("dichiarato (n_ctx * ctx_margin %s)" % frazione_ctx if source == "n_ctx" else "assente")
    reserve_ingressi = {
        "furniture_tokens": furn,
        "overhead_per_messaggio": {"valore": overhead, "provenienza": ovh_src},
        "numero_messaggi": {"valore": n_msg, "provenienza": "dichiarato dal percorso" if n_msg is not None else "assente (percorso non dichiarato)"},
        "componente_messaggi": msg_part,
    }
    derivato = {
        "raw_window": _d(raw, "working_budget(reserve=0) se cognitivo/n_ctx noto; int(n_ctx * ctx_margin %s) con BOCCONCINI_NO_COGNITIVE; altrimenti assente" % frazione_ctx,
                         {"n_ctx": n_ctx, "cognitive_limit": cog, "source": source}, raw_prov, stato_finestra),
        "reserve": _d(reserve, "furniture_tokens(client, strumenti) + int(overhead * numero_messaggi)",
                      reserve_ingressi, "dichiarato (calcolato)",
                      "parziale" if reserve_parziale else "ok",
                      componenti_mancanti=[k for k, v in (("overhead", overhead), ("numero_messaggi", n_msg)) if v is None]),
        "usable_budget": _d(usable, "raw_window - reserve", {"raw_window": raw, "reserve": reserve},
                            "dichiarato (calcolato)", stato_finestra),
        "index_budget": _d(index_budget, "usable_budget // index_divisore (politica dichiarata, configurabile)", {"usable_budget": usable, "index_divisore": pol["index_divisore"], "politica_sorgente": pol_src}, "politica", stato_finestra),
        "max_facts_per_summary": _d(max_facts, "max(0, index_budget // token_per_fatto); token_per_fatto = politica dichiarata configurabile, nessuna misura per-fatto disponibile",
                                    {"index_budget": index_budget, "token_per_fatto": pol["token_per_fatto"], "politica_sorgente": pol_src}, "politica",
                                    "non fattibile per fatti" if max_facts == 0 else stato_finestra,
                                    degradazione="prepara_albero_ricco/prepare_matrioska_tree: blocco fatti saltato, i fatti restano nel testo del ramo su disco" if max_facts == 0 else None),
        "row_cost": _d(row_cost, "row_base + row_per_fatto * max_facts_per_summary (politica dichiarata configurabile)", {"max_facts_per_summary": max_facts, "row_base": pol["row_base"], "row_per_fatto": pol["row_per_fatto"], "politica_sorgente": pol_src}, "politica", stato_finestra),
        "max_children": _d(max_children, "max(0, index_budget // row_cost)", {"index_budget": index_budget, "row_cost": row_cost}, "politica",
                           "non fattibile per figli" if max_children == 0 else stato_finestra,
                           degradazione="prepara_albero_ricco/prepare_matrioska_tree: TreeError dichiarato (servono >=2 figli per contenitore per ridurre i livelli); router: un nodo per gruppo (force_model)" if max_children is not None and max_children < 2 else None),
        "answer_tokens": _d(answer_tokens, "usable_budget // answer_divisore (politica dichiarata, configurabile)", {"usable_budget": usable, "answer_divisore": pol["answer_divisore"], "politica_sorgente": pol_src}, "politica", stato_finestra),
        "leaf_coeff": _d(leaf_coeff, "(usable - answer - usable//10) / usable; niente clamp 0.10..0.85, niente pavimento 64, None se usable 0",
                         {"usable_budget": usable, "answer_tokens": answer_tokens,
                          "margine": usable // pol["margine_divisore"] if usable else None,
                          "margine_divisore": pol["margine_divisore"], "politica_sorgente": pol_src}, "politica", stato_finestra),
        "leaf_max_tokens": _d(leaf_tokens, "int(usable_budget * leaf_coeff)", {"usable_budget": usable, "leaf_coeff": leaf_coeff}, "politica", stato_finestra),
        "leaf_max_chars": _d(leaf_chars, "int(leaf_max_tokens * cpt misurato/dichiarato); None senza cpt valido", {"leaf_max_tokens": leaf_tokens, "chars_per_token": cpt_raw, "cpt_sorgente": cpt_src}, "dichiarato (calcolato)" if cpt_raw is not None else "assente",
                             stato_finestra if cpt_raw is not None else "non fattibile per foglia in caratteri: cpt assente/scartato"),
        "max_hops": _d(max_hops, "max(0, hops_base + usable_budget // hops_divisore) - politica configurabile in attesa della curva calibra_navigazione",
                       {"usable_budget": usable, "hops_base": pol["hops_base"], "hops_divisore": pol["hops_divisore"], "politica_sorgente": pol_src}, "politica", stato_finestra),
        "max_calls": _d(max_calls, "max(0, calls_base + usable_budget // calls_divisore) - politica configurabile in attesa della curva calibra_navigazione",
                        {"usable_budget": usable, "calls_base": pol["calls_base"], "calls_divisore": pol["calls_divisore"], "politica_sorgente": pol_src}, "politica", stato_finestra),
        "windows_per_target": _d(windows_per_target, "max(0, usable_budget // windows_divisore) - politica dichiarata configurabile",
                                 {"usable_budget": usable, "windows_divisore": pol["windows_divisore"], "politica_sorgente": pol_src}, "politica",
                                 "non fattibile per retrieval" if windows_per_target == 0 else stato_finestra,
                                 degradazione="ask_stepwise: non fattibile dichiarato (nessuna finestra presentabile)" if windows_per_target == 0 else None),
        "window_max_chars": _d(window_max_chars, "int(window_token * cpt misurato/dichiarato); window_token = usable_budget // window_token_divisore (politica configurabile); None senza cpt valido, mai usable*2",
                               {"usable_budget": usable, "window_token": window_max_tokens,
                                "window_token_divisore": pol["window_token_divisore"],
                                "chars_per_token": cpt_raw, "cpt_sorgente": cpt_src,
                                "politica_sorgente": pol_src},
                               "politica (budget token) + cpt " + cpt_src if cpt_raw is not None else "assente (cpt)",
                               stato_finestra if cpt_raw is not None else "non fattibile per finestra: cpt assente/scartato",
                               degradazione=None if cpt_raw is not None else "ask_stepwise: non fattibile dichiarato senza window esplicito; calibrare cpt o passare chars_per_token/window"),
        "chars_per_token": _d(cpt, "misura hw grezza (nessun clamp superiore 3.2); validazione fisica finito > 0, bool mai misura; default dichiarato 3.2 solo per stima token se assente/scartata (window/leaf chars None)",
                              {"cpt_misurato": cpt_raw, "parametro": chars_per_token}, cpt_prov,
                              "ok" if cpt_raw is not None else "default dichiarato", scarto=cpt_scarto or None),
    }
    grezzo = {
        "raw_window": {"valore": raw, "sorgente": raw_prov, "timestamp": (pg.get("finestra_cognitiva") or {}).get("timestamp")},
        "n_ctx": {"valore": n_ctx or None, "sorgente": "misurato" if n_ctx else "assente", "timestamp": None},
        "cognitive_limit": {"valore": cog, "sorgente": "misurato" if cog else "assente", "timestamp": (pg.get("finestra_cognitiva") or {}).get("timestamp")},
        "msg_overhead": {"valore": overhead, "sorgente": ovh_src, "timestamp": ovh_ts},
        "cpt": {"valore": cpt_raw, "sorgente": cpt_src, "timestamp": ovh_ts},
        "numero_messaggi": {"valore": n_msg, "sorgente": "dichiarato dal percorso" if n_msg is not None else "assente (percorso non dichiarato)", "timestamp": None},
        "furniture_tokens": {"valore": furn, "sorgente": "dichiarato (calcolato: regole + strumenti, esatto se tokenizer)", "timestamp": None},
    }
    if pg:
        grezzo["profilo_grezzo"] = pg
    return {
        "source": source, "n_ctx": n_ctx, "cognitive_limit": cog,
        "fattibile": bool(fattibile), "motivo": motivo,
        "raw_window": raw, "reserve": reserve, "usable_budget": usable,
        "index_budget": index_budget, "max_children": max_children,
        "max_facts_per_summary": max_facts, "leaf_max_tokens": leaf_tokens, "leaf_coeff": leaf_coeff,
        "leaf_max_chars": leaf_chars, "answer_tokens": answer_tokens,
        "max_hops": max_hops, "max_calls": max_calls,
        "chars_per_token": float(cpt),
        "windows_per_target": windows_per_target,
        "window_max_chars": window_max_chars, "window_max_tokens": window_max_tokens,
        "politica_profilo": dict(pol, sorgente=pol_src),
        "row_cost": row_cost,
        "grezzo": grezzo, "derivato": derivato,
    }


def prepare_matrioska_tree(document, session, tree=None, client=None,
                           max_children=None, leaf_max_chars=None,
                           leaf_max_tokens=None, max_facts_per_summary=None):
    """Build a hierarchical (matrioska) tree adapting to the model cognitive budget."""
    if tree is None:
        tree = DocTree()
    profile = matrioska_profile(client) if client is not None else {}
    if client is not None and not profile.get("fattibile", True):
        raise TreeError("albero non fattibile: %s" % (profile.get("motivo") or "profilo sconosciuto"))
    # Nessun fallback numerico silenzioso (niente 8/1500/500/6): ogni valore
    # viene dal chiamante (politica dichiarata) o dal profilo misurato.
    # Client assente + parametri espliciti completi: funziona come prima.
    # Un solo valore mancante: TreeError che elenca TUTTI i mancanti.
    campi = {"max_children": max_children, "leaf_max_chars": leaf_max_chars,
             "leaf_max_tokens": leaf_max_tokens, "max_facts_per_summary": max_facts_per_summary}
    for nome in campi:
        if campi[nome] is None:
            campi[nome] = profile.get(nome)
    mancanti = [nome for nome, val in campi.items() if val is None]
    if mancanti:
        raise TreeError("albero non fattibile: campi mancanti: %s (client %s). "
                        "Passarli espliciti come parametri oppure usare un client "
                        "calibrato il cui profilo li fornisca."
                        % (", ".join(mancanti),
                           "assente" if client is None else "con campo profilo None"))
    max_children = int(campi["max_children"])
    leaf_max_chars = int(campi["leaf_max_chars"])
    leaf_max_tokens = int(campi["leaf_max_tokens"])
    max_facts_per_summary = int(campi["max_facts_per_summary"])
    # Minimo 2 figli: invariante strutturale dichiarato, non tetto numerico:
    # un contenitore con 1 figlio non riduce i livelli dell'albero.
    if max_children < 2:
        raise TreeError("albero non fattibile: max_children=%s (index_budget=%s, row_cost=%s): "
                        "un contenitore deve ospitare >=2 figli per ridurre i livelli. %s"
                        % (max_children, profile.get("index_budget"), profile.get("row_cost"),
                           profile.get("motivo") or "l'indice non ospita abbastanza figli"))
    if leaf_max_chars < 1 or leaf_max_tokens < 1:
        raise TreeError("albero non fattibile: leaf_max_chars=%s, leaf_max_tokens=%s. %s"
                        % (leaf_max_chars, leaf_max_tokens,
                           profile.get("motivo") or "spazio reale insufficiente per una foglia"))
    # min_chars: derivato dichiarato dal tetto foglia (1/8, stessa politica dei
    # percorsi in client.py); pavimento 1 = minimo strutturale di iter_chunks.
    # overlap=0: scelta strutturale dichiarata, le foglie coprono il documento
    # senza duplicare testo.
    chunks = split_text(document, name="document.txt", kind="text",
                        max_chars=leaf_max_chars, max_tokens=leaf_max_tokens,
                        min_chars=max(1, leaf_max_chars // 8), overlap=0)
    all_facts = trova_fatti(document)
    fact_counts = {}
    for f in all_facts:
        fact_counts[f["tipo"]] = fact_counts.get(f["tipo"], 0) + 1
    signal_rank = {t: i for i, t in enumerate(sorted(fact_counts, key=lambda t: (fact_counts[t], t)))}
    leaves = []
    # id -> (prima foglia, ultima foglia, primo char, ultimo char) coperti dal nodo
    spans: Dict[str, Tuple[int, int, int, int]] = {}
    for i, ch in enumerate(chunks):
        node_id = "leaf_%04d" % i
        meta = etichetta(ch.text, name="document.txt")
        chunk_facts = ["%s:%s" % (f['tipo'], f['valore']) for f in all_facts if ch.start <= f['pos'] < ch.end]
        chunk_facts.sort(key=lambda v: signal_rank.get(v.split(":", 1)[0], 99))
        summary = meta["summary"]
        if chunk_facts and int(max_facts_per_summary) > 0:
            visible = chunk_facts[:max_facts_per_summary]
            block = "KEY -> " + ", ".join(visible)
            resto = len(chunk_facts) - len(visible)
            if resto: block += " (+%d more in branch)" % resto
            summary = block + (" | " + summary if summary else "")
        leaves.append(DocNode(id=node_id, label="Section %d (chars %d-%d)" % (i, ch.start, ch.end),
                              summary=summary, text=ch.text, tokens=ch.token_count_estimate(), children=[]))
        spans[node_id] = (i, i, ch.start, ch.end)
    current_level = leaves
    level_num = 0
    while len(current_level) > max_children:
        level_num += 1
        next_level = []
        for gidx, i in enumerate(range(0, len(current_level), max_children)):
            group = current_level[i:i + max_children]
            lo, _, clo, _ = spans[group[0].id]
            _, hi, _, chi = spans[group[-1].id]
            container_id = "cont_L%d_%03d_%04d-%04d" % (level_num, gidx, lo, hi)
            container_label = "Container level %d, group %d: leaves %d-%d (chars %d-%d)" % (
                level_num, gidx, lo, hi, clo, chi)
            spans[container_id] = (lo, hi, clo, chi)
            container_facts = []
            for child in group:
                if "KEY -> " in child.summary:
                    fact_block = child.summary.split("KEY -> ")[1].split(" | ")[0]
                    facts = [f.strip() for f in re.split(r",\s*(?=[A-Za-zÀ-ÿ_]+:)", fact_block) if f.strip()]
                    container_facts.extend(facts)
            fact_counter = Counter(container_facts)
            unique_facts = list(fact_counter.keys())
            unique_facts.sort(key=lambda v: signal_rank.get(v.split(":", 1)[0], 99))
            container_summary = ""
            if unique_facts and int(max_facts_per_summary) > 0:
                visible = unique_facts[:max_facts_per_summary]
                visible_with_counts = [f"{v} ({fact_counter[v]}x)" if fact_counter[v] > 1 else v for v in visible]
                block = "KEY -> " + ", ".join(visible_with_counts)
                resto = len(unique_facts) - len(visible)
                if resto: block += " (+%d more in sub-branches)" % resto
                container_summary = block
            container = DocNode(id=container_id, label=container_label, summary=container_summary,
                                text="", tokens=sum(c.tokens for c in group), children=group)
            next_level.append(container)
        current_level = next_level
    tree.save(session, current_level)
    return tree, session


def _read_cap(client, msgs, tt, budget, answer, pages, cpt):
    # Cap reale in caratteri: puo' essere <= 0, il consumatore dichiara
    # la lettura rimandata invece di ricevere un pavimento inventato.
    room = int(budget) - _client_prompt_tokens(client, msgs, tt, cpt) - max(0, int(answer))
    return int(room / max(1, int(pages)) * float(cpt))


def _tools_tokens(client, tools):
    if not tools:
        return 0
    s = json.dumps(tools, ensure_ascii=False)
    return int(getattr(client,"_exact_content",lambda x:0)(s) or estimate_tokens(s, "json", getattr(client, "_hw", lambda: {})().get("cpt")))


def _budget_vista(budget: int, cpt: float, tools_tokens: int, max_tokens: int, read_tokens: int, row_tokens: int) -> int:
    """Calculate vista budget from real components.
    
    Vista shows only metadata (id, label, summary, token count), not branch content.
    Content is loaded on demand via leggi_nodo, so read_tokens is NOT subtracted here.
    Eviction handles context pressure when branches are read.
    
    Equation: budget - rules_tokens - tools_tokens - answer_reserve
    """
    rules_chars = len(_REGOLE)
    rules_tokens = max(1, int(rules_chars / cpt))
    
    # Vista budget excludes read_tokens: vista shows metadata only
    return max(int(row_tokens), budget - rules_tokens - tools_tokens - max_tokens)

def _split_to_room(text, room):
    """Split text into contiguous pieces with estimate_tokens(piece) <= room.

    Prefers sentence/newline boundaries, then whitespace boundaries, falling
    back to a hard cut. Concatenating the pieces preserves ``text`` verbatim.
    If a single character alone exceeds ``room``, it is emitted intact so
    nothing is dropped and iteration always terminates.
    """
    if not text:
        return [text]
    pieces = []
    pos, length = 0, len(text)
    while pos < length:
        if estimate_tokens(text[pos:]) <= room:
            pieces.append(text[pos:])
            break
        if estimate_tokens(text[pos:pos + 1]) > room:
            pieces.append(text[pos:pos + 1])
            pos += 1
            continue
        lo, hi = pos + 1, length
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if estimate_tokens(text[pos:mid]) <= room:
                lo = mid
            else:
                hi = mid - 1
        max_end = lo
        min_cut = pos + max(1, (max_end - pos) // 2)
        chunk = text[pos:max_end]
        cut = max_end
        # 1) Confine di frase o a capo (mantiene punteggiatura/spazi a sinistra).
        sent_cut = 0
        for m in re.finditer(r'(?:\n+|[.!?;]+\s+)', chunk):
            end = pos + m.end()
            if end >= min_cut:
                sent_cut = end
        if sent_cut:
            cut = sent_cut
        elif max_end < length and not text[max_end].isspace():
            # 2) Confine whitespace (mantiene lo spazio sul pezzo di sinistra).
            for i in range(max_end - 1, pos, -1):
                if text[i].isspace():
                    cut = i + 1
                    break
        pieces.append(text[pos:cut])
        pos = cut
    return pieces

def _fit_batches(wins, room):
    """Pack windows into batches that fit room tokens. Nothing is dropped.

    When room <= 0, returns one window per batch (declared safe fallback: no
    splitting, no infinite loop, nothing dropped). When room > 0, each batch
    satisfies sum(estimate_tokens(p)) <= room, except for an indivisible single
    character that alone exceeds room (e.g. non-ASCII with room == 1), which is
    isolated in its own batch.
    """
    if room <= 0:
        return [[w] for w in wins]
    out, cur, used = [], [], 0
    for w in wins:
        n = estimate_tokens(w)
        parts = (w,) if n <= room else _split_to_room(w, room)
        for p in parts:
            pn = n if len(parts) == 1 else estimate_tokens(p)
            if cur and used + pn > room:
                out.append(cur); cur, used = [], 0
            cur.append(p); used += pn
    if cur:
        out.append(cur)
    return out

def _tok_path():
    return Path(os.environ.get('BOCCONCINI_CACHE',str(Path.home()/'.cache'/'bocconcini')))/'token_costs.json'
def _tok_read():
    try: return json.loads(_tok_path().read_text('utf-8')).get('entries',{})
    except Exception: return {}
def _tok_store(k,v):
    try:
        p=_tok_path(); p.parent.mkdir(parents=True,exist_ok=True)
        d={'version':1,'entries':_tok_read()}; d['entries'][k]=int(v)
        t=p.with_suffix('.tmp'); t.write_text(json.dumps(d),'utf-8'); os.replace(t,p)
    except Exception: pass
def furniture_tokens(client,tools):
    import hashlib
    s=json.dumps(tools,ensure_ascii=False)
    try: k=client._hw_key()
    except Exception: k=''
    k+='|'+hashlib.blake2b((_REGOLE+'\x00'+s).encode('utf-8','replace'),digest_size=8).hexdigest()
    e=_tok_read().get(k)
    if e is not None: return int(e)
    try: r=client._exact_content(_REGOLE); q=client._exact_content(s)
    except Exception: r=q=None
    if r is not None and q is not None:
        _tok_store(k,int(r)+int(q)); return int(r)+int(q)
    return estimate_tokens(_REGOLE)+estimate_tokens(s,'json')

def _tree_depth(roots):
    """Maximum depth measured from the tree structure; no model calls."""
    seen=set(); stack=[(r,1) for r in roots]; best=0
    while stack:
        n,d=stack.pop(); nid=str(n.get("id",""))
        if nid in seen: continue
        seen.add(nid); best=max(best,d)
        stack.extend((c,d+1) for c in (n.get("children") or []))
    return best
