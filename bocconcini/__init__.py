"""bocconcini - Local LLM client for small usable windows."""

# UN SOLO INGRESSO: ask() e' la porta principale (bocconcini.ask).
# E' importata qui in modo ESPLICITO, non solo tramite `from .client import *`:
# se qualcuno toglie quella riga, ask() non deve sparire.
from .client import (
    LlamaCppClient, OpenAICompatClient, ChatReply, ModelError, Chunk,
    split_text, iter_chunks, detect_kind, estimate_tokens,
    LlamaServerTokenizer, split_thinking, parse_tool_calls_from_text,
    extract_local, ask_stepwise, get_model_info,
    ask, check_server_status, get_n_ctx, plan_budget, finestra_utilizzabile,
    split_text_adaptive, iter_chunks_adaptive, invia_adattivo,
    lavoro_atomico, recupera_continuazione_dopo_crash,
    check_for_update, update_now,
)
from .client import _stitch  # compatibilita' con test_bocconcini.py (era b._stitch nel monolite)
from .memory import (
    DocNode, DocTree, TreeError, etichetta, naviga, albero_codice,
    trova_fatti, prepara_albero_ricco, matrioska_profile, prepare_matrioska_tree, calibra_navigazione,
)
from .rami import Spill, spill_messaggi
from . import ram_guard
from .ram_guard import (
    RamGuardError, LeafCostModel, PlannerConfig, ExecutionPlan,
    MemorySnapshot, read_memory_snapshot, snapshot_ram_grezzo,
    decide_execution_plan, assess_psi_pressure,
)

__all__ = [
    "LlamaCppClient", "OpenAICompatClient", "ChatReply", "ModelError",
    "Chunk", "split_text", "iter_chunks", "detect_kind", "estimate_tokens",
    "LlamaServerTokenizer", "split_thinking", "parse_tool_calls_from_text",
    "extract_local", "ask_stepwise", "get_model_info",
    "ask", "check_server_status", "get_n_ctx", "plan_budget", "finestra_utilizzabile",
    "split_text_adaptive", "iter_chunks_adaptive", "invia_adattivo",
    "lavoro_atomico", "recupera_continuazione_dopo_crash",
    "check_for_update", "update_now",
    "DocNode", "DocTree", "TreeError", "etichetta", "naviga", "albero_codice",
    "trova_fatti", "prepara_albero_ricco", "matrioska_profile", "prepare_matrioska_tree", "calibra_navigazione",
    "Spill", "spill_messaggi",
    "ram_guard", "RamGuardError", "LeafCostModel", "PlannerConfig",
    "ExecutionPlan", "MemorySnapshot", "read_memory_snapshot",
    "snapshot_ram_grezzo", "decide_execution_plan", "assess_psi_pressure",
]

from . import client, docs
from .client import *
from .client import __version__
__all__ = sorted(set(__all__) | set(client.__all__) | {"docs", "__version__"})
