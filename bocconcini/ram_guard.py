"""Guardia RAM zero dipendenze per esecuzione adattiva a pezzi con checkpoint atomici.

Funzionalita principali:
- Lettura di /proc/meminfo (memoria disponibile e swap), /proc/self/status (VmRSS)
  e, se presente e leggibile, PSI memoria (/proc/pressure/memory).
- Lettura della RAM concessa via cgroup v2 (memory.max/memory.current) o v1
  (memory.limit_in_bytes/memory.usage_in_bytes): il budget usa
  min(mem_available, quota_residua se nota). Quota non leggibile = fallback
  /proc/meminfo dichiarato; su Android il limite di processo non leggibile
  non viene inventato.
- Lock multi-processo atomico ("una REM sola") basato su flock POSIX (senza unlink
  del file di lock al rilascio, con rilascio automatico del kernel su crash).
- Stima prudenziale del picco di memoria di una foglia da token prompt/output e
  coefficiente appreso aggiornabile tramite osservazioni reali.
- Decisione adattiva tra esecuzione intera ("intera"), divisione in 2 tempi
  ("2_tempi") o in piu pezzi ("piu_pezzi") combinando RAM e PSI, senza mai
  troncare l'input. Budget <= 0 o overhead che non entra: piano NON
  FATTIBILE dichiarato (fattibile=False), salvo degrado scelto
  esplicitamente dal chiamante (consenti_degrado=True).
- Prior vs misura separati: i default di LeafCostModel e PlannerConfig sono
  PRIOR/POLITICA dichiarati (sorgente nel piano), mai presentati come misura;
  i campioni osservati sono conservati grezzi, senza clamp che nasconda
  picchi reali (un valore fuori dalle soglie di sospetto e' dichiarato
  sospetto, non tagliato).
- Salvataggio atomico del checkpoint dopo ogni pezzo completato.
- Ripresa dopo interruzione con intento write-ahead: un pezzo avviato ma non
  completato (effetto esterno ambiguo) non viene mai rieseguito in silenzio.
  Di default stop dichiarato (CheckpointError); con on_pending si riconcilia,
  con worker_idempotent=True si ripete il worker con la stessa idempotency_key.
- Unione deterministica e priva di duplicati dei riferimenti prodotti dai pezzi.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
import errno
try:
    import fcntl
except ImportError:  # pragma: no cover - fallback solo su piattaforme non POSIX
    fcntl = None  # type: ignore[assignment]
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, TypeVar

T = TypeVar("T")

SCHEMA_VERSION = 1
DEFAULT_MEMINFO_PATH = "/proc/meminfo"
DEFAULT_STATUS_PATH = "/proc/self/status"
DEFAULT_PSI_MEMORY_PATH = "/proc/pressure/memory"
# --- Politica dichiarata (punto 07y): valori storici invariati, non misure ---

# 8.6 Split testo: finestra di ricerca del confine naturale attorno al taglio
# ideale = max(1, min(SPLIT_CONFINE_MAX_CHARS, lunghezza_parte // SPLIT_CONFINE_DIVISORE)).
# 64 caratteri e divisore 4 sono politica locale dichiarata; il minimo 1 e'
# strutturale (mai finestra nulla). Evidenza: attributo ultimo_split_confine.
SPLIT_CONFINE_MAX_CHARS = 64
SPLIT_CONFINE_DIVISORE = 4

# 8.7 Lock REM: politica host dichiarata, non misura.
# Poll 0.05 s = passo di attesa tra i tentativi (valore storico invariato).
DEFAULT_LOCK_POLL_INTERVAL_SECONDS = 0.05
# Timeout default 0.0: nel codice storico 0 = NESSUNA attesa (fail-fast,
# LockAlreadyHeldError immediato al primo conflitto), NON attesa infinita.
# Comportamento invariato (punto 07y: nessun cambio a default); la scheda
# descriveva 0 come attesa infinita: discrepanza dichiarata per Lumo.
# Un timeout > 0 esplicito del chiamante abilita l'attesa fino a scadenza (stop).
LOCK_TIMEOUT_DEFAULT_SECONDS = 0.0

# 8.8 Formato id congelato (idempotenza): troncamenti hex di SHA-256, non tetti
# risorsa. 12 hex = 48 bit (part_id), 24 hex = 96 bit (job_id): collisioni
# possibili ma dichiarate; id/checkpoint esistenti restano validi.
HASH_PAYLOAD_ID_HEX = 12
HASH_JOB_ID_HEX = 24

_UNIT_MULTIPLIERS: dict[str, int] = {
    "": 1,
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
}

_PROC_KV_RE = re.compile(r"^([A-Za-z0-9_()]+):\s+(\d+)(?:\s+([A-Za-z]+))?\s*$")
_PSI_LINE_RE = re.compile(
    r"^(some|full)\s+avg10=([0-9]+(?:\.[0-9]+)?)\s+avg60=([0-9]+(?:\.[0-9]+)?)"
    r"\s+avg300=([0-9]+(?:\.[0-9]+)?)\s+total=([0-9]+)\s*$"
)


# BUG5: validazione tipo/finitezza/intervallo alla costruzione, errori col nome campo.
def _require_int(name: str, value: Any, minimo: int = 0) -> None:
    if type(value) is not int:  # bool escluso: type(True) is bool
        raise TypeError(f"{name} deve essere un int")
    if value < minimo:
        raise ValueError(f"{name} deve essere >= {minimo}")


def _require_number(name: str, value: Any) -> None:
    if type(value) not in (int, float):  # bool escluso
        raise TypeError(f"{name} deve essere un numero (int o float)")
    if type(value) is float and not math.isfinite(value):
        raise ValueError(f"{name} deve essere finito")


class RamGuardError(RuntimeError):
    """Errore base del modulo ram_guard."""


class ProcReadError(RamGuardError):
    """Errore durante la lettura o il parsing di file /proc."""


class CheckpointError(RamGuardError):
    """Errore di lettura, integrita o compatibilita del checkpoint."""


class RemLockError(RamGuardError):
    """Errore base per la gestione del lock multi-processo REM."""


class LockAlreadyHeldError(RemLockError):
    """Sollevato quando un'altra REM detiene gia il lock esclusivo."""


class PlanMode(str, Enum):
    """Modalita di esecuzione scelta in base al budget di memoria."""

    WHOLE = "intera"
    TWO_PASS = "2_tempi"
    MULTI_PART = "piu_pezzi"


class PsiLevel(str, Enum):
    """Livello qualitativo della pressione memoria PSI."""

    NONE = "none"
    LOW = "low"
    ELEVATED = "elevated"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class PsiEntry:
    """Singola riga ('some' o 'full') di /proc/pressure/memory."""

    avg10: float
    avg60: float
    avg300: float
    total_us: int

    def __post_init__(self) -> None:
        for name, value in (
            ("avg10", self.avg10),
            ("avg60", self.avg60),
            ("avg300", self.avg300),
        ):
            _require_number(name, value)
            if not 0.0 <= value <= 100.0:
                raise ValueError(f"{name} deve essere in [0, 100]")
        _require_int("total_us", self.total_us)


@dataclass(frozen=True)
class MemoryPsi:
    """Lettura PSI della memoria da /proc/pressure/memory."""

    some: PsiEntry | None = None
    full: PsiEntry | None = None
    source: str = DEFAULT_PSI_MEMORY_PATH
    timestamp: str | None = None

    def grezzo(self) -> dict[str, Any]:
        def _e(e: PsiEntry | None) -> dict[str, Any] | None:
            if e is None:
                return None
            return {"avg10": e.avg10, "avg60": e.avg60,
                    "avg300": e.avg300, "total_us": e.total_us}
        return {"presente": self.some is not None or self.full is not None,
                "some": _e(self.some), "full": _e(self.full),
                "sorgente": self.source, "timestamp": self.timestamp}

    @property
    def some_peak_pct(self) -> float:
        if self.some is None:
            return 0.0
        return max(self.some.avg10, self.some.avg60)

    @property
    def full_peak_pct(self) -> float:
        if self.full is None:
            return 0.0
        return max(self.full.avg10, self.full.avg60)


@dataclass(frozen=True)
class PsiAssessment:
    """Valutazione sintetica dell'impatto PSI sul budget e sul partizionamento."""

    level: PsiLevel
    budget_factor: float
    min_parts: int
    some_pct: float
    full_pct: float
    reason: str
    presente: bool = True
    formula: str = ""
    ingressi: dict[str, Any] = field(default_factory=dict)
    politica: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MemorySnapshot:
    """Istantanea della memoria di sistema, RSS del processo e PSI opzionale."""

    mem_total_bytes: int
    mem_available_bytes: int
    swap_total_bytes: int
    swap_free_bytes: int
    rss_bytes: int
    hwm_bytes: int | None = None
    psi: MemoryPsi | None = None
    timestamp: str | None = None
    sorgenti: dict[str, Any] | None = None
    quota_concessa: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        for name in ("mem_total_bytes", "mem_available_bytes",
                     "swap_total_bytes", "swap_free_bytes", "rss_bytes"):
            _require_int(name, getattr(self, name))
        if self.hwm_bytes is not None:
            _require_int("hwm_bytes", self.hwm_bytes)
        if self.mem_available_bytes > self.mem_total_bytes:
            raise ValueError("mem_available_bytes deve essere <= mem_total_bytes")
        if self.swap_free_bytes > self.swap_total_bytes:
            raise ValueError("swap_free_bytes deve essere <= swap_total_bytes")

    def grezzo(self) -> dict[str, Any]:
        """Snapshot grezzo con provenienza; PSI/quota assenti dichiarati, non zero finto."""
        return {
            "mem_total_bytes": self.mem_total_bytes,
            "mem_available_bytes": self.mem_available_bytes,
            "swap_total_bytes": self.swap_total_bytes,
            "swap_free_bytes": self.swap_free_bytes,
            "swap_used_bytes": self.swap_used_bytes,
            "rss_bytes": self.rss_bytes,
            "hwm_bytes": self.hwm_bytes,
            "psi": (self.psi.grezzo() if self.psi is not None else
                    {"presente": False, "some": None, "full": None,
                     "sorgente": "assente (non leggibile o non presente)",
                     "timestamp": None}),
            "quota_concessa": (self.quota_concessa if self.quota_concessa is not None else
                               {"presente": False, "limite_bytes": None, "uso_bytes": None,
                                "residua_bytes": None, "sorgente": "non letta",
                                "versione": None, "percorso": None, "android": None,
                                "fallback": "/proc/meminfo (fallback dichiarato)",
                                "timestamp": None,
                                "errore": "quota non letta (dichiarato, non inventata)"}),
            "timestamp": self.timestamp,
            "sorgenti": self.sorgenti,
        }

    @property
    def swap_used_bytes(self) -> int:
        return max(0, self.swap_total_bytes - self.swap_free_bytes)

    @property
    def mem_available_mib(self) -> float:
        return self.mem_available_bytes / (1024**2)

    @property
    def swap_free_mib(self) -> float:
        return self.swap_free_bytes / (1024**2)

    @property
    def rss_mib(self) -> float:
        return self.rss_bytes / (1024**2)


@dataclass(frozen=True)
class PeakEstimate:
    """Dettaglio della stima del picco di memoria di una singola foglia."""

    prompt_tokens: int
    output_tokens: int
    base_overhead_bytes: int
    prompt_bytes: float
    output_bytes: float
    raw_bytes: float
    learned_factor: float
    safety_factor: float
    estimated_peak_bytes: int
    sorgente_costo: str = "prior"
    formula: str = "(base_overhead + prompt*bppt + output*bpot) * learned_factor * safety_factor"


