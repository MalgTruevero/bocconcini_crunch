## 5.1.0

### Fixed
- Natural-question windows now find the definition site. The CI suite
  `tests/test_finestre_naturali.py` had been red since 5.0.5 (6/7): for
  "versione della libreria" the four candidate windows never contained
  the version value, which occurs exactly once at its definition
  (`__version__ = "..."`), because prose windows merely mentioning both
  words outscored it. That failure also masked the next CI suite
  (cognitive ladder, 18 checks), which was skipped on every run.
  `_partial_windows` now gives a declared definition bonus
  (`PARTIAL_BONUS_DEFINIZIONE`) when the occurrence generating a window
  is itself the assigned/defined name of a query term or synonym
  (`__version__ = "5.1.0"`, `version: 8.8.8`, `base_url = "http://..."`);
  after ":" only a literal string/number value counts, so a type
  annotation (`version: str`) or a synonym map entry does not. A prose
  mention with an assignment merely nearby gets no bonus, and an
  unrelated assignment is not promoted. When the exact question phrase
  appears in prose, the definition-aware partial windows are merged
  alongside the channel windows instead of trusting prose alone.
  Windows stay verbatim candidates; the model still decides.
  Suite now 7/7, cognitive ladder runs again (18/18).
- Module and package version aligned at 5.1.0.

## 5.0.9

### Fixed
- `trova_fatti`: word-form units are now found whole. The scan caught
  symbol units (`184.6 kPa`, `21.5 °C`) and whole dates, but missed the
  common forms used everywhere in real manuals: `80 litri`, `80 L`,
  `65 gradi`, `24 mesi`, `2 anni`, `30 minuti`, `2 ore`, `100 euro`,
  `100 €` — those numbers never became candidate facts. The declared
  unit registries now include `L` and `€` (case-sensitive symbols) and
  Italian/English spelled-out units, singular and plural (litro/litri,
  grado/gradi, mese/mesi, anno/anni, minuto/minuti, ora/ore, euro,
  giorno/giorni, settimana/settimane, chilometro/chilometri, metro/metri,
  chilo/chili, grammo/grammi, percento; liter/liters, degree/degrees,
  month/months, year/years, minute/minutes, hour/hours, day/days,
  week/weeks, percent, euros). Prose is still not swallowed:
  `5 cats and 3 dogs` yields no measurement.
- Module and package version aligned at 5.0.9.

## 5.0.8

### Added
- `document_guarantee` policy: default `"declared"` (every Matrioska
  renunciation declared in `reply.meta["document_guarantee"]`); `True` /
  `"required"` raises `ModelError(kind="document_guarantee_unavailable")`
  instead of falling back to ordinary chat. Constructor and per-call in
  `chat_full`.
- Single log file `~/bocconcini.log` (`BOCCONCINI_LOG_FILE` to change or
  disable with `off`/`none`/`0`): start/end/error with numbers and
  duration, no content, no secrets.
- Temperature-aware pause before each Matrioska leaf:
  `max(0, int(temp)-40)` seconds (41 C → 1 s, 42 C → 2 s); missing
  reading means no pause, never an error.
- Weekly update check: if PyPI has a newer version, `ask()` appends an
  English prompt asking whether to update. Update only on explicit user
  action: `python -m bocconcini --update` or `bocconcini.update_now()`.
  No automatic update. Opt-out: `BOCCONCINI_NO_UPDATE_CHECK=1`.
- `trova_fatti`: new `data` fact type — whole dates (`17 March 2031`,
  `March 17, 2031`, `3 gennaio 2030`, ISO and numeric), no longer
  split into month name + year fragments.
- `ask_stepwise` tri-state result: found / `NOT FOUND` explicitly
  declared / `MISSING_FIELD` (empty reply or label with no field),
  rendered as `N<k>: MISSING_FIELD` with `meta["target_status"]` and
  separate `missing_field_count` / `not_found_declared_count`;
  preserved across checkpoint resume. Silence is no longer counted
  as declared absence.

