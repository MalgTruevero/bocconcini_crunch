"""Shim deprecato (rimosso in 6.0): importare da bocconcini.docs.

    Esiste solo perche' i vecchi script facevano ``import bocconcini_docs``.
    Non aggiungere codice qui.
    """
import warnings as _warnings
_warnings.warn("bocconcini_docs e' deprecato: usa bocconcini.docs",
               DeprecationWarning, stacklevel=2)
from bocconcini.docs import *  # noqa: F401,F403
from bocconcini.docs import __all__  # noqa: F401