@dataclass(frozen=True)
class LeafCostModel:
    """Costo foglia: PRIOR dichiarato finche' sample_count == 0, poi misura.

    I default (base 8MiB, 4096/8192 B/token, safety 1.25, EWMA) sono un
    prior, mai una misura: sorgente lo dichiara. observe() conserva i
    campioni grezzi e il picco osservato; nessun clamp 0.5..16 taglia il
    fattore appreso: min/max_learned_factor restano solo come soglie di
    SOSPETTO dichiarate (fuori soglia = sospetto dichiarato, valore tenuto).
    """

    base_overhead_bytes: int = 8 * 1024 * 1024
    bytes_per_prompt_token: float = 4096.0
    bytes_per_output_token: float = 8192.0
    learned_factor: float = 1.0
    safety_factor: float = 1.25
    sample_count: int = 0
    ewma_alpha_up: float = 0.40
    ewma_alpha_down: float = 0.15
    min_learned_factor: float = 0.5
    max_learned_factor: float = 16.0
    campioni_grezzi: tuple = ()
    picco_osservato_bytes: int | None = None
    ultimo_ratio_grezzo: float | None = None
    sospetto: str | None = None
    contesto: str | None = None

    @property
    def sorgente(self) -> str:
        if self.sample_count == 0:
            return "prior (default dichiarato, nessuna misura)"
        return "misura (EWMA su campioni grezzi conservati)"

    def grezzo(self) -> dict[str, Any]:
        return {
            "sorgente": self.sorgente,
            "base_overhead_bytes": {"valore": self.base_overhead_bytes, "sorgente": "prior dichiarato"},
            "bytes_per_prompt_token": {"valore": self.bytes_per_prompt_token, "sorgente": "prior dichiarato"},
            "bytes_per_output_token": {"valore": self.bytes_per_output_token, "sorgente": "prior dichiarato"},
            "learned_factor": {"valore": self.learned_factor, "sorgente": self.sorgente},
            "safety_factor": {"valore": self.safety_factor, "sorgente": "politica dichiarata"},
            "sample_count": self.sample_count,
            "campioni_grezzi": list(self.campioni_grezzi),
            "picco_osservato_bytes": self.picco_osservato_bytes,
            "ultimo_ratio_grezzo": self.ultimo_ratio_grezzo,
            "sospetto": self.sospetto,
            "contesto": self.contesto,
            "soglie_sospetto": {"min": self.min_learned_factor, "max": self.max_learned_factor,
                                "criterio": "ratio grezzo fuori [min, max] = sospetto dichiarato, valore NON tagliato"},
            "incertezza": ("nessuna misura: prior" if self.sample_count == 0 else
                           "EWMA alpha_up=%s alpha_down=%s su %d campioni" % (
                               self.ewma_alpha_up, self.ewma_alpha_down, self.sample_count)),
        }

    def __post_init__(self) -> None:
        _require_int("base_overhead_bytes", self.base_overhead_bytes)
        for name in ("bytes_per_prompt_token", "bytes_per_output_token"):
            value = getattr(self, name)
            _require_number(name, value)
            if value < 0:
                raise ValueError(f"{name} deve essere >= 0")
        _require_number("learned_factor", self.learned_factor)
        if self.learned_factor <= 0:
            raise ValueError("learned_factor deve essere > 0")
        _require_number("safety_factor", self.safety_factor)
        if self.safety_factor < 1.0:
            raise ValueError("safety_factor deve essere >= 1.0")
        _require_int("sample_count", self.sample_count)
        for name in ("ewma_alpha_up", "ewma_alpha_down"):
            value = getattr(self, name)
            _require_number(name, value)
            if not 0.0 < value <= 1.0:
                raise ValueError(f"{name} deve essere in (0, 1]")
        _require_number("min_learned_factor", self.min_learned_factor)
        if self.min_learned_factor <= 0:
            raise ValueError("min_learned_factor deve essere > 0")
        _require_number("max_learned_factor", self.max_learned_factor)
        if self.max_learned_factor < self.min_learned_factor:
            raise ValueError("max_learned_factor deve essere >= min_learned_factor")
        if self.picco_osservato_bytes is not None:
            _require_int("picco_osservato_bytes", self.picco_osservato_bytes)
        if self.ultimo_ratio_grezzo is not None:
            _require_number("ultimo_ratio_grezzo", self.ultimo_ratio_grezzo)
            if self.ultimo_ratio_grezzo < 0:
                raise ValueError("ultimo_ratio_grezzo deve essere >= 0")

    def raw_estimate_bytes(self, prompt_tokens: int, output_tokens: int) -> tuple[float, float, float]:
        _require_int("prompt_tokens", prompt_tokens)
        _require_int("output_tokens", output_tokens)
        prompt_bytes = prompt_tokens * self.bytes_per_prompt_token
        output_bytes = output_tokens * self.bytes_per_output_token
        raw = self.base_overhead_bytes + prompt_bytes + output_bytes
        return prompt_bytes, output_bytes, raw

    def estimate_peak(self, prompt_tokens: int, output_tokens: int) -> PeakEstimate:
        """Stima il picco di memoria (in byte) per una foglia."""
        prompt_bytes, output_bytes, raw = self.raw_estimate_bytes(prompt_tokens, output_tokens)
        peak = int(math.ceil(raw * self.learned_factor * self.safety_factor))
        return PeakEstimate(
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            base_overhead_bytes=self.base_overhead_bytes,
            prompt_bytes=prompt_bytes,
            output_bytes=output_bytes,
            raw_bytes=raw,
            learned_factor=self.learned_factor,
            safety_factor=self.safety_factor,
            estimated_peak_bytes=peak,
            sorgente_costo=self.sorgente,
        )

    def observe(
        self,
        prompt_tokens: int,
        output_tokens: int,
        observed_peak_bytes: int,
        contesto: str | None = None,
    ) -> LeafCostModel:
        """Nuovo modello da un campione vero: grezzo conservato, niente clamp.

        Il ratio osservato entra intero nell'EWMA; se cade fuori dalle
        soglie di sospetto dichiarate, sospetto lo dice e il valore resta.
        """
        _require_int("observed_peak_bytes", observed_peak_bytes)
        _, _, raw = self.raw_estimate_bytes(prompt_tokens, output_tokens)
        campione = {"prompt_tokens": prompt_tokens, "output_tokens": output_tokens,
                    "observed_peak_bytes": observed_peak_bytes,
                    "raw_prior_bytes": raw, "timestamp": _utc_now_iso(),
                    "contesto": contesto or self.contesto}
        picco = max(self.picco_osservato_bytes or 0, observed_peak_bytes)
        if raw <= 0:
            return LeafCostModel(
                base_overhead_bytes=self.base_overhead_bytes,
                bytes_per_prompt_token=self.bytes_per_prompt_token,
                bytes_per_output_token=self.bytes_per_output_token,
                learned_factor=self.learned_factor,
                safety_factor=self.safety_factor,
                sample_count=self.sample_count + 1,
                ewma_alpha_up=self.ewma_alpha_up,
                ewma_alpha_down=self.ewma_alpha_down,
                min_learned_factor=self.min_learned_factor,
                max_learned_factor=self.max_learned_factor,
                campioni_grezzi=self.campioni_grezzi + (campione,),
                picco_osservato_bytes=picco,
                ultimo_ratio_grezzo=self.ultimo_ratio_grezzo,
                sospetto="raw prior <= 0: ratio non calcolabile, campione conservato senza aggiornare il fattore",
                contesto=contesto or self.contesto,
            )
        observed_ratio = observed_peak_bytes / raw
        campione["ratio_grezzo"] = observed_ratio
        if self.sample_count == 0:
            updated_factor = observed_ratio
        else:
            alpha = self.ewma_alpha_up if observed_ratio > self.learned_factor else self.ewma_alpha_down
            updated_factor = (1.0 - alpha) * self.learned_factor + alpha * observed_ratio
        sospetto = None
        if not (self.min_learned_factor <= observed_ratio <= self.max_learned_factor):
            sospetto = ("ratio grezzo %.6g fuori soglie sospetto dichiarate [%s, %s]: "
                        "valore conservato intero, non tagliato" % (
                            observed_ratio, self.min_learned_factor, self.max_learned_factor))
        return LeafCostModel(
            base_overhead_bytes=self.base_overhead_bytes,
            bytes_per_prompt_token=self.bytes_per_prompt_token,
            bytes_per_output_token=self.bytes_per_output_token,
            learned_factor=round(updated_factor, 6),
            safety_factor=self.safety_factor,
            sample_count=self.sample_count + 1,
            ewma_alpha_up=self.ewma_alpha_up,
            ewma_alpha_down=self.ewma_alpha_down,
            min_learned_factor=self.min_learned_factor,
            max_learned_factor=self.max_learned_factor,
            campioni_grezzi=self.campioni_grezzi + (campione,),
            picco_osservato_bytes=picco,
            ultimo_ratio_grezzo=observed_ratio,
            sospetto=sospetto,
            contesto=contesto or self.contesto,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_overhead_bytes": self.base_overhead_bytes,
            "bytes_per_prompt_token": self.bytes_per_prompt_token,
            "bytes_per_output_token": self.bytes_per_output_token,
            "learned_factor": self.learned_factor,
            "safety_factor": self.safety_factor,
            "sample_count": self.sample_count,
            "ewma_alpha_up": self.ewma_alpha_up,
            "ewma_alpha_down": self.ewma_alpha_down,
            "min_learned_factor": self.min_learned_factor,
            "max_learned_factor": self.max_learned_factor,
            "campioni_grezzi": list(self.campioni_grezzi),
            "picco_osservato_bytes": self.picco_osservato_bytes,
            "ultimo_ratio_grezzo": self.ultimo_ratio_grezzo,
            "sospetto": self.sospetto,
            "contesto": self.contesto,
            "sorgente": self.sorgente,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LeafCostModel:
        # Tollera i dict vecchi (pre-punto06): campi nuovi assenti = prior.
        return cls(
            base_overhead_bytes=int(data.get("base_overhead_bytes", 8 * 1024 * 1024)),
            bytes_per_prompt_token=float(data.get("bytes_per_prompt_token", 4096.0)),
            bytes_per_output_token=float(data.get("bytes_per_output_token", 8192.0)),
            learned_factor=float(data.get("learned_factor", 1.0)),
            safety_factor=float(data.get("safety_factor", 1.25)),
            sample_count=int(data.get("sample_count", 0)),
            ewma_alpha_up=float(data.get("ewma_alpha_up", 0.40)),
            ewma_alpha_down=float(data.get("ewma_alpha_down", 0.15)),
            min_learned_factor=float(data.get("min_learned_factor", 0.5)),
            max_learned_factor=float(data.get("max_learned_factor", 16.0)),
            campioni_grezzi=tuple(data.get("campioni_grezzi") or ()),
            picco_osservato_bytes=data.get("picco_osservato_bytes"),
            ultimo_ratio_grezzo=data.get("ultimo_ratio_grezzo"),
            sospetto=data.get("sospetto"),
            contesto=data.get("contesto"),
        )


@dataclass(frozen=True)
class PlannerConfig:
    """Politica host RAM+PSI: frazione/riserva/soglie sono POLITICA, non misura.

    Il piano restituito dichiara sempre la politica usata e la sua sorgente
    (default dichiarato o chiamante). consenti_degrado=False (default):
    budget <= 0 o picco che non entra = piano non fattibile dichiarato;
    True = il chiamante sceglie esplicitamente il degrado.
    psi_force_*: opt-in esplicito; di default PSI e' un segnale che riduce
    il budget, il numero di pezzi nasce da picco stimato / budget vero,
    non da un numero universale (2/3).
    """

    max_ram_fraction: float = 0.65
    swap_weight: float = 0.0
    reserve_bytes: int = 32 * 1024 * 1024
    rss_limit_bytes: int | None = None
    output_scales_with_parts: bool = True
    per_part_output_overhead_tokens: int = 0
    min_chunk_tokens: int = 1
    max_parts: int | None = None
    psi_some_elevated_pct: float = 10.0
    psi_some_high_pct: float = 40.0
    psi_full_elevated_pct: float = 2.0
    psi_full_high_pct: float = 15.0
    psi_high_budget_factor: float = 0.35
    psi_min_budget_factor: float = 0.15
    psi_force_split_on_high: bool = False
    psi_force_multi_part_on_critical: bool = False
    consenti_degrado: bool = False

    def politica_dichiarata(self, sorgente: str = "default dichiarato") -> dict[str, Any]:
        return {
            "sorgente": sorgente,
            "natura": "politica host, non misura",
            "max_ram_fraction": self.max_ram_fraction,
            "swap_weight": self.swap_weight,
            "reserve_bytes": self.reserve_bytes,
            "rss_limit_bytes": self.rss_limit_bytes,
            "output_scales_with_parts": self.output_scales_with_parts,
            "per_part_output_overhead_tokens": self.per_part_output_overhead_tokens,
            "min_chunk_tokens": self.min_chunk_tokens,
            "max_parts": self.max_parts,
            "psi_some_elevated_pct": self.psi_some_elevated_pct,
            "psi_some_high_pct": self.psi_some_high_pct,
            "psi_full_elevated_pct": self.psi_full_elevated_pct,
            "psi_full_high_pct": self.psi_full_high_pct,
            "psi_high_budget_factor": self.psi_high_budget_factor,
            "psi_min_budget_factor": self.psi_min_budget_factor,
            "psi_force_split_on_high": self.psi_force_split_on_high,
            "psi_force_multi_part_on_critical": self.psi_force_multi_part_on_critical,
            "consenti_degrado": self.consenti_degrado,
        }

    def __post_init__(self) -> None:
        _require_number("max_ram_fraction", self.max_ram_fraction)
        if not 0.0 < self.max_ram_fraction <= 1.0:
            raise ValueError("max_ram_fraction deve essere in (0, 1]")
        _require_number("swap_weight", self.swap_weight)
        if not 0.0 <= self.swap_weight <= 1.0:
            raise ValueError("swap_weight deve essere in [0, 1]")
        _require_int("reserve_bytes", self.reserve_bytes)
        if self.rss_limit_bytes is not None:
            _require_int("rss_limit_bytes", self.rss_limit_bytes, minimo=1)
        _require_int("per_part_output_overhead_tokens", self.per_part_output_overhead_tokens)
        _require_int("min_chunk_tokens", self.min_chunk_tokens, minimo=1)
        if self.max_parts is not None:
            _require_int("max_parts", self.max_parts, minimo=1)
        for name in ("psi_some_elevated_pct", "psi_some_high_pct",
                     "psi_full_elevated_pct", "psi_full_high_pct"):
            _require_number(name, getattr(self, name))
        if not (0.0 <= self.psi_some_elevated_pct < self.psi_some_high_pct <= 100.0):
            raise ValueError("Soglie psi_some non valide")
        if not (0.0 <= self.psi_full_elevated_pct < self.psi_full_high_pct <= 100.0):
            raise ValueError("Soglie psi_full non valide")
        for name in ("psi_high_budget_factor", "psi_min_budget_factor"):
            _require_number(name, getattr(self, name))
        if not (0.0 < self.psi_min_budget_factor <= self.psi_high_budget_factor <= 1.0):
            raise ValueError("Fattori budget PSI non validi")
        for name in ("output_scales_with_parts", "psi_force_split_on_high",
                     "psi_force_multi_part_on_critical", "consenti_degrado"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} deve essere un bool")


@dataclass(frozen=True)
class ExecutionPlan:
    """Piano di esecuzione restituito da decide_execution_plan."""

    mode: PlanMode
    num_parts: int
    budget_bytes: int
    whole_peak_bytes: int
    per_part_peak_bytes: int
    prompt_tokens_per_part: int
    output_tokens_per_part: int
    degraded_mode: bool
    reason: str
    snapshot: MemorySnapshot
    psi_level: str = PsiLevel.NONE.value
    psi_budget_factor: float = 1.0
    fattibile: bool = True
    motivo_non_fattibile: str | None = None
    politica: dict[str, Any] = field(default_factory=dict)
    provenienza: dict[str, Any] = field(default_factory=dict)

    def grezzo(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value, "num_parts": self.num_parts,
            "budget_bytes": self.budget_bytes,
            "whole_peak_bytes": self.whole_peak_bytes,
            "per_part_peak_bytes": self.per_part_peak_bytes,
            "prompt_tokens_per_part": self.prompt_tokens_per_part,
            "output_tokens_per_part": self.output_tokens_per_part,
            "degraded_mode": self.degraded_mode, "fattibile": self.fattibile,
            "motivo_non_fattibile": self.motivo_non_fattibile,
            "reason": self.reason, "psi_level": self.psi_level,
            "psi_budget_factor": self.psi_budget_factor,
            "politica": self.politica, "provenienza": self.provenienza,
            "snapshot": self.snapshot.grezzo(),
        }


@dataclass(frozen=True)
class WorkPart:
    """Singolo pezzo deterministico derivato dalla partizione di un job."""

    index: int
    total_parts: int
    part_id: str
    payload: Any
    payload_sha256: str
    prompt_tokens: int
    output_tokens: int
    idempotency_key: str = ""


@dataclass(frozen=True)
class PartOutcome:
    """Risultato prodotto dal worker per un singolo pezzo."""

    result: Any
    references: tuple[Any, ...] = ()
    observed_peak_bytes: int | None = None


@dataclass(frozen=True)
class MergedReferences:
    """Riferimenti uniti in modo deterministico con provenienza ordinata."""

    references: tuple[Any, ...]
    provenance: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class ExecutionResult:
    """Esito completo dell'esecuzione con checkpoint e unione riferimenti."""

    job_id: str
    plan: ExecutionPlan
    results: tuple[Any, ...]
    merged_references: tuple[Any, ...]
    reference_provenance: dict[str, tuple[str, ...]]
    executed_part_ids: tuple[str, ...]
    skipped_part_ids: tuple[str, ...]
    checkpoint_path: Path
    cost_model: LeafCostModel
    lock_path: Path | None = None


def _parse_proc_bytes(path: str | os.PathLike[str]) -> dict[str, int]:
    try:
        content = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ProcReadError(f"Impossibile leggere {path}: {exc}") from exc

    values: dict[str, int] = {}
    for line in content.splitlines():
        match = _PROC_KV_RE.match(line.strip())
        if not match:
            continue
        key, raw_num, raw_unit = match.groups()
        unit = (raw_unit or "").lower()
        multiplier = _UNIT_MULTIPLIERS.get(unit)
        if multiplier is None:
            continue
        values[key] = int(raw_num) * multiplier
    return values


def read_meminfo(path: str | os.PathLike[str] = DEFAULT_MEMINFO_PATH) -> dict[str, int]:
    """Legge /proc/meminfo e restituisce i valori principali in byte."""
    raw = _parse_proc_bytes(path)
    if not raw:
        raise ProcReadError(f"Nessun campo valido trovato in {path}")

    mem_total = raw.get("MemTotal")
    if mem_total is None:
        raise ProcReadError(f"Campo MemTotal mancante in {path}")

    if "MemAvailable" in raw:
        mem_available = raw["MemAvailable"]
    elif "MemFree" in raw:
        mem_available = raw["MemFree"] + raw.get("Buffers", 0) + raw.get("Cached", 0)
    else:
        raise ProcReadError(f"Campi MemAvailable e MemFree mancanti in {path}")

    swap_total = raw.get("SwapTotal", 0)
    swap_free = raw.get("SwapFree", 0)

    return {
        "mem_total_bytes": mem_total,
        "mem_available_bytes": min(mem_available, mem_total) if mem_total > 0 else mem_available,
        "swap_total_bytes": swap_total,
        "swap_free_bytes": min(swap_free, swap_total) if swap_total > 0 else swap_free,
    }


def read_rss_status(path: str | os.PathLike[str] = DEFAULT_STATUS_PATH) -> dict[str, int | None]:
    """Legge VmRSS (e opzionalmente VmHWM) da /proc/self/status in byte."""
    raw = _parse_proc_bytes(path)
    if "VmRSS" not in raw:
        raise ProcReadError(f"Campo VmRSS mancante in {path}")
    return {
        "rss_bytes": raw["VmRSS"],
        "hwm_bytes": raw.get("VmHWM"),
    }


class _MisuraPiccoRss:
    """Stato della misura di picco RSS per il context manager misura_picco_rss."""

    def __init__(self, status_path: str | os.PathLike[str], interval_seconds: float) -> None:
        if (isinstance(interval_seconds, bool)
                or not isinstance(interval_seconds, (int, float))
                or not math.isfinite(interval_seconds) or interval_seconds <= 0):
            raise ValueError("interval_seconds deve essere un numero finito > 0")
        self._status_path = str(status_path)
        self._interval = float(interval_seconds)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._campioni: list[int] = []
        self._errori = 0
        self._base: int | None = None
        self._hwm_base: int | None = None
        self._end: int | None = None
        self._hwm_end: int | None = None
        self._eccezione = False

    def _leggi(self) -> dict[str, int | None] | None:
        try:
            return read_rss_status(self._status_path)
        except (ProcReadError, OSError):
            with self._lock:
                self._errori += 1
            return None

    def _registra(self, raw: dict[str, int | None] | None) -> None:
        if raw is None or raw["rss_bytes"] is None:
            return
        with self._lock:
            self._campioni.append(int(raw["rss_bytes"]))

    def _campiona(self) -> None:
        while not self._stop.wait(self._interval):
            self._registra(self._leggi())

    def __enter__(self) -> "_MisuraPiccoRss":
        raw = self._leggi()
        if raw is not None:
            self._base = raw["rss_bytes"]
            self._hwm_base = raw["hwm_bytes"]
        self._registra(raw)
        self._thread = threading.Thread(target=self._campiona, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None, tb: Any) -> bool:
        raw = self._leggi()
        if raw is not None:
            self._end = raw["rss_bytes"]
            self._hwm_end = raw["hwm_bytes"]
        self._registra(raw)
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self._eccezione = exc_type is not None
        return False

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            campioni = list(self._campioni)
            errori = self._errori
        picco = max(campioni) if campioni else None
        picco_da_hwm = False
        # VmHWM cresciuto durante il blocco = picco kernel attribuibile;
        # un HWM gia alto all'ingresso resta storico, non attribuito.
        if (self._hwm_base is not None and self._hwm_end is not None
                and self._hwm_end > self._hwm_base
                and (picco is None or self._hwm_end > picco)):
            picco = self._hwm_end
            picco_da_hwm = True
        delta = None
        if self._base is not None and picco is not None:
            delta = max(0, picco - self._base)
        return {
            "base_rss_bytes": self._base,
            "peak_rss_bytes": picco,
            "end_rss_bytes": self._end,
            "delta_peak_bytes": delta,
            "samples": len(campioni),
            "errori_lettura": errori,
            "interval_seconds": self._interval,
            "source": f"{self._status_path} (VmRSS campionato + VmHWM)",
            "scope": "processo_corrente",
            "server_incluso": False,
            "completo": not self._eccezione and len(campioni) > 0,
            "hwm_base_bytes": self._hwm_base,
            "hwm_end_bytes": self._hwm_end,
            "picco_da_hwm": picco_da_hwm,
        }


def misura_picco_rss(
    status_path: str | os.PathLike[str] = DEFAULT_STATUS_PATH,
    interval_seconds: float = 0.01,
) -> _MisuraPiccoRss:
    """Context manager: misura il picco RSS del blocco, non il delta finale.

    Un thread daemon campiona read_rss_status(status_path) ogni
    interval_seconds (politica di campionamento dichiarata, deve essere
    finito e > 0, altrimenti ValueError); prima lettura sincrona
    all'ingresso, lettura finale sincrona all'uscita, poi stop/join del
    thread. Letture fallite incrementano errori_lettura e non fermano il
    worker; se il blocco solleva un'eccezione la misura e' incompleta
    (completo=False) e l'eccezione si propaga invariata.

    Scope: solo il processo corrente (Bocconcini/client); il server modello
    separato (es. Kobold) NON e' incluso (server_incluso=False). Il
    campionamento puo' perdere picchi piu' brevi dell'intervallo; un VmHWM
    cresciuto durante il blocco copre il picco kernel anche se non campionato
    (picco_da_hwm=True); un VmHWM gia alto all'ingresso non e' attribuito.
    """
    return _MisuraPiccoRss(status_path, interval_seconds)


def parse_psi_memory(
    content: str,
    source: str = DEFAULT_PSI_MEMORY_PATH,
) -> MemoryPsi | None:
    """Esegue il parsing del contenuto di /proc/pressure/memory.

    Restituisce None se non contiene alcuna riga 'some' o 'full' valida.
    """
    some: PsiEntry | None = None
    full: PsiEntry | None = None
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _PSI_LINE_RE.match(line)
        if not match:
            continue
        kind, avg10_s, avg60_s, avg300_s, total_s = match.groups()
        try:
            entry = PsiEntry(
                avg10=float(avg10_s),
                avg60=float(avg60_s),
                avg300=float(avg300_s),
                total_us=int(total_s),
            )
        except ValueError:
            continue
        if kind == "some":
            some = entry
        elif kind == "full":
            full = entry

    if some is None and full is None:
        return None
    return MemoryPsi(some=some, full=full, source=source)


def read_memory_psi(
    path: str | os.PathLike[str] = DEFAULT_PSI_MEMORY_PATH,
) -> MemoryPsi | None:
    """Legge /proc/pressure/memory se presente e leggibile; altrimenti None.

    Su sistemi senza PSI o con permessi negati (es. Android/Termux) non solleva
    eccezioni e consente la degradazione pulita alla sola lettura RAM.
    """
    try:
        content = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    psi = parse_psi_memory(content, source=str(path))
    if psi is None:
        return None
    return MemoryPsi(some=psi.some, full=psi.full, source=psi.source,
                     timestamp=_utc_now_iso())


def assess_psi_pressure(
    psi: MemoryPsi | None,
    config: PlannerConfig | None = None,
) -> PsiAssessment:
    """PSI come segnale: fattore budget con formula/ingressi dichiarati.

    min_parts resta 1 salvo opt-in esplicito psi_force_* nella politica:
    il numero di pezzi vero nasce in decide_execution_plan da
    picco stimato / budget ridotto, non da un 2/3 universale.
    Il pavimento psi_min_budget_factor e' politica dichiarata nel ritorno.
    PSI assente: presente=False, fattore 1, mai uno zero finto.
    """
    cfg = config or PlannerConfig()
    politica = cfg.politica_dichiarata(
        "chiamante" if config is not None else "default dichiarato")
    formula = ("some_factor/full_factor lineari a tratti tra soglie politica; "
               "budget_factor = max(psi_min_budget_factor, "
               "min(1, max(min(some_factor, full_factor), "
               "psi_high_budget_factor se some>=high o full>=high)))")
    if psi is None or (psi.some is None and psi.full is None):
        return PsiAssessment(
            level=PsiLevel.NONE,
            budget_factor=1.0,
            min_parts=1,
            some_pct=0.0,
            full_pct=0.0,
            reason="PSI memoria assente (dichiarato); decisione basata solo su RAM",
            presente=False,
            formula=formula,
            ingressi={"psi": None},
            politica=politica,
        )

    some_pct = psi.some_peak_pct
    full_pct = psi.full_peak_pct

    if some_pct <= cfg.psi_some_elevated_pct:
        some_factor = 1.0
    elif some_pct < cfg.psi_some_high_pct:
        ratio = (some_pct - cfg.psi_some_elevated_pct) / (
            cfg.psi_some_high_pct - cfg.psi_some_elevated_pct
        )
        some_factor = 1.0 - ratio * (1.0 - cfg.psi_high_budget_factor)
    else:
        tail_span = 100.0 - cfg.psi_some_high_pct
        if tail_span <= 0.0:
            some_factor = cfg.psi_min_budget_factor
        else:
            tail_ratio = min(1.0, (some_pct - cfg.psi_some_high_pct) / tail_span)
            some_factor = cfg.psi_high_budget_factor - tail_ratio * (
                cfg.psi_high_budget_factor - cfg.psi_min_budget_factor
            )

    if full_pct <= cfg.psi_full_elevated_pct:
        full_factor = 1.0
    elif full_pct < cfg.psi_full_high_pct:
        ratio = (full_pct - cfg.psi_full_elevated_pct) / (
            cfg.psi_full_high_pct - cfg.psi_full_elevated_pct
        )
        full_factor = 1.0 - ratio * (1.0 - cfg.psi_min_budget_factor)
    else:
        full_factor = cfg.psi_min_budget_factor

    budget_factor = round(
        max(cfg.psi_min_budget_factor, min(1.0, max(min(some_factor, full_factor), cfg.psi_high_budget_factor if some_pct >= cfg.psi_some_high_pct or full_pct >= cfg.psi_full_high_pct else 0.0))),
        6,
    )
    ingressi = {"some_pct": some_pct, "full_pct": full_pct,
                "some_factor": some_factor, "full_factor": full_factor,
                "psi": psi.grezzo()}

    if full_pct >= cfg.psi_full_high_pct:
        min_parts = (
            3
            if cfg.psi_force_multi_part_on_critical
            else (2 if cfg.psi_force_split_on_high else 1)
        )
        return PsiAssessment(
            level=PsiLevel.CRITICAL,
            budget_factor=budget_factor,
            min_parts=min_parts,
            some_pct=some_pct,
            full_pct=full_pct,
            reason=(
                f"PSI memoria critico (full={full_pct:.2f}%, some={some_pct:.2f}%): "
                f"budget x{budget_factor:.2f} (politica dichiarata)"
            ),
            presente=True, formula=formula, ingressi=ingressi, politica=politica,
        )

    if some_pct >= cfg.psi_some_high_pct:
        min_parts = 2 if cfg.psi_force_split_on_high else 1
        return PsiAssessment(
            level=PsiLevel.HIGH,
            budget_factor=budget_factor,
            min_parts=min_parts,
            some_pct=some_pct,
            full_pct=full_pct,
            reason=(
                f"PSI memoria alto (some={some_pct:.2f}%, full={full_pct:.2f}%): "
                f"budget x{budget_factor:.2f} (politica dichiarata)"
            ),
            presente=True, formula=formula, ingressi=ingressi, politica=politica,
        )

    if some_pct > cfg.psi_some_elevated_pct or full_pct > cfg.psi_full_elevated_pct:
        return PsiAssessment(
            level=PsiLevel.ELEVATED,
            budget_factor=budget_factor,
            min_parts=1,
            some_pct=some_pct,
            full_pct=full_pct,
            reason=(
                f"PSI memoria elevato (some={some_pct:.2f}%, full={full_pct:.2f}%): "
                f"budget x{budget_factor:.2f} (politica dichiarata)"
            ),
            presente=True, formula=formula, ingressi=ingressi, politica=politica,
        )

    return PsiAssessment(
        level=PsiLevel.LOW,
        budget_factor=1.0,
        min_parts=1,
        some_pct=some_pct,
        full_pct=full_pct,
        reason=f"PSI memoria basso (some={some_pct:.2f}%, full={full_pct:.2f}%)",
        presente=True, formula=formula, ingressi=ingressi, politica=politica,
    )


def read_granted_memory(
    cgroup_root: str | os.PathLike[str] = "/sys/fs/cgroup",
    proc_cgroup_path: str | os.PathLike[str] = "/proc/self/cgroup",
    android: bool | None = None,
) -> dict[str, Any]:
    """RAM concessa al processo via cgroup v2/v1, con fallback dichiarato.

    v2: memory.max/memory.current ("max" = illimitato dichiarato); v1:
    memory.limit_in_bytes/memory.usage_in_bytes (limite >= 2**62 = illimitato).
    Quota non leggibile: presente=False e fallback /proc/meminfo dichiarato;
    su Android il limite di processo non leggibile non viene inventato.
    Uso non leggibile ma limite leggibile: uso/residua None dichiarati.
    Ibrido (righe v2 e v1 memory insieme): candidati v2 poi v1, primo
    limite leggibile vince con la sua versione.
    """
    if android is None:
        android = (Path("/system/build.prop").exists()
                   or "ANDROID_DATA" in os.environ or "ANDROID_ROOT" in os.environ)
    android = bool(android)
    fallback = "/proc/meminfo (fallback dichiarato)"
    if android:
        fallback = ("/proc/meminfo (fallback dichiarato; limite processo "
                    "Android non leggibile, non inventato)")
    esito: dict[str, Any] = {
        "presente": False, "limite_bytes": None, "uso_bytes": None,
        "residua_bytes": None, "sorgente": "non letta", "versione": None,
        "percorso": None, "android": android, "fallback": fallback,
        "timestamp": _utc_now_iso(), "errore": None,
    }
    try:
        contenuto = Path(proc_cgroup_path).read_text(encoding="utf-8")
    except OSError as exc:
        esito["errore"] = f"{proc_cgroup_path} non leggibile: {exc}"
        return esito

    # Ibrido Android-like: raccogli sia la riga v2 sia la v1 memory, senza
    # break: i candidati v2 si provano prima, poi i v1.
    v2_path: str | None = None
    v1_path: str | None = None
    for riga in contenuto.splitlines():
        campi = riga.strip().split(":", 2)
        if len(campi) != 3:
            continue
        gerarchia, controller, path = campi
        if gerarchia == "0" and controller == "" and v2_path is None:
            v2_path = path
        if v1_path is None and "memory" in controller.split(","):
            v1_path = path
    if v2_path is None and v1_path is None:
        esito["errore"] = f"nessuna riga cgroup v2/memory valida in {proc_cgroup_path}"
        return esito

    root = Path(cgroup_root)
    candidati: list[tuple[Path, str, str, str]] = []
    if v2_path is not None:
        rel = v2_path.lstrip("/")
        candidati.append((root / rel, "memory.max", "memory.current", "v2"))
        if rel:
            candidati.append((root, "memory.max", "memory.current", "v2"))
    if v1_path is not None:
        rel = v1_path.lstrip("/")
        candidati.append((root / "memory" / rel, "memory.limit_in_bytes", "memory.usage_in_bytes", "v1"))
        if rel:
            candidati.append((root / "memory", "memory.limit_in_bytes", "memory.usage_in_bytes", "v1"))

    for base, limite_file, uso_file, versione in candidati:
        limite_path = base / limite_file
        try:
            raw = limite_path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        uso_path = base / uso_file
        uso: int | None = None
        try:
            uso = int(uso_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            uso = None
        esito["presente"] = True
        esito["versione"] = versione
        esito["percorso"] = str(limite_path)
        esito["sorgente"] = f"{limite_path} + {uso_path}"
        esito["uso_bytes"] = uso
        if raw == "max" or (versione == "v1" and raw.isdigit() and int(raw) >= 2**62):
            esito["sorgente"] += " (illimitato dichiarato)"
            return esito
        try:
            limite = int(raw)
        except ValueError:
            esito["presente"] = False
            esito["errore"] = f"valore limite non valido in {limite_path}: {raw!r}"
            return esito
        esito["limite_bytes"] = limite
        if uso is not None:
            esito["residua_bytes"] = max(0, limite - uso)
        else:
            esito["errore"] = (f"uso non leggibile in {uso_path}: "
                               "residua non calcolata, non inventata")
        return esito

    provate = "/".join(dict.fromkeys(c[3] for c in candidati))
    esito["errore"] = f"quota cgroup {provate} non leggibile sotto {root}"
    return esito


def read_memory_snapshot(
    meminfo_path: str | os.PathLike[str] = DEFAULT_MEMINFO_PATH,
    status_path: str | os.PathLike[str] = DEFAULT_STATUS_PATH,
    psi_path: str | os.PathLike[str] | None = DEFAULT_PSI_MEMORY_PATH,
    *,
    cgroup_root: str | os.PathLike[str] = "/sys/fs/cgroup",
    proc_cgroup_path: str | os.PathLike[str] = "/proc/self/cgroup",
    android: bool | None = None,
) -> MemorySnapshot:
    """Raccoglie un'istantanea completa da meminfo, status, PSI e quota cgroup."""
    mem = read_meminfo(meminfo_path)
    rss = read_rss_status(status_path)
    psi = read_memory_psi(psi_path) if psi_path is not None else None
    quota = read_granted_memory(cgroup_root=cgroup_root,
                                proc_cgroup_path=proc_cgroup_path, android=android)
    return MemorySnapshot(
        mem_total_bytes=mem["mem_total_bytes"],
        mem_available_bytes=mem["mem_available_bytes"],
        swap_total_bytes=mem["swap_total_bytes"],
        swap_free_bytes=mem["swap_free_bytes"],
        rss_bytes=int(rss["rss_bytes"] or 0),
        hwm_bytes=rss["hwm_bytes"],
        psi=psi,
        timestamp=_utc_now_iso(),
        sorgenti={"meminfo": str(meminfo_path), "status": str(status_path),
                  "psi": (str(psi_path) if psi is not None else
                          "assente (non leggibile o non presente)"),
                  "quota_concessa": quota["sorgente"]},
        quota_concessa=quota,
    )


def snapshot_ram_grezzo(
    meminfo_path: str | os.PathLike[str] = DEFAULT_MEMINFO_PATH,
    status_path: str | os.PathLike[str] = DEFAULT_STATUS_PATH,
    psi_path: str | os.PathLike[str] | None = DEFAULT_PSI_MEMORY_PATH,
    *,
    cgroup_root: str | os.PathLike[str] = "/sys/fs/cgroup",
    proc_cgroup_path: str | os.PathLike[str] = "/proc/self/cgroup",
    android: bool | None = None,
) -> dict[str, Any]:
    """API pubblica: snapshot RAM/swap/RSS/HWM/PSI/quota grezzo con provenienza."""
    return read_memory_snapshot(
        meminfo_path, status_path, psi_path,
        cgroup_root=cgroup_root, proc_cgroup_path=proc_cgroup_path,
        android=android,
    ).grezzo()


# Un solo conteggio token: default dichiarato allineato a client._cpt("text").
CPT_DEFAULT_DICHIARATO = 3.2


def estimate_tokens_dettagliato(
    text: str,
    chars_per_token: float | None = None,
    sorgente: str | None = None,
) -> dict[str, Any]:
    """Stima token con cpt e sorgente dichiarati (misurato o default)."""
    if chars_per_token is None:
        cpt, src = CPT_DEFAULT_DICHIARATO, sorgente or "default dichiarato (allineato client 3.2)"
    else:
        cpt, src = float(chars_per_token), sorgente or "dichiarato dal chiamante"
    if cpt <= 0:
        raise ValueError("chars_per_token deve essere > 0")
    valore = 0 if not text else max(1, int(math.ceil(len(text) / cpt)))
    return {"valore": valore, "chars_per_token": cpt, "sorgente": src,
            "formula": "ceil(len(testo) / chars_per_token)"}


def estimate_tokens(text: str, chars_per_token: float | None = None) -> int:
    """Stima token; cpt assente = default dichiarato 3.2 (come client)."""
    return estimate_tokens_dettagliato(text, chars_per_token)["valore"]


def compute_effective_budget_dettagliato(
    snapshot: MemorySnapshot,
    config: PlannerConfig | None = None,
) -> dict[str, Any]:
    """Budget foglia con formula, ingressi e politica dichiarati.

    disponibile_effettiva = min(mem_available, quota_residua se nota):
    senza quota leggibile il valore resta identico alla formula storica.
    """
    cfg = config or PlannerConfig()
    quota = snapshot.quota_concessa or {}
    quota_residua = quota.get("residua_bytes")
    disponibile_effettiva = snapshot.mem_available_bytes
    if quota_residua is not None:
        disponibile_effettiva = min(snapshot.mem_available_bytes, quota_residua)
    ram_budget = int(disponibile_effettiva * cfg.max_ram_fraction)
    swap_budget = int(snapshot.swap_free_bytes * cfg.swap_weight)
    psi_info = assess_psi_pressure(snapshot.psi, cfg)
    scaled_budget = int((ram_budget + swap_budget) * psi_info.budget_factor)
    budget = scaled_budget - cfg.reserve_bytes
    rss_cap = None
    if cfg.rss_limit_bytes is not None:
        rss_cap = cfg.rss_limit_bytes - snapshot.rss_bytes
        budget = min(budget, rss_cap)
    return {
        "valore": budget,
        "formula": ("min(int((int(min(mem_available, quota_residua se nota)"
                    "*max_ram_fraction) + "
                    "int(swap_free*swap_weight)) * psi_budget_factor) "
                    "- reserve_bytes, rss_limit - rss se presente)"),
        "ingressi": {"mem_available_bytes": snapshot.mem_available_bytes,
                     "quota_residua_bytes": quota_residua,
                     "disponibile_effettiva_bytes": disponibile_effettiva,
                     "quota_sorgente": quota.get("sorgente", "non letta"),
                     "ram_budget": ram_budget, "swap_budget": swap_budget,
                     "psi_budget_factor": psi_info.budget_factor,
                     "psi_presente": psi_info.presente,
                     "scaled_budget": scaled_budget,
                     "reserve_bytes": cfg.reserve_bytes, "rss_cap": rss_cap},
        "politica": cfg.politica_dichiarata(
            "chiamante" if config is not None else "default dichiarato"),
    }


def compute_effective_budget_bytes(
    snapshot: MemorySnapshot,
    config: PlannerConfig | None = None,
) -> int:
    """Calcola il budget incrementale in byte disponibile per una foglia (RAM + PSI)."""
    return compute_effective_budget_dettagliato(snapshot, config)["valore"]


def _part_tokens(
    prompt_tokens: int,
    output_tokens: int,
    num_parts: int,
    config: PlannerConfig,
) -> tuple[int, int]:
    p_part = int(math.ceil(prompt_tokens / num_parts)) if prompt_tokens > 0 else 0
    if num_parts == 1 or not config.output_scales_with_parts:
        o_part = output_tokens
    else:
        o_part = (
            int(math.ceil(output_tokens / num_parts)) if output_tokens > 0 else 0
        ) + config.per_part_output_overhead_tokens
    return p_part, o_part


def decide_execution_plan(
    prompt_tokens: int,
    output_tokens: int,
    snapshot: MemorySnapshot,
    model: LeafCostModel | None = None,
    config: PlannerConfig | None = None,
    max_split_units: int | None = None,
    consenti_degrado: bool | None = None,
) -> ExecutionPlan:
    """Piano RAM+PSI con politica e provenienza dichiarate in ogni ritorno.

    Numero di pezzi da picco stimato / budget vero (PSI riduce il budget,
    non impone un numero universale, salvo opt-in psi_force_*).
    Budget <= 0, overhead che non entra, o picco sopra budget anche alla
    divisione massima: fattibile=False con motivo, salvo degrado scelto
    esplicitamente (consenti_degrado=True o config.consenti_degrado).
    Mai troncamento dell'input.
    """
    if prompt_tokens < 0 or output_tokens < 0:
        raise ValueError("prompt_tokens e output_tokens devono essere >= 0")
    if max_split_units is not None and max_split_units < 1:
        raise ValueError("max_split_units deve essere >= 1 o None")

    cost_model = model or LeafCostModel()
    cfg = config or PlannerConfig()
    degrado = cfg.consenti_degrado if consenti_degrado is None else bool(consenti_degrado)
    politica = cfg.politica_dichiarata(
        "chiamante" if config is not None else "default dichiarato")
    politica["consenti_degrado_effettivo"] = degrado
    psi_info = assess_psi_pressure(snapshot.psi, cfg)
    budget_det = compute_effective_budget_dettagliato(snapshot, cfg)
    budget = budget_det["valore"]
    provenienza = {
        "costo_foglia": cost_model.grezzo(),
        "budget": budget_det,
        "psi": {"presente": psi_info.presente, "level": psi_info.level.value,
                "budget_factor": psi_info.budget_factor,
                "min_parts": psi_info.min_parts, "formula": psi_info.formula,
                "ingressi": psi_info.ingressi},
        "snapshot": snapshot.grezzo(),
    }
    psi_suffix = (
        f" [{psi_info.reason}]"
        if psi_info.level in (PsiLevel.ELEVATED, PsiLevel.HIGH, PsiLevel.CRITICAL)
        else ""
    )

    def _plan(mode, num_parts, per_part_peak, p_tok, o_tok, degraded, reason,
              fattibile=True, motivo=None):
        return ExecutionPlan(
            mode=mode, num_parts=num_parts, budget_bytes=budget,
            whole_peak_bytes=whole_est.estimated_peak_bytes,
            per_part_peak_bytes=per_part_peak,
            prompt_tokens_per_part=p_tok, output_tokens_per_part=o_tok,
            degraded_mode=degraded, reason=reason, snapshot=snapshot,
            psi_level=psi_info.level.value,
            psi_budget_factor=psi_info.budget_factor,
            fattibile=fattibile, motivo_non_fattibile=motivo,
            politica=politica, provenienza=provenienza,
        )

    whole_est = cost_model.estimate_peak(prompt_tokens, output_tokens)
    min_overhead_peak = cost_model.estimate_peak(0, 0).estimated_peak_bytes

    # Budget non positivo o overhead base che non entra: non fattibile
    # dichiarato, salvo degrado esplicito del chiamante.
    if budget <= 0 or min_overhead_peak > budget:
        motivo = (f"budget_bytes={budget} (formula/ingressi in provenienza.budget), "
                  f"picco overhead base={min_overhead_peak}: "
                  + ("budget <= 0" if budget <= 0 else "overhead base oltre budget"))
        token_cap = max(1, int(math.ceil(max(prompt_tokens, 1) / cfg.min_chunk_tokens)))
        hard_cap = token_cap
        if max_split_units is not None:
            hard_cap = min(hard_cap, max_split_units)
        if cfg.max_parts is not None:
            hard_cap = min(hard_cap, cfg.max_parts)
        hard_cap = max(1, hard_cap)
        pn, on = _part_tokens(prompt_tokens, output_tokens, hard_cap, cfg)
        estn = cost_model.estimate_peak(pn, on)
        mode = (PlanMode.WHOLE if hard_cap == 1 else
                PlanMode.TWO_PASS if hard_cap == 2 else PlanMode.MULTI_PART)
        if degrado:
            return _plan(mode, hard_cap, estn.estimated_peak_bytes, pn, on, True,
                         f"Degrado scelto esplicitamente dal chiamante: {motivo}{psi_suffix}")
        return _plan(mode, hard_cap, estn.estimated_peak_bytes, pn, on, False,
                     f"Non fattibile dichiarato: {motivo}; degrado non scelto{psi_suffix}",
                     fattibile=False, motivo=motivo)

    if psi_info.min_parts <= 1 and whole_est.estimated_peak_bytes <= budget:
        return _plan(PlanMode.WHOLE, 1, whole_est.estimated_peak_bytes,
                     prompt_tokens, output_tokens, False,
                     f"Picco stimato della foglia intera entro il budget disponibile{psi_suffix}")

    token_cap = max(1, int(math.ceil(max(prompt_tokens, 1) / cfg.min_chunk_tokens)))
    hard_cap = token_cap
    if max_split_units is not None:
        hard_cap = min(hard_cap, max_split_units)
    if cfg.max_parts is not None:
        hard_cap = min(hard_cap, cfg.max_parts)
    hard_cap = max(1, hard_cap)

    if hard_cap == 1:
        motivo = (f"input indivisibile, picco intero={whole_est.estimated_peak_bytes} "
                  f"oltre budget={budget} o min_parts PSI={psi_info.min_parts}")
        if degrado:
            return _plan(PlanMode.WHOLE, 1, whole_est.estimated_peak_bytes,
                         prompt_tokens, output_tokens, True,
                         f"Degrado scelto esplicitamente dal chiamante: {motivo}{psi_suffix}")
        return _plan(PlanMode.WHOLE, 1, whole_est.estimated_peak_bytes,
                     prompt_tokens, output_tokens, False,
                     f"Non fattibile dichiarato: {motivo}; degrado non scelto{psi_suffix}",
                     fattibile=False, motivo=motivo)

    p2, o2 = _part_tokens(prompt_tokens, output_tokens, 2, cfg)
    est2 = cost_model.estimate_peak(p2, o2)
    if psi_info.min_parts <= 2 and est2.estimated_peak_bytes <= budget:
        why = ("Foglia intera oltre budget; divisione in 2 tempi sufficiente"
               if whole_est.estimated_peak_bytes > budget
               else "Politica PSI opt-in: divisione cautelativa in 2 tempi")
        return _plan(PlanMode.TWO_PASS, 2, est2.estimated_peak_bytes, p2, o2,
                     False, f"{why}{psi_suffix}")

    if hard_cap == 2:
        motivo = (f"limite massimo a 2 pezzi, picco per pezzo={est2.estimated_peak_bytes} "
                  f"oltre budget={budget} o min_parts PSI={psi_info.min_parts}")
        if degrado:
            return _plan(PlanMode.TWO_PASS, 2, est2.estimated_peak_bytes, p2, o2,
                         True, f"Degrado scelto esplicitamente dal chiamante: {motivo}{psi_suffix}")
        return _plan(PlanMode.TWO_PASS, 2, est2.estimated_peak_bytes, p2, o2,
                     False, f"Non fattibile dichiarato: {motivo}; degrado non scelto{psi_suffix}",
                     fattibile=False, motivo=motivo)

    # Ricerca binaria: minimo n in [max(3, min_parts), hard_cap] entro budget.
    low, high = max(3, psi_info.min_parts), hard_cap
    best_n: int | None = None
    best_est: PeakEstimate | None = None
    best_tokens: tuple[int, int] = (0, 0)
    while low <= high:
        mid = (low + high) // 2
        pm, om = _part_tokens(prompt_tokens, output_tokens, mid, cfg)
        estm = cost_model.estimate_peak(pm, om)
        if estm.estimated_peak_bytes <= budget:
            best_n, best_est, best_tokens = mid, estm, (pm, om)
            high = mid - 1
        else:
            low = mid + 1

    if best_n is not None and best_est is not None:
        why = (f"Divisione adattiva in {best_n} pezzi entro il budget "
               f"(picco/budget, PSI fattore {psi_info.budget_factor})")
        return _plan(PlanMode.MULTI_PART, best_n, best_est.estimated_peak_bytes,
                     best_tokens[0], best_tokens[1], False, f"{why}{psi_suffix}")

    pn, on = _part_tokens(prompt_tokens, output_tokens, hard_cap, cfg)
    estn = cost_model.estimate_peak(pn, on)
    motivo = (f"divisione massima {hard_cap} pezzi, picco per pezzo="
              f"{estn.estimated_peak_bytes} oltre budget={budget}")
    if degrado:
        return _plan(PlanMode.MULTI_PART, hard_cap, estn.estimated_peak_bytes,
                     pn, on, True,
                     f"Degrado scelto esplicitamente dal chiamante: {motivo}{psi_suffix}")
    return _plan(PlanMode.MULTI_PART, hard_cap, estn.estimated_peak_bytes,
                 pn, on, False,
                 f"Non fattibile dichiarato: {motivo}; degrado non scelto{psi_suffix}",
                 fattibile=False, motivo=motivo)


def split_items(items: Sequence[T], num_parts: int) -> list[list[T]]:
    """Partiziona una sequenza in pezzi bilanciati senza perdere ne duplicare elementi."""
    if num_parts < 1:
        raise ValueError("num_parts deve essere >= 1")
    seq = list(items)
    if not seq:
        return [[]]
    actual_parts = min(num_parts, len(seq))
    base, extra = divmod(len(seq), actual_parts)
    parts: list[list[T]] = []
    offset = 0
    for idx in range(actual_parts):
        size = base + (1 if idx < extra else 0)
        parts.append(seq[offset : offset + size])
        offset += size
    return parts


# Evidenza dell'ultima chiamata a split_text (best-effort, politica dichiarata):
# lunghezze reali, finestra calcolata, confine trovato/scartato e carattere.
ultimo_split_confine: dict[str, Any] | None = None


def split_text(text: str, num_parts: int) -> list[str]:
    """Partiziona un testo senza troncare ne scartare alcun carattere.

    Copertura totale garantita e verificata a ogni chiamata:
    "".join(split_text(text, n)) == text (ogni taglio avanza di almeno 1
    carattere, l'ultima parte prende tutto il residuo).
    Quando possibile preferisce confini newline o spazio vicini al punto ideale:
    finestra max(1, min(SPLIT_CONFINE_MAX_CHARS, lunghezza_parte // SPLIT_CONFINE_DIVISORE)),
    politica locale dichiarata (64 caratteri, divisore 4), non misura; il minimo
    1 e' strutturale. Evidenza dell'ultima chiamata nell'attributo di modulo
    `ultimo_split_confine` (lunghezza parte reale, finestra con formula,
    confine trovato/scartato e relativo carattere).
    """
    global ultimo_split_confine
    if num_parts < 1:
        raise ValueError("num_parts deve essere >= 1")

    politica = {
        "max_chars": SPLIT_CONFINE_MAX_CHARS,
        "divisore": SPLIT_CONFINE_DIVISORE,
        "min_strutturale": 1,
        "natura": "politica locale dichiarata, non misura",
    }
    if num_parts == 1 or len(text) <= 1:
        ultimo_split_confine = {
            "lunghezza_testo": len(text),
            "parti_richieste": num_parts,
            "parti_effettive": 1,
            "politica": politica,
            "tagli": [],
            "copertura_totale": True,
        }
        return [text]

    actual_parts = min(num_parts, len(text))
    total_len = len(text)
    parts: list[str] = []
    start = 0
    tagli: list[dict[str, Any]] = []

    for idx in range(actual_parts - 1):
        remaining_parts = actual_parts - idx
        remaining_len = total_len - start
        ideal = start + max(1, remaining_len // remaining_parts)
        min_cut = start + 1
        max_cut = total_len - (remaining_parts - 1)
        target = min(max_cut, max(min_cut, ideal))

        # Cerca un confine naturale in una finestra attorno al taglio ideale.
        lunghezza_parte = remaining_len // remaining_parts
        window = max(1, min(SPLIT_CONFINE_MAX_CHARS, lunghezza_parte // SPLIT_CONFINE_DIVISORE))
        lo = max(min_cut, target - window)
        hi = min(max_cut, target + window)

        chosen = target
        naturale = False
        for sep in ("\n", " ", "\t"):
            best_pos: int | None = None
            best_dist = window + 1
            pos = text.find(sep, lo - 1, hi)
            while pos != -1:
                cut = pos + 1
                if min_cut <= cut <= max_cut:
                    dist = abs(cut - target)
                    if dist < best_dist:
                        best_dist = dist
                        best_pos = cut
                pos = text.find(sep, pos + 1, hi)
            if best_pos is not None:
                chosen = best_pos
                naturale = True
                break

        tagli.append({
            "indice": idx,
            "lunghezza_restante": remaining_len,
            "parti_restanti": remaining_parts,
            "lunghezza_parte": lunghezza_parte,
            "finestra": window,
            "formula": "max(1, min(%d, (%d // %d) // %d)) = %d" % (
                SPLIT_CONFINE_MAX_CHARS, remaining_len, remaining_parts,
                SPLIT_CONFINE_DIVISORE, window),
            "taglio_ideale": target,
            "confine_scelto": chosen,
            "confine_naturale_trovato": naturale,
            "char_confine": text[chosen - 1],
            "lunghezza_parte_reale": chosen - start,
        })
        parts.append(text[start:chosen])
        start = chosen

    parts.append(text[start:])
    if "".join(parts) != text:
        raise RamGuardError("split_text: copertura totale violata (testo perso o duplicato)")
    ultimo_split_confine = {
        "lunghezza_testo": total_len,
        "parti_richieste": num_parts,
        "parti_effettive": actual_parts,
        "politica": politica,
        "tagli": tagli,
        "copertura_totale": True,
    }
    return parts


def _canonicalize_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _canonicalize_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonicalize_value(v) for v in value]
    if isinstance(value, set):
        return sorted((_canonicalize_value(v) for v in value), key=_reference_sort_key)
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(
        _canonicalize_value(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_reference(ref: Any) -> tuple[Any, str]:
    if isinstance(ref, str):
        normalized = ref.strip()
        return normalized, _canonical_json(normalized)
    canonical = _canonicalize_value(ref)
    return canonical, _canonical_json(canonical)


def _reference_sort_key(value: Any) -> tuple[int, str]:
    if isinstance(value, str):
        return (0, value)
    if isinstance(value, bool):
        return (1, "1" if value else "0")
    if isinstance(value, (int, float)):
        return (2, f"{value!r}")
    return (3, _canonical_json(value))


def merge_references_with_provenance(
    part_references: Mapping[str, Sequence[Any]] | Sequence[Sequence[Any]],
) -> MergedReferences:
    """Unisce e deduplica riferimenti in modo deterministico con provenienza."""
    items_by_key: dict[str, Any] = {}
    provenance_sets: dict[str, set[str]] = {}

    if isinstance(part_references, Mapping):
        entries = list(part_references.items())
    else:
        entries = [(f"part_{idx:06d}", refs) for idx, refs in enumerate(part_references)]

    for source_id, refs in entries:
        source_key = str(source_id)
        for ref in refs:
            if isinstance(ref, str) and not ref.strip():
                continue
            normalized, ref_key = _normalize_reference(ref)
            if ref_key not in items_by_key:
                items_by_key[ref_key] = normalized
                provenance_sets[ref_key] = set()
            provenance_sets[ref_key].add(source_key)

    sorted_keys = sorted(
        items_by_key.keys(),
        key=lambda k: _reference_sort_key(items_by_key[k]),
    )
    ordered_refs = tuple(items_by_key[k] for k in sorted_keys)
    ordered_prov = {k: tuple(sorted(provenance_sets[k])) for k in sorted_keys}
    return MergedReferences(references=ordered_refs, provenance=ordered_prov)


def merge_references(
    part_references: Mapping[str, Sequence[Any]] | Sequence[Sequence[Any]],
) -> list[Any]:
    """Unisce e deduplica riferimenti in una lista ordinata deterministicamente."""
    return list(merge_references_with_provenance(part_references).references)


def build_work_parts(
    payloads: Sequence[Any],
    total_output_tokens: int = 0,
    chars_per_token: float | None = None,
    config: PlannerConfig | None = None,
) -> list[WorkPart]:
    """Costruisce WorkPart con ID deterministici e hash SHA-256 per ogni payload.

    Formato id congelato (idempotenza, punto 07y): part_id = p{index:06d}- +
    prime HASH_PAYLOAD_ID_HEX (12) cifre hex dell'SHA-256 del payload = 48 bit.
    Collisioni possibili ma dichiarate (formato storico, non tetto risorsa):
    id/checkpoint esistenti restano validi. payload_sha256 resta l'hash intero.
    """
    cfg = config or PlannerConfig()
    total = len(payloads)
    if total == 0:
        raise ValueError("payloads non puo essere vuoto")

    parts: list[WorkPart] = []
    for idx, payload in enumerate(payloads):
        serialized = payload if isinstance(payload, str) else _canonical_json(payload)
        payload_hash = _sha256_text(serialized)
        part_id = f"p{idx:06d}-{payload_hash[:HASH_PAYLOAD_ID_HEX]}"
        p_tokens = estimate_tokens(serialized, chars_per_token=chars_per_token)
        if total == 1 or not cfg.output_scales_with_parts:
            o_tokens = total_output_tokens
        else:
            o_tokens = (
                int(math.ceil(total_output_tokens / total)) if total_output_tokens > 0 else 0
            ) + cfg.per_part_output_overhead_tokens
        parts.append(
            WorkPart(
                index=idx,
                total_parts=total,
                part_id=part_id,
                payload=payload,
                payload_sha256=payload_hash,
                prompt_tokens=p_tokens,
                output_tokens=o_tokens,
            )
        )
    return parts


def _identity_value(value: Any) -> Any:
    """Valore canonico JSON per l'identita del lavoro, senza tetti fissi.

    Primitivi e contenitori sono conservati interi; oggetti non
    serializzabili sono dichiarati per tipo (mai repr con indirizzo, che
    cambierebbe a ogni processo e romperebbe la ripresa legittima).
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _identity_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_identity_value(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_identity_value(v) for v in value), key=lambda v: _canonical_json(v))
    return {"type": f"{type(value).__module__}.{type(value).__qualname__}"}


def _code_identity(code: Any) -> dict[str, Any] | None:
    if code is None:
        return None
    consts = [c for c in getattr(code, "co_consts", ()) if not hasattr(c, "co_code")]
    return {
        "code_sha256": hashlib.sha256(getattr(code, "co_code", b"")).hexdigest(),
        "names": list(getattr(code, "co_names", ())),
        "varnames": list(getattr(code, "co_varnames", ())),
        "freevars": list(getattr(code, "co_freevars", ())),
        "consts": _identity_value(consts),
    }


def _worker_identity(worker: Any, worker_id: Any = None) -> dict[str, Any]:
    """Identita modulare del worker: dichiarata + strutturale.

    Il chiamante puo dichiarare worker_id (es. "modello-x:v2") quando il
    worker e un involucro generico verso un modello esterno: cio che sta
    fuori dal processo non e visibile da qui e va dichiarato, non inventato.
    In ogni caso si aggiungono versione esposta (worker_version / version /
    __version__), modulo/qualname, hash del codice, closure, default, stato
    dell'oggetto bound o callable, e argomenti di functools.partial.
    """
    identity: dict[str, Any] = {}
    if worker_id is not None:
        identity["declared"] = _identity_value(worker_id)
    for attr in ("worker_version", "version", "__version__"):
        version = getattr(worker, attr, None)
        if isinstance(version, (str, int, float)):
            identity["version"] = version
            break
    func = getattr(worker, "func", None)  # functools.partial
    if func is not None and hasattr(worker, "args"):
        identity["partial"] = {
            "func": _worker_identity(func),
            "args": _identity_value(list(worker.args)),
            "keywords": _identity_value(dict(worker.keywords or {})),
        }
        return identity
    target = worker
    bound_self = getattr(worker, "__self__", None)
    if bound_self is not None:
        identity["bound_self"] = {
            "type": f"{type(bound_self).__module__}.{type(bound_self).__qualname__}",
            "state": _identity_value(vars(bound_self)) if hasattr(bound_self, "__dict__") else {},
        }
        target = getattr(worker, "__func__", worker)
    if not hasattr(target, "__code__") and callable(target):
        identity["callable"] = {
            "type": f"{type(target).__module__}.{type(target).__qualname__}",
            "state": _identity_value(vars(target)) if hasattr(target, "__dict__") else {},
        }
        target = type(target).__call__
    identity["module"] = getattr(target, "__module__", None)
    identity["qualname"] = getattr(target, "__qualname__", type(target).__qualname__)
    identity["code"] = _code_identity(getattr(target, "__code__", None))
    closure = getattr(target, "__closure__", None)
    if closure:
        freevars = getattr(getattr(target, "__code__", None), "co_freevars", ())
        identity["closure"] = {
            str(name): _identity_value(cell.cell_contents)
            for name, cell in zip(freevars, closure)
        }
    if getattr(target, "__defaults__", None):
        identity["defaults"] = _identity_value(list(target.__defaults__))
    if getattr(target, "__kwdefaults__", None):
        identity["kwdefaults"] = _identity_value(dict(target.__kwdefaults__))
    return identity


def compute_job_id(
    parts: Sequence[WorkPart],
    namespace: str = "ram_guard",
    *,
    worker_identity: Any = None,
    execution_params: Any = None,
    output_tokens: int | None = None,
) -> str:
    """Calcola un job_id deterministico dal manifest completo del lavoro.

    Il manifest (v2) lega i pezzi (payload, prompt_tokens, output_tokens per
    pezzo) all'identita del worker e ai parametri di esecuzione non contenuti
    nel pezzo (output_tokens totale, parametri dichiarati dal chiamante):
    cambiare worker, sua versione, closure o parametri cambia il job_id, cosi
    un checkpoint precedente non viene mai riusato in silenzio per un lavoro
    diverso (incompatibilita dichiarata dal chiamante). Formato id: prime
    HASH_JOB_ID_HEX (24) cifre hex dell'SHA-256 = 96 bit, collisioni
    possibili ma dichiarate, non tetto risorsa.
    """
    manifest = {
        "identity_version": 2,
        "namespace": namespace,
        "total_parts": len(parts),
        "worker_identity": _identity_value(worker_identity),
        "execution_params": _identity_value(execution_params),
        "output_tokens": output_tokens,
        "parts": [
            {
                "index": part.index,
                "part_id": part.part_id,
                "payload_sha256": part.payload_sha256,
                "prompt_tokens": part.prompt_tokens,
                "output_tokens": part.output_tokens,
            }
            for part in parts
        ],
    }
    return _sha256_text(_canonical_json(manifest))[:HASH_JOB_ID_HEX]


def _checkpoint_integrity_hash(payload: Mapping[str, Any]) -> str:
    unsigned = {k: v for k, v in payload.items() if k != "integrity_sha256"}
    return _sha256_text(_canonical_json(unsigned))


def _fsync_directory(directory: Path) -> None:
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        dir_fd = os.open(str(directory), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def atomic_write_json(path: str | os.PathLike[str], data: Mapping[str, Any]) -> None:
    """Scrive un file JSON in modo atomico (file temporaneo + fsync + os.replace)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2) + "\n"

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        _fsync_directory(target.parent)
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def save_checkpoint(path: str | os.PathLike[str], state: Mapping[str, Any]) -> dict[str, Any]:
    """Firma con integrity_sha256 e salva atomicamente lo stato del checkpoint."""
    record = dict(state)
    record["schema_version"] = SCHEMA_VERSION
    record["updated_at"] = _utc_now_iso()
    record["integrity_sha256"] = _checkpoint_integrity_hash(record)
    atomic_write_json(path, record)
    return record


def load_checkpoint(path: str | os.PathLike[str]) -> dict[str, Any] | None:
    """Carica e verifica un checkpoint JSON. Restituisce None se il file non esiste."""
    target = Path(path)
    if not target.exists():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CheckpointError(f"Checkpoint non leggibile o corrotto ({target}): {exc}") from exc

    if not isinstance(data, dict):
        raise CheckpointError(f"Formato checkpoint non valido ({target})")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise CheckpointError(
            f"Versione schema checkpoint non supportata: {data.get('schema_version')}"
        )

    expected_hash = data.get("integrity_sha256")
    actual_hash = _checkpoint_integrity_hash(data)
    if not isinstance(expected_hash, str) or expected_hash != actual_hash:
        raise CheckpointError(f"Checksum di integrita del checkpoint non valido ({target})")

    completed = data.get("completed_parts")
    if not isinstance(completed, dict):
        raise CheckpointError(f"Campo completed_parts mancante o non valido ({target})")
    # Checkpoint vecchi senza pending_parts restano validi (trattati come {}).
    pending = data.get("pending_parts")
    if pending is not None and not isinstance(pending, dict):
        raise CheckpointError(f"Campo pending_parts non valido ({target})")
    return data


def _coerce_outcome(raw: Any) -> PartOutcome:
    if isinstance(raw, PartOutcome):
        return raw
    if isinstance(raw, Mapping) and "result" in raw:
        refs = raw.get("references", ())
        obs = raw.get("observed_peak_bytes")
        return PartOutcome(
            result=raw["result"],
            references=tuple(refs),
            observed_peak_bytes=int(obs) if obs is not None else None,
        )
    return PartOutcome(result=raw, references=())


def _write_fd_json(fd: int, payload: Mapping[str, Any]) -> None:
    encoded = (json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    view = memoryview(encoded)
    written = 0
    while written < len(encoded):
        n = os.write(fd, view[written:])
        if n <= 0:
            raise OSError("Scrittura incompleta sul file di lock")
        written += n
    os.fsync(fd)


def read_lock_holder(lock_path: str | os.PathLike[str]) -> dict[str, Any] | None:
    """Legge in modo best-effort i metadati del detentore corrente del lock."""
    target = Path(lock_path)
    try:
        raw = target.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


class RemLock:
    """Lock esclusivo multi-processo atomico ("una REM sola").

    Su sistemi POSIX utilizza `fcntl.flock(LOCK_EX | LOCK_NB)` su un file di lock
    persistente (mai rimosso al rilascio per evitare race condition su inode) con
    verifica inode post-lock. Se il processo detentore termina bruscamente (es.
    SIGKILL), il kernel rilascia automaticamente il lock.

    Su piattaforme prive di `fcntl`, ripiega sulla creazione atomica
    `O_CREAT | O_EXCL` (senza rilascio automatico in caso di crash).

    Politica host dichiarata (punto 07y, non misura): poll
    DEFAULT_LOCK_POLL_INTERVAL_SECONDS (0.05 s); timeout default
    LOCK_TIMEOUT_DEFAULT_SECONDS (0.0) = NESSUNA attesa: al primo conflitto
    solleva subito LockAlreadyHeldError (fail-fast storico, comportamento
    invariato; la scheda 07y lo descriveva come attesa infinita, discrepanza
    dichiarata). Un timeout_seconds > 0 esplicito del chiamante abilita
    l'attesa con poll fino alla scadenza: e' lo stop del chiamante.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        timeout_seconds: float = LOCK_TIMEOUT_DEFAULT_SECONDS,
        poll_interval_seconds: float = DEFAULT_LOCK_POLL_INTERVAL_SECONDS,
        owner: str | None = None,
        job_id: str | None = None,
    ) -> None:
        if timeout_seconds < 0:
            raise ValueError("timeout_seconds deve essere >= 0")
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds deve essere > 0")
        self.path = Path(path)
        self.timeout_seconds = float(timeout_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.owner = owner
        self.job_id = job_id
        self._fd: int | None = None
        self._using_fallback_excl = False
        self._metadata: dict[str, Any] = {}

    @property
    def is_held(self) -> bool:
        return self._fd is not None

    def _build_metadata(self, status: str = "held", **extra: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "status": status,
            "pid": os.getpid(),
            "owner": self.owner,
            "job_id": self.job_id,
            "acquired_at": self._metadata.get("acquired_at") or _utc_now_iso(),
        }
        meta.update(extra)
        return meta

    def _format_held_error(self) -> LockAlreadyHeldError:
        holder = read_lock_holder(self.path)
        if holder and holder.get("status") == "held":
            pid = holder.get("pid")
            job_id = holder.get("job_id")
            since = holder.get("acquired_at")
            return LockAlreadyHeldError(
                f"Lock REM gia detenuto ({self.path}): pid={pid}, job_id={job_id}, since={since}; "
                f"timeout_seconds={self.timeout_seconds} (politica host dichiarata: "
                f"0 = nessuna attesa, errore immediato; >0 = attesa fino a scadenza)"
            )
        return LockAlreadyHeldError(
            f"Lock REM gia detenuto ({self.path}); "
            f"timeout_seconds={self.timeout_seconds} (politica host dichiarata: "
            f"0 = nessuna attesa, errore immediato; >0 = attesa fino a scadenza)"
        )

    def acquire(self) -> RemLock:
        if self._fd is not None:
            raise RemLockError(f"Lock gia acquisito da questa istanza ({self.path})")

        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_seconds
        cloexec = getattr(os, "O_CLOEXEC", 0)

        while True:
            fd: int | None = None
            try:
                if fcntl is not None:
                    fd = os.open(
                        str(self.path),
                        os.O_CREAT | os.O_RDWR | cloexec,
                        0o600,
                    )
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError as exc:
                        if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                            os.close(fd)
                            fd = None
                            if time.monotonic() >= deadline:
                                raise self._format_held_error() from exc
                            time.sleep(min(self.poll_interval_seconds, max(0.001, deadline - time.monotonic())))
                            continue
                        raise

                    # Verifica che il file non sia stato rimosso/sostituito prima dell'acquisizione.
                    try:
                        fd_stat = os.fstat(fd)
                        path_stat = os.stat(self.path)
                    except FileNotFoundError:
                        os.close(fd)
                        fd = None
                        continue
                    if (fd_stat.st_dev, fd_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
                        os.close(fd)
                        fd = None
                        continue

                    self._using_fallback_excl = False
                else:  # pragma: no cover - fallback non POSIX
                    try:
                        fd = os.open(
                            str(self.path),
                            os.O_CREAT | os.O_EXCL | os.O_RDWR | cloexec,
                            0o600,
                        )
                    except FileExistsError as exc:
                        if time.monotonic() >= deadline:
                            raise self._format_held_error() from exc
                        time.sleep(min(self.poll_interval_seconds, max(0.001, deadline - time.monotonic())))
                        continue
                    self._using_fallback_excl = True

                self._fd = fd
                self._metadata = self._build_metadata(status="held", acquired_at=_utc_now_iso())
                _write_fd_json(fd, self._metadata)
                return self
            except Exception:
                if fd is not None and self._fd is None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                raise

    def update_metadata(self, **fields: Any) -> None:
        if self._fd is None:
            raise RemLockError(f"Impossibile aggiornare metadati: lock non acquisito ({self.path})")
        if "job_id" in fields:
            self.job_id = fields["job_id"]
        if "owner" in fields:
            self.owner = fields["owner"]
        self._metadata = self._build_metadata(status="held", **fields)
        _write_fd_json(self._fd, self._metadata)

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            released = dict(self._metadata)
            released["status"] = "released"
            released["released_at"] = _utc_now_iso()
            try:
                _write_fd_json(fd, released)
            except OSError:
                pass
            if fcntl is not None and not self._using_fallback_excl:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            if self._using_fallback_excl:  # pragma: no cover - fallback non POSIX
                try:
                    os.unlink(self.path)
                except OSError:
                    pass

    def __enter__(self) -> RemLock:
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def _part_idempotency_key(job_id: str, part: WorkPart) -> str:
    """Chiave deterministica di idempotenza: job_id + part_id + hash payload.

    Stesso lavoro (stesso job_id) e stesso pezzo -> stessa chiave tra run
    interrotte e riprese, cosi un worker che deduplica per chiave non applica
    due volte lo stesso effetto esterno. Hash intero, nessun tetto nuovo.
    """
    return _sha256_text(f"{job_id}:{part.part_id}:{part.payload_sha256}")


def _pending_entry(part: WorkPart) -> dict[str, Any]:
    """Intento write-ahead da persistere PRIMA di chiamare il worker."""
    return {
        "index": part.index,
        "part_id": part.part_id,
        "payload_sha256": part.payload_sha256,
        "idempotency_key": part.idempotency_key,
        "started_at": _utc_now_iso(),
    }


def _validate_pending_parts(
    existing_cp: Mapping[str, Any],
    parts_by_id: Mapping[str, WorkPart],
    cp_path: Path,
) -> dict[str, dict[str, Any]]:
    """Valida gli intenti pending alla ripresa come i pezzi completati.

    Checkpoint senza pending_parts -> {}. Ogni voce deve riferire un pezzo
    noto, con hash payload e idempotency_key corrispondenti al lavoro corrente.
    """
    raw = existing_cp.get("pending_parts")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise CheckpointError(f"Campo pending_parts non valido ({cp_path})")
    pending: dict[str, dict[str, Any]] = {}
    for part_id, entry in raw.items():
        if part_id not in parts_by_id:
            raise CheckpointError(f"Pezzo sconosciuto nel checkpoint (pending): {part_id}")
        if not isinstance(entry, dict):
            raise CheckpointError(f"Voce pending non valida per pezzo {part_id}")
        part = parts_by_id[part_id]
        if entry.get("payload_sha256") != part.payload_sha256:
            raise CheckpointError(f"Hash payload non corrispondente per pezzo pending {part_id}")
        if entry.get("idempotency_key") != part.idempotency_key:
            raise CheckpointError(f"idempotency_key non corrispondente per pezzo pending {part_id}")
        pending[part_id] = dict(entry)
    return pending


def _run_with_checkpoint_locked(
    text_or_items: str | Sequence[Any],
    worker: Callable[[WorkPart], PartOutcome | Any],
    cp_path: Path,
    *,
    output_tokens: int,
    model: LeafCostModel | None,
    config: PlannerConfig | None,
    meminfo_path: str | os.PathLike[str],
    status_path: str | os.PathLike[str],
    psi_path: str | os.PathLike[str] | None,
    snapshot: MemorySnapshot | None,
    chars_per_token: float | None,
    namespace: str,
    plan_override: ExecutionPlan | None,
    active_lock: RemLock | None,
    worker_id: Any = None,
    execution_params: Any = None,
    worker_idempotent: bool = False,
    on_pending: Callable[[WorkPart, Mapping[str, Any]], Any] | None = None,
) -> ExecutionResult:
    cfg = config or PlannerConfig()
    initial_model = model or LeafCostModel()

    existing_cp = load_checkpoint(cp_path)
    if existing_cp is not None and model is None and "cost_model" in existing_cp:
        active_model = LeafCostModel.from_dict(existing_cp["cost_model"])
    else:
        active_model = initial_model

    if isinstance(text_or_items, str):
        total_prompt_tokens = estimate_tokens(text_or_items, chars_per_token=chars_per_token)
        max_split_units = max(1, len(text_or_items))
    else:
        seq = list(text_or_items)
        if not seq:
            raise ValueError("La sequenza di input non puo essere vuota")
        serialized_all = [_canonical_json(item) if not isinstance(item, str) else item for item in seq]
        total_prompt_tokens = sum(
            estimate_tokens(s, chars_per_token=chars_per_token) for s in serialized_all
        )
        max_split_units = len(seq)

    mem_snapshot = snapshot or read_memory_snapshot(
        meminfo_path=meminfo_path,
        status_path=status_path,
        psi_path=psi_path,
    )
    psi_info = assess_psi_pressure(mem_snapshot.psi, cfg)

    if plan_override is not None:
        plan = plan_override
        if not plan.fattibile and not cfg.consenti_degrado:
            raise RamGuardError(
                "Piano RAM/PSI non fattibile dichiarato: "
                + str(plan.motivo_non_fattibile or plan.reason)
                + "; degrado non scelto dal chiamante (consenti_degrado)")
    else:
        # Se riprendiamo un checkpoint compatibile gia avviato, manteniamo il suo num_parts
        # per garantire coerenza degli ID dei pezzi tra run interrotte e riprese.
        plan = decide_execution_plan(
            prompt_tokens=total_prompt_tokens,
            output_tokens=output_tokens,
            snapshot=mem_snapshot,
            model=active_model,
            config=cfg,
            max_split_units=max_split_units,
        )
        if existing_cp is not None and "total_parts" in existing_cp:
            try:
                prev_parts = int(existing_cp["total_parts"])
            except (TypeError, ValueError) as exc:
                raise CheckpointError(
                    f"Campo total_parts non valido nel checkpoint ({cp_path})"
                ) from exc
            if 1 <= prev_parts <= max_split_units and prev_parts != plan.num_parts:
                p_tok, o_tok = _part_tokens(total_prompt_tokens, output_tokens, prev_parts, cfg)
                est = active_model.estimate_peak(p_tok, o_tok)
                prev_mode = (
                    PlanMode.WHOLE
                    if prev_parts == 1
                    else (PlanMode.TWO_PASS if prev_parts == 2 else PlanMode.MULTI_PART)
                )
                resumed_degraded = (
                    plan.budget_bytes <= 0
                    or est.estimated_peak_bytes > plan.budget_bytes
                    or (psi_info.min_parts > prev_parts and prev_parts < max_split_units)
                )
                plan = ExecutionPlan(
                    mode=prev_mode,
                    num_parts=prev_parts,
                    budget_bytes=plan.budget_bytes,
                    whole_peak_bytes=plan.whole_peak_bytes,
                    per_part_peak_bytes=est.estimated_peak_bytes,
                    prompt_tokens_per_part=p_tok,
                    output_tokens_per_part=o_tok,
                    degraded_mode=resumed_degraded,
                    reason="Ripresa da checkpoint esistente con partizione originale invariata",
                    snapshot=mem_snapshot,
                    psi_level=psi_info.level.value,
                    psi_budget_factor=psi_info.budget_factor,
                    fattibile=plan.fattibile,
                    motivo_non_fattibile=plan.motivo_non_fattibile,
                    politica=plan.politica,
                    provenienza=plan.provenienza,
                )

    if not plan.fattibile and not cfg.consenti_degrado:
        raise RamGuardError(
            "Piano RAM/PSI non fattibile dichiarato: "
            + str(plan.motivo_non_fattibile or plan.reason)
            + "; degrado non scelto dal chiamante (consenti_degrado)")

    if isinstance(text_or_items, str):
        raw_payloads: list[Any] = split_text(text_or_items, plan.num_parts)
    else:
        raw_payloads = split_items(text_or_items, plan.num_parts)

    parts = build_work_parts(
        raw_payloads,
        total_output_tokens=output_tokens,
        chars_per_token=chars_per_token,
        config=cfg,
    )
    identity = _worker_identity(worker, worker_id)
    exec_params = {
        "output_tokens": output_tokens,
        "chars_per_token": chars_per_token,
        "declared": _identity_value(execution_params),
    }
    job_id = compute_job_id(
        parts, namespace=namespace, worker_identity=identity,
        execution_params=exec_params, output_tokens=output_tokens,
    )
    # Il worker riceve una copia del pezzo con la chiave di idempotenza; il
    # job_id resta calcolato dal manifest (la chiave non entra nel manifest).
    parts = [replace(p, idempotency_key=_part_idempotency_key(job_id, p)) for p in parts]
    if active_lock is not None:
        active_lock.update_metadata(job_id=job_id)

    if existing_cp is not None:
        if existing_cp.get("job_id") != job_id:
            raise CheckpointError(
                f"Checkpoint incompatibile: job_id atteso {job_id}, trovato {existing_cp.get('job_id')}"
            )
        completed_parts: dict[str, dict[str, Any]] = dict(existing_cp["completed_parts"])
        # Verifica integrita dei pezzi gia completati.
        parts_by_id = {p.part_id: p for p in parts}
        for part_id, entry in completed_parts.items():
            if part_id not in parts_by_id:
                raise CheckpointError(f"Pezzo sconosciuto nel checkpoint: {part_id}")
            if not isinstance(entry, dict):
                raise CheckpointError(f"Voce checkpoint non valida per pezzo {part_id}")
            if entry.get("payload_sha256") != parts_by_id[part_id].payload_sha256:
                raise CheckpointError(f"Hash payload non corrispondente per pezzo {part_id}")
        pending_parts = _validate_pending_parts(existing_cp, parts_by_id, cp_path)
    else:
        completed_parts = {}
        pending_parts = {}

    def _current_status() -> str:
        if pending_parts:
            return "in_progress"
        return "completed" if len(completed_parts) == len(parts) else "in_progress"

    def _persist() -> None:
        save_checkpoint(
            cp_path,
            {
                "job_id": job_id,
                "status": _current_status(),
                "plan_mode": plan.mode.value,
                "psi_level": plan.psi_level,
                "psi_budget_factor": plan.psi_budget_factor,
                "total_parts": len(parts),
                "completed_parts": completed_parts,
                "pending_parts": pending_parts,
                "worker_identity": identity,
                "execution_params": exec_params,
                "cost_model": active_model.to_dict(),
            },
        )

    executed_ids: list[str] = []
    skipped_ids: list[str] = []

    for part in parts:
        if part.part_id in completed_parts:
            skipped_ids.append(part.part_id)
            continue

        pending_entry = pending_parts.get(part.part_id)
        misura = None
        outcome = None
        run_worker = True
        if pending_entry is not None:
            # Pezzo avviato ma non completato: l'effetto esterno e' ambiguo.
            # Mai riesecuzione silenziosa: on_pending ha precedenza, poi
            # worker_idempotent, altrimenti stop dichiarato.
            if on_pending is not None:
                reconciled = on_pending(part, pending_entry)
                if reconciled is not None:
                    outcome = _coerce_outcome(reconciled)
                    run_worker = False
            elif not worker_idempotent:
                raise CheckpointError(
                    f"Pezzo {part.part_id} avviato ma non completato (pending): effetto "
                    f"esterno ambiguo, idempotency_key={part.idempotency_key}. Ripresa "
                    "rifiutata per non duplicare l'effetto: passare on_pending per "
                    "riconciliare, oppure worker_idempotent=True se il worker deduplica "
                    "per idempotency_key."
                )

        if run_worker:
            # Write-ahead intent: persistito PRIMA del worker. Se questo
            # salvataggio fallisce, il worker non parte (eccezione propagata).
            pending_parts[part.part_id] = _pending_entry(part)
            _persist()
            if snapshot is None:
                with misura_picco_rss(status_path=status_path) as misura:
                    outcome = _coerce_outcome(worker(part))
            else:
                outcome = _coerce_outcome(worker(part))

        observed_peak = outcome.observed_peak_bytes
        rss_peak = misura.to_dict() if misura is not None else None
        if observed_peak is None and rss_peak is not None:
            delta_picco = rss_peak["delta_peak_bytes"]
            if delta_picco is not None and rss_peak["completo"]:
                observed_peak = int(delta_picco)

        if observed_peak is not None and observed_peak >= 0:
            active_model = active_model.observe(
                prompt_tokens=part.prompt_tokens,
                output_tokens=part.output_tokens,
                observed_peak_bytes=observed_peak,
            )

        # Successo (worker o riconciliazione): completed + rimozione del pending
        # nello STESSO salvataggio atomico.
        completed_parts[part.part_id] = {
            "index": part.index,
            "part_id": part.part_id,
            "payload_sha256": part.payload_sha256,
            "idempotency_key": part.idempotency_key,
            "result": _canonicalize_value(outcome.result),
            "references": [_canonicalize_value(r) for r in outcome.references],
            "observed_peak_bytes": observed_peak,
            "rss_peak": rss_peak,
            "completed_at": _utc_now_iso(),
        }
        pending_parts.pop(part.part_id, None)
        executed_ids.append(part.part_id)
        _persist()

    # Garantisce la persistenza dello stato finale anche se tutti i pezzi erano gia in checkpoint.
    if not cp_path.exists():
        _persist()

    ordered_results = tuple(completed_parts[p.part_id]["result"] for p in parts)
    refs_by_part = {p.part_id: completed_parts[p.part_id]["references"] for p in parts}
    merged = merge_references_with_provenance(refs_by_part)

    return ExecutionResult(
        job_id=job_id,
        plan=plan,
        results=ordered_results,
        merged_references=merged.references,
        reference_provenance=merged.provenance,
        executed_part_ids=tuple(executed_ids),
        skipped_part_ids=tuple(skipped_ids),
        checkpoint_path=cp_path,
        cost_model=active_model,
        lock_path=active_lock.path if active_lock is not None else None,
    )


def run_with_checkpoint(
    text_or_items: str | Sequence[Any],
    worker: Callable[[WorkPart], PartOutcome | Any],
    checkpoint_path: str | os.PathLike[str],
    output_tokens: int = 0,
    model: LeafCostModel | None = None,
    config: PlannerConfig | None = None,
    meminfo_path: str | os.PathLike[str] = DEFAULT_MEMINFO_PATH,
    status_path: str | os.PathLike[str] = DEFAULT_STATUS_PATH,
    psi_path: str | os.PathLike[str] | None = DEFAULT_PSI_MEMORY_PATH,
    snapshot: MemorySnapshot | None = None,
    chars_per_token: float | None = None,
    namespace: str = "ram_guard",
    plan_override: ExecutionPlan | None = None,
    lock_path: str | os.PathLike[str] | None = None,
    use_lock: bool = True,
    lock_timeout_seconds: float = LOCK_TIMEOUT_DEFAULT_SECONDS,
    lock_poll_interval_seconds: float = DEFAULT_LOCK_POLL_INTERVAL_SECONDS,
    worker_id: Any = None,
    execution_params: Any = None,
    worker_idempotent: bool = False,
    on_pending: Callable[[WorkPart, Mapping[str, Any]], Any] | None = None,
) -> ExecutionResult:
    """Pianifica (RAM+PSI), acquisisce lock REM esclusivo, esegue con checkpoint atomico e unisce.

    Con `use_lock=True` (predefinito), acquisisce un lock multi-processo atomico
    prima di leggere o aggiornare il checkpoint, garantendo che una sola REM
    esegua contemporaneamente sullo stesso `lock_path` (predefinito: `<checkpoint>.lock`).

    In caso di interruzione (eccezione o terminazione forzata del processo), tutti i
    pezzi gia completati restano salvati atomicamente e il kernel rilascia il lock.
    Una chiamata successiva riprende dal primo pezzo mancante.

    Exactly-once degli effetti esterni: prima di chiamare il worker per un pezzo
    viene persistito un intento write-ahead (pending_parts) con la sua
    idempotency_key (deterministica da job_id + part_id + hash payload). Se il
    processo muore dopo l'effetto ma prima del salvataggio del completato, alla
    ripresa quel pezzo risulta "avviato ma non completato" e NON viene mai
    rieseguito in silenzio. Il chiamante sceglie la politica:
      - default (worker_idempotent=False, on_pending=None): CheckpointError che
        dichiara il pezzo ambiguo e la sua idempotency_key; il worker non parte.
      - on_pending(part, pending_entry): riconciliazione. Se restituisce un esito
        non-None questo viene adottato come risultato del pezzo (worker NON
        chiamato); se restituisce None dichiara che l'effetto NON e' stato
        applicato e il worker viene eseguito con la STESSA idempotency_key.
      - worker_idempotent=True: il chiamante dichiara che il worker deduplica per
        idempotency_key; il worker viene ripetuto con la STESSA chiave.
    on_pending ha precedenza se entrambi sono forniti. Il worker riceve una copia
    del pezzo con idempotency_key valorizzata. Se il worker solleva eccezione,
    l'intento pending resta persistito (effetto ignoto) e l'eccezione si propaga.
    L'exactly-once reale richiede quindi dedupe del worker per idempotency_key o
    riconciliazione on_pending; in mancanza, stop dichiarato, mai duplicato silenzioso.

    Politica lock dichiarata (punto 07y, non misura): poll
    DEFAULT_LOCK_POLL_INTERVAL_SECONDS (0.05 s); lock_timeout_seconds default
    LOCK_TIMEOUT_DEFAULT_SECONDS (0.0) = nessuna attesa, LockAlreadyHeldError
    immediato al primo conflitto (fail-fast storico, comportamento invariato).
    Un lock_timeout_seconds > 0 esplicito abilita l'attesa fino a scadenza
    (stop del chiamante).
    """
    cp_path = Path(checkpoint_path)
    if not use_lock:
        return _run_with_checkpoint_locked(
            text_or_items,
            worker,
            cp_path,
            output_tokens=output_tokens,
            model=model,
            config=config,
            meminfo_path=meminfo_path,
            status_path=status_path,
            psi_path=psi_path,
            snapshot=snapshot,
            chars_per_token=chars_per_token,
            namespace=namespace,
            plan_override=plan_override,
            active_lock=None,
            worker_id=worker_id,
            execution_params=execution_params,
            worker_idempotent=worker_idempotent,
            on_pending=on_pending,
        )

    effective_lock_path = Path(lock_path) if lock_path is not None else Path(f"{cp_path}.lock")
    with RemLock(
        effective_lock_path,
        timeout_seconds=lock_timeout_seconds,
        poll_interval_seconds=lock_poll_interval_seconds,
        owner=namespace,
    ) as lock:
        return _run_with_checkpoint_locked(
            text_or_items,
            worker,
            cp_path,
            output_tokens=output_tokens,
            model=model,
            config=config,
            meminfo_path=meminfo_path,
            status_path=status_path,
            psi_path=psi_path,
            snapshot=snapshot,
            chars_per_token=chars_per_token,
            namespace=namespace,
            plan_override=plan_override,
            active_lock=lock,
            worker_id=worker_id,
            execution_params=execution_params,
            worker_idempotent=worker_idempotent,
            on_pending=on_pending,
        )