### Changed
- Stronger value–object–attribute anchoring: BM25 finds the sentence,
  then a relation check verifies negations, conditions, time references,
  limit vs measurement, examples; unproven relation → declared NOT
  FOUND, never a silently accepted value with the wrong owner.
- General checkpoint (`ram_guard`) bound to worker identity, execution
  parameters and `output_tokens`; write-ahead intent with idempotency
  key: no silent duplicates after interruption, uncertain resume
  declared with `CheckpointError` (`on_pending` or
  `worker_idempotent=True` to reconcile). True exactly-once for external
  effects requires worker cooperation — declared.
- `ask_stepwise` checkpoint: save errors declared
  (`meta["checkpoint_status"]`, log warning); corrupted checkpoint
  quarantined with bytes preserved; identity covers model, client and
  configuration (`client_id` declarable); old identity-less checkpoints
  declared mismatch, never silently resumed.
- Splitter respects the limit even for indivisible Python units:
  logical boundaries preferred, otherwise sub-split at text
  boundaries/whitespace or hard-cut within the limit; all content
  preserved (concatenation rebuilds the original).
- Internal dead code removed: one public door, `ask()` in, `ChatReply`
  out; old scripts entering through internal functions no longer run.

### Fixed
- `trova_fatti` scan no longer misses whole measurements such as
  `184.6 kPa`: extensible unit registry (Pa/kPa/MPa/GPa, bar, Nm,
  km/h, m/s, °C/°F, %, kWh, mAh, Ω, dB, spelled-out units),
  case-sensitive symbols so prose is not swallowed. Fragments
  contained inside a whole measurement/date are suppressed and
  declared in `ultimo_trova_fatti`. An exotic unit outside the
  declared registry is still missed — declared, extensible.
- `_coverage_reduce` no longer returns empty context for non-empty
  input; budget reduction stays declared, not "lossless".
- `_fit_batches` no longer passes windows larger than the available
  space: sub-split within the space, nothing lost.
- Extracted-values registry and locator hint now actually reach the
  prompt (two `if False` branches blocked them).
- Gemini: `extra_content.google.thought_signature` preserved in tool
  calls (streaming and non-streaming), no more HTTP 400 on the next turn.
- Module and package version aligned at 5.0.8.

## 5.0.5

### Changed
- Hardware limits are derived from measurements, not fixed ceilings:
  ask-windows output (was capped at 128), extraction output (was 400),
  reduction routing (was 12 pieces), docs/view budgets (were
  2000/4000/1200) and Matrioska window size (was usable*2 chars with an
  implicit chars-per-token) now follow the calibrated window, measured
  chars-per-token, measured speed and real RAM. A small phone and a big
  server behave differently with the same code. Remaining fixed numbers
  are declared, named, configurable safety/quality policy.
- Without a measured/declared profile, paths that need a budget declare
  themselves infeasible instead of inventing one.

### Fixed
- Python splitter never cuts inside strings, docstrings or parentheses;
  an indivisible unit stays whole, declared `oversize`.
- RAM guard reads cgroup v2/v1 quota when present and budgets against
  the granted quota; unreadable Android per-app limit is declared, not
  invented. Learned leaf cost records the real RSS peak.
- Defective token counters and impossible RAM-model values (NaN, inf,
  negative, bool as measurement) are refused loudly.
- Grounding accepts Markdown-wrapped correct values, still rejects
  decoys/absent values.
- API key over plain HTTP to non-loopback addresses is refused unless
  `allow_insecure_http_api_key=True` is explicitly set.

## 5.0.4

- Internal RAM guard behind the one door (`ask()` in, `ChatReply` out),
  deterministic Python parents, shorter leaves with per-leaf checkpoints
  and resume, strong errors with partial work saved, container IDs with
  level/group/leaf range, stopword sets separated by purpose.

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
