"""Shim deprecato (rimosso in 6.0): importare da bocconcini.memory.

    Esiste solo perche' l'agente malg e i vecchi script facevano
    ``from bocconcini_tree import trova_fatti``. Non aggiungere codice qui.
    """
import warnings as _warnings
_warnings.warn("bocconcini_tree e' deprecato: usa bocconcini.memory",
               DeprecationWarning, stacklevel=2)
from bocconcini.memory import (  # noqa: F401
    trova_fatti, naviga, DocTree, DocNode, ask_stepwise,
)
