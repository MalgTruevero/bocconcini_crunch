## 5.0.3

- Calibration honesty on transport errors: a server dying mid-ladder (OOM, connection lost, HTTP 5xx) is now inconclusive, retried once, and the best passing step is stored flagged degraded with a warning on read, instead of silently becoming a false cognitive verdict. Optional probe_all_steps. Fit-guard now logs instead of swallowing the ceiling step. Fake-server tests added. Thanks to r4mp for the tester report, the defect analysis and the fix (PR #3).

# Changelog

## 5.0.2

### Fixed
- `ask()` is now imported explicitly (single entry point); `ChatReply`
  via `chat_full()` is the single structured exit.
- `_reduce_messages()`: a single request is no longer duplicated by the
  fused branch — reduction is refused instead of compressing.
- `naviga()` / `ask_stepwise()` accept any client with `chat_full()`;
  no longer crash on clients without private `_prompt_tokens()`.
- `_grounded_value()`: separator normalisation (`, ; : / = + -`, "e"/"and"/"o")
  — same words, same order, different punctuation now match; paraphrase
  is still refused.
- `ask_stepwise`: windows are never dropped by a shared budget; synthesis
  is a copy task with format validation (`N1: valore`, one per line).
- `albero_codice`: no phantom empty line for files ending in `\n`.
- Restored shims `bocconcini_tree.py` / `bocconcini_docs.py` (deprecated)
  and `bocconcini._stitch`; new CLI `python3 -m bocconcini`.
- **Fixed ceiling removed (Malg, 2026-12-10):** `plan_budget()` no longer
  caps one turn to `ABS_MAX_TURN_TOKENS` (8192) — the budget is the free
  space in the window. The `*2` retry caps in `chat_full()` are gone too:
  a retry now uses all the free space. If `max_tokens` is larger than the
  free space, the reply reports it in `meta["max_tokens_crushed"]`.
  In `naviga()`, a passed `max_tokens` is now a ceiling, not an override:
  it can no longer exceed the measured window. In `ask_stepwise`, if the
  synthesis budget is smaller than the draft, the draft is used directly
  instead of calling the model with a budget that cannot hold it.

### Changed
- All tests and diagnostics moved to `tests/` (13 files); `sys.path`
  in each test points at the repo root. README now documents the single
  entry point `ask()` and the single exit `ChatReply`, the correct
  default server `http://127.0.0.1:8082`, and `pip install bocconcini`.
- Deleted 19 stale `.bak*` copies in `bocconcini/` (untracked, ignored by
  `.gitignore`, all preserved in the safety backup
  `~/backup_bocconcini_20261209_notte.tar.gz`).

### Verified (live, Termux / S20 Ultra, KoboldCpp, smol-tools-4b)
- 31/31 + 12/12 checks; `ask("ok")` in 4.7 s; prompt over the cognitive
  window refused cleanly (`cognitive_overflow`) in 0.3 s;
  `ask_stepwise` 6/6 needles in 331.9 s on a document 10x the window.

### Known limits
- Slow on the phone by design (local 4B): ~5 s per `ask()`, ~5-6 min
  for 6 needles in a large document. Keep the phone charging for long tests.
- `naviga()` on large documents with a small model is still weak (1/6
  last measured, not retested in 5.0.2). Use `ask_stepwise`.
- First temperature read still returns the default 30.0 C; the second
  read is the real value.


## 5.0.1

### Fixed
- ask_stepwise: paraphrase-tolerant fuzzy target search (exact match no longer required).
- ask_stepwise: adaptive per-target window cap derived from term frequency (frequent words no longer explode sub-calls).
- ask_stepwise: extraction prompt tolerates identifiers/paraphrase instead of requiring the literal target phrase.
- prepare_matrioska_tree: duplicate facts carry occurrence counts instead of being silently dropped.

### Verified
- Real-model test on a Python tutorial 10x the context window: 6/6 needles, 7 sub-calls, largest prompt 676 chars.


## 5.0.0

### Changed (breaking)
- `bocconcini` is now a package (`bocconcini/`) with submodules `client`, `memory`, `docs`, `rami`.
- One public entry point: `from bocconcini import ...`. The facade exports 20 names in `__all__`; private helpers are no longer reachable from the package root.
- The local `libreria_bocconcini` import path is retired.

### Added
- `prepara_albero_ricco`: summaries enriched with deterministic facts.
- Tree/facts API exposed: `DocTree`, `DocNode`, `TreeError`, `ask_stepwise`, `trova_fatti`, `calibra_navigazione`.

### Fixed
- Tool results survive budget reduction intact, verified end to end through `chat_full(auto_reduce=True)`: a 10,361-token history against a 2,048-token cognitive window still delivers the tool datum to the answer.
- Early-read data survives a later large payload (permanent A/B, 59 checks).

## 4.4.0

### Added
- Lossless spill (`bocconcini_rami`): during a loop, oversized message content
  moves to disk and the prompt keeps a one-line index entry with its address.
  Nothing is deleted. The model reopens a branch by id and gets byte-identical
  content. The append-only index keeps the prefix stable for KV-cache reuse.
- `pin: True` keeps a message inline at any size.

### Fixed
- Reduction discarded messages by AGE. In an agent loop the oldest messages are
  the tool results - the evidence just fetched. Measured reproducer: a 3368-token
  loop was cut to 92 tokens, 3 of 5 messages deleted, the answering payload lost,
  ending in "nothing to reduce except the request". With spill: 195 tokens,
  5 of 5 messages kept, answering payload intact, nothing deleted.
- A/B on the real reduction path, same 6-message conversation with an early
  reading and a later bulky payload: spill on keeps 6/6 messages and the early
  reading; spill off drops 3 messages and loses it. Deterministic, no model.
