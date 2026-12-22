"""Adaptive hardware limits: one public place to inspect them.

Bocconcini does not impose one universal hardware ceiling.  Piece size,
leaf size, output budget, window count, RAM budget and the local/model
reduction route are derived from the measured profile of the machine and
model in use (``calibra()`` / ``profilo_grezzo()``): a small phone and a
big server therefore behave differently.

This module is the stable public facade for that machinery.  It re-exports
the derivation functions and the declared policy constants from the modules
that implement them, so ``from bocconcini import limits`` works the same
from a source checkout, from GitHub and from the PyPI wheel/sdist.

What remains fixed here is only what is not hardware: safety/quality policy
(retry/convergence limits, output-size protection caps, declared Matrioska
profile coefficients until ``calibra_navigazione`` measures the curve).
Those values are named, declared and, where sensible, configurable; they
are never presented as measurements.
"""

from .client import (
    CTX_MARGIN,
    DEFAULT_MAX_TOTAL_TOKENS,
    DEFAULT_MAX_TURNS,
    ESTRAZIONE_OUTPUT_MARGINE_TOKEN,
    ESTRAZIONE_OUTPUT_MAX_TOKEN,
    MAX_OUTPUT_CHARS,
    MAX_REASONING_CHARS,
    MIN_OUT_TOKENS,
    RIDUZIONE_BUDGET_TEMPO_S,
    RIDUZIONE_MAX_GIRI,
    RIDUZIONE_MAX_PEZZI,
    RIDUZIONE_PER_MIN_TOKEN,
    finestra_utilizzabile,
    plan_budget,
)
from .memory import (
    ASK_WINDOWS_OUTPUT_MAX,
    PROFILO_ANSWER_DIVISORE,
    PROFILO_CALLS_BASE,
    PROFILO_CALLS_DIVISORE,
    PROFILO_HOPS_BASE,
    PROFILO_HOPS_DIVISORE,
    PROFILO_INDEX_DIVISORE,
    PROFILO_MARGINE_DIVISORE,
    PROFILO_ROW_BASE,
    PROFILO_ROW_PER_FATTO,
    PROFILO_TOKEN_PER_FATTO,
    PROFILO_WINDOWS_DIVISORE,
    PROFILO_WINDOW_TOKEN_DIVISORE,
    matrioska_profile,
)
from .ram_guard import (
    LeafCostModel,
    PlannerConfig,
    decide_execution_plan,
    read_granted_memory,
    read_memory_snapshot,
)

__all__ = [
    # derivation from measured profile / real space
    "finestra_utilizzabile",
    "plan_budget",
    "matrioska_profile",
    "read_memory_snapshot",
    "read_granted_memory",
    "decide_execution_plan",
    "LeafCostModel",
    "PlannerConfig",
    # removed universal hardware ceilings (None = no universal cap)
    "ASK_WINDOWS_OUTPUT_MAX",
    "ESTRAZIONE_OUTPUT_MAX_TOKEN",
    "RIDUZIONE_MAX_PEZZI",
    # declared policy, not measurements
    "CTX_MARGIN",
    "MIN_OUT_TOKENS",
    "ESTRAZIONE_OUTPUT_MARGINE_TOKEN",
    "RIDUZIONE_BUDGET_TEMPO_S",
    "RIDUZIONE_PER_MIN_TOKEN",
    "RIDUZIONE_MAX_GIRI",
    "DEFAULT_MAX_TOTAL_TOKENS",
    "DEFAULT_MAX_TURNS",
    "MAX_OUTPUT_CHARS",
    "MAX_REASONING_CHARS",
    "PROFILO_INDEX_DIVISORE",
    "PROFILO_ANSWER_DIVISORE",
    "PROFILO_MARGINE_DIVISORE",
    "PROFILO_TOKEN_PER_FATTO",
    "PROFILO_ROW_BASE",
    "PROFILO_ROW_PER_FATTO",
    "PROFILO_HOPS_BASE",
    "PROFILO_HOPS_DIVISORE",
    "PROFILO_CALLS_BASE",
    "PROFILO_CALLS_DIVISORE",
    "PROFILO_WINDOWS_DIVISORE",
    "PROFILO_WINDOW_TOKEN_DIVISORE",
]
