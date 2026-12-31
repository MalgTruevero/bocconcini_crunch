# bocconcini

**Small bites for small models.**

A zero-dependency Python library for local LLMs with a genuinely small
usable context window — Android/Termux, Raspberry Pi, old laptops,
air-gapped machines.

> A child wants to eat an enormous cake. He has a small mouth: the cake
> does not fit, and if you force it in all at once, he chokes. The answer
> is to feed it in *bocconcini* — small bites. That is the whole idea.
> ([STORIA.md](STORIA.md) tells the story.)

## The problem, in plain words

A local model may advertise an 8k context window but stop understanding
around 2k. When a document is too long, most pipelines do one of three
things, all silently:

1. **Truncate** it — the middle or the end disappears.
2. **Compress** it into a summary — and the summary deletes the exact code
   or number you were looking for.
3. **Split** it in the middle of a string or a word.

Then you ask for a code buried in the document and the model invents one —
because the pipeline removed it before the model ever saw it. The model
gets blamed for a lie the pipeline told.

bocconcini fixes the pipeline, not the model:

- After a **one-time calibration on your own configuration**, it knows
  the window your model really understands (the *cognitive window*) and
  how fast your device is, and sizes every bite accordingly. It was born
  on a Samsung S20 Ultra, but no number from that phone is copied into
  your setup: bocconcini is modular and **self-adapts to the machine and
  model it runs on** — if you calibrate it.
- It **prepares the information without throwing anything away**: Python
  reads everything, the model sees small verbatim pieces, one task at a
  time, and decides.
- When something cannot be done honestly, it **refuses or says so** in the
  result metadata — never a silent degradation.

No compression. No embeddings required. No runtime dependencies.
Python 3.7+.

## Who this is for — and who it is not for

**For you if:** you run a small model locally (llama.cpp, KoboldCpp,
Ollama), on modest hardware, and you cannot afford to lose exact values —
codes, IDs, measurements, log lines — inside long documents. Or you want
a library you can read entirely, with nothing to install besides Python.

**Not for you if:** you need PDF/Office parsing, semantic search over a
large collection with embeddings, or a big agent framework with every
integration. LangChain, LlamaIndex and llmware do those things better.
bocconcini does one job: honest preparation of information for a small
local model.

## Install

```bash
pip install bocconcini
```

That is all. There is nothing else to install: zero runtime dependencies.

## First try — no model, no server

You can see the idea working before running any model. `trova_fatti`
("find facts") reads every character of a document and returns codes, IDs
and measurements with the sentence around them. No model call, no
compression:

```python
from bocconcini import trova_fatti

doc = "filler " * 4000 + "The unlock code is ALFA-1." + "filler " * 4000
print(trova_fatti(doc))
```

Python reads everything; nothing is summarized away. On the reference
phone (Samsung S20 Ultra, 4B model), this mechanism found 4/4 hidden codes
in 52 seconds where blind compression found 0/4 in 42 minutes.

## Step 0 — Calibrate once, on your configuration

**Do not skip this.** bocconcini does not guess how big a bite your model
can chew. It measures it, once, on your device, with your model and your
server settings:

```python
import bocconcini as b

client = b.LlamaCppClient()      # your local server
print(client.calibra())          # e.g. 2048 — the window it really understands
```

Calibration sends the model needle-in-the-middle probes of growing size
and records the largest size it actually passed, plus timing probes that
measure your device's real speed. It takes minutes on a phone. That is
the one-time cost.

Afterwards the result is **saved on disk, keyed to that model and context
size**, and every later run reads it back: chunk sizes, prompt budgets,
timeouts and Matrioska windows are computed from *your* measurements, so
the bites are optimal for *your* device — a Raspberry Pi, an old laptop
and a gaming PC each get their own numbers. Re-run `calibra()` only when
you change model, context size, or hardware. If you already know your
limit, set it by hand with `cognitive_limit=` or the
`BOCCONCINI_COGNITIVE_LIMIT` environment variable. Two knobs change how the
ladder behaves on unstable servers: transport failures (HTTP 5xx, connection
reset) are retried with a short backoff and treated as *inconclusive* — the
best passing step is stored flagged `degraded: true` instead of silently
becoming the verdict — and `probe_all_steps=True` (or
`BOCCONCINI_PROBE_ALL_STEPS=1`) keeps climbing after a wrong answer and stores
the largest passing step.

**If you never calibrate, it is a mess** — and the library will not hide
it: with no measurement it can only trust the nominal window, so prompts
may be far larger than the model understands. The server accepts them,
no error is raised, and the answers quietly get wrong. Calibration is
never started implicitly, because it costs minutes: you run it once, on
purpose, and then bocconcini adapts itself to your configuration.

## Adaptive: a small phone and a big server behave differently

Yes — that is the point, and since 5.0.5 it is enforced, not just intended.
Hardware limits (piece size, leaf size, output budget, number of windows,
RAM budget, whether reduction goes through the model or stays local) are
**derived from measurements of your configuration** — the calibrated
cognitive window, measured chars-per-token, measured speed (tokens/second
and prefill), real free RAM and, when present, the cgroup quota actually
granted to the process. The same document therefore produces small bites
and local reduction on a phone, and much larger bites and model reduction
on a fast server with a big window. No number measured on the reference
phone is imposed on your machine, and no universal ceiling tuned on one
device caps another.

What remains fixed is only what is not hardware: safety and quality policy
(retry/convergence limits, output-size protection caps, declared
coefficients of the Matrioska profile until `calibra_navigazione` measures
the real curve). Those are named, declared in result metadata with their
provenance, and configurable — never disguised as measurements. When a
needed measurement is missing, bocconcini says so (declared infeasible or
declared fallback) instead of inventing a budget.

## Talking to a model — one way in, one way out

bocconcini has **one entry point** and **one exit point**. Learn these two
and you know the library.

### In: `ask()`

```python
import bocconcini as b

print(b.ask("Answer with one word: ok"))
# -> 'ok'
```

`ask()` connects to your local server (default `http://127.0.0.1:8082`,
KoboldCpp / llama.cpp), works inside the calibrated window from Step 0,
refuses instead of silently truncating, and completes an answer that was
cut by the token limit. It returns a plain string.

From the terminal, the same entry point:

```bash
python3 -m bocconcini "your question"     # ask()
python3 -m bocconcini --check             # is the server alive?
python3 -m bocconcini --split file.txt    # print chunks, nothing lost
```

### Out: `ChatReply`

When you want to know *what really happened* — how big the measured
window was, how many tokens were really sent, whether anything was cut —
use the structured exit:

```python
import bocconcini as b

client = b.LlamaCppClient()
reply = client.chat_full("Answer with one word: ok")

print(reply.text)    # 'ok'          the answer
print(reply.tokens)  # 2             tokens generated
print(reply.meta)    # {'cognitive_limit': 2048, 'n_ctx': 4096, ...}
```

`ask()` is simply `chat_full()` with `.text` returned. The `meta`
dictionary is the honesty report: measured cognitive window, real prompt
tokens, and explicit flags such as `meta["max_tokens_crushed"]` (you asked
for more output than the window allows) or `meta["truncated"]`. Nothing
is hidden.

## Big documents: Matrioska (`ask_stepwise`)

This is the heart of the library. A document can be ten times larger than
the window the model understands. Instead of compressing it, Matrioska
works like the nesting dolls it is named after:

1. Python searches the **whole** document for each thing you want to find.
2. The model sees only **small verbatim windows** around the candidates,
   **one target at a time**, each in a fresh context — it never has to
   remember what it already did.
3. The findings accumulate **outside** the model, in Python, so nothing
   is ever evicted.

```python
import bocconcini as b

client = b.LlamaCppClient()
result = b.ask_stepwise(
    client,
    documento=long_text,                 # far larger than the window
    question="Report the exact code and value for each case.",
    targets=[
        ("request limit", "request limit for enterprise clients: code and value"),
        ("rollback timeout", "rollback timeout on replicated shards: code and value"),
    ],
)
print(result["text"])   # one line per target: N1: ... / N2: MISSING
print(result["meta"])   # found_count, ungrounded_count, sub_calls
```

Measured live on a Samsung S20 Ultra (smol-tools-4b via KoboldCpp,
cognitive window 2048): 6/6 needles in a 65,333-character document
(~20,417 tokens, 10x the window), 7 sub-calls, largest prompt 676
characters, nothing invented (`ungrounded=0`).

Use `ask_stepwise` for large documents. The older `naviga()` tree
navigation is exploratory: its last live measure on large documents was
1/6. It is kept for experiments, not recommended.

## The other pieces, briefly

- **Chunking that respects structure** — `split_text` / `iter_chunks`
  split text, Python and JSON, preferring logical boundaries. Since
  5.0.8 the limit is respected even for a single indivisible Python
  unit larger than the limit: logical boundaries within the limit are
  preferred, otherwise the unit is sub-split at text boundaries or
  whitespace, or hard-cut within the limit — all content is preserved
  (concatenating the chunks rebuilds the original). Chunks carry
  their exact position in the source.
- **Calibration profile** — only a passed probe is stored, with no
  expiry: it is a property of your model and configuration, not of the
  moment. Budgets are derived from those measurements, with no fixed
  ceilings tuned on one device.
- **Lossless spill** — in a conversation loop, oversized content goes to
  disk and the prompt keeps a one-line index with its address. The model
  reopens a branch by id and gets byte-identical content. `pin: True`
  keeps a message inline at any size.
- **Document tree** — `DocTree`, `albero_codice` (lossless AST partition
  of Python code), `prepara_albero_ricco` for structured navigation.
- **Honest errors** — if a prompt does not fit the cognitive window, you
  get `ModelError(kind="cognitive_overflow")`, not a silent cut. If the
  server is down, `ModelError(kind="connection")`.

Some public names are Italian (`trova_fatti`, `contesto`,
`invia_adattivo`). They are kept as-is: they are where the library comes
from.

## Servers

Default base URL: `http://127.0.0.1:8082` (KoboldCpp / llama.cpp).
Override with the `BOCCONCINI_BASE_URL` environment variable. Ollama and
OpenAI-compatible servers go through `OpenAICompatClient`. An API key is
never sent over plain HTTP to a non-loopback address (a private LAN IP is
not a safe channel): use HTTPS, or explicitly opt in with
`allow_insecure_http_api_key=True` if you really mean it.

**Verification status, honestly:** verified live only with KoboldCpp on a
Samsung S20 Ultra with smol-tools-4b. llama.cpp native, Ollama and cloud
paths are implemented but **not verified live**. Independent tests on
other configurations are exactly what this project needs most.

## Tests

```bash
python tests/test_bocconcini.py
python tests/test_regressioni.py
python tests/test_sintesi_ab.py
python tests/benchmark_tank.py --no-model   # scan only, milliseconds
python tests/test_finestre_naturali.py      # 7/7 natural-question windows
                                            # failure ("versione della
                                            # libreria" does not surface the
                                            # __version__ line in the huge
                                            # client.py) — declared, not hidden
```

## License and name

MIT. Use it, copy it, build on it.

"BOCCONCINI" reads like mozzarella to an English speaker. It is not: it
means *small bites*. Keeping the name and the story ([STORIA.md](STORIA.md))
when you fork and republish is a courtesy, not a licence requirement.

The package on PyPI is `bocconcini`; the repository is `bocconcini_crunch`.
Italian edition: [README.it.md](README.it.md).


## Contributors

- **r4mp** — tester report on very different hardware (124 GB host, Qwen 35B via llama.cpp, verified cognitive window of at least 45,104 tokens), found two bogus cached calibration windows caused by transport errors and a silent fit-guard skip, and contributed the fix with fake-server tests (PR #3).

- [John6666](https://huggingface.co/John6666) — first independent tester of the public kit (Hugging Face forum, 29 Dec 2026): full 10x run, 4/4 exact values plus a correct NOT FOUND, and three precise findings (weak anchoring check, trova_fatti missing a kPa value and a split date, empty field counted as missing_declared).
- [nootxlm](https://huggingface.co/nootxlm) (1OF1 · Agent Embassy) — second independent tester, first on an ordinary home PC (16 GB RAM, Ministral 3 8B): 10x run, 4/4 exact values plus a declared NOT FOUND, independently confirming the trova_fatti scan misses.

## What changed in 5.1.0

- **Natural questions find the definition site.** For a question like
  "versione della libreria", candidate windows that merely mentioned
  both words in prose used to outscore the one window containing the
  actual definition (`__version__ = "5.1.0"`), so the value never
  reached the model. A window whose occurrence is itself the
  assigned/defined name of a query term now gets a declared definition
  bonus; a type annotation or a nearby unrelated assignment does not.
  The natural-windows suite is green again (7/7) and no longer masks
  the cognitive-ladder suite in CI.
- Module and package version aligned at 5.1.0.

## What changed in 5.0.9

- **`trova_fatti` scan: word-form units found whole.** Symbol units and
  whole dates already worked; the common manual forms did not:
  `80 litri`, `80 L`, `65 gradi`, `24 mesi`, `2 anni`, `30 minuti`,
  `2 ore`, `100 euro`, `100 €` were missed, so those numbers never
  became candidate facts. The declared unit registries now include
  `L`, `€` and Italian/English spelled-out units (singular and plural).
  Prose is still not swallowed: `5 cats and 3 dogs` is not a measurement.
- Module and package version aligned at 5.0.9.

## What changed in 5.0.8

- **Stronger value–object–attribute anchoring.** BM25 finds the sentence,
  then a relation check verifies negations, conditions, time references,
  limit vs measurement, and examples. If the relation is not
  demonstrated, the result is a declared NOT FOUND — a value with the
  wrong owner is never silently accepted.
- **`trova_fatti` scan: whole measurements and whole dates.**
  `184.6 kPa` is now found as one measurement (extensible unit
  registry: Pa/kPa/MPa/GPa, bar, Nm, km/h, m/s, °C/°F, %, kWh, mAh,
  Ω, dB and spelled-out units; symbols are case-sensitive so prose is
  not swallowed). Dates are a new `data` fact type, found whole:
  `17 March 2031`, `March 17, 2031`, `3 gennaio 2030`, ISO and
  numeric dates — no more `March` and `2031` as separate fragments.
  Fragments contained inside a whole measurement/date are suppressed
  and declared in `ultimo_trova_fatti`. Honest limit: an exotic unit
  outside the declared registry is still missed; the registry is
  extensible.
- **Empty field is not NOT FOUND.** `ask_stepwise` is tri-state:
  value found, `NOT FOUND` explicitly declared by the model, or
  `MISSING_FIELD` when the model replies empty or with a label and no
  field. The text renders `N<k>: MISSING_FIELD`, never a flat
  NOT FOUND, and `meta["target_status"]` carries per-target status
  with separate `missing_field_count` / `not_found_declared_count`.
  Silence is no longer counted as declared absence; the state is
  preserved across checkpoint resume.
- **`document_guarantee` policy.** Default `"declared"`: every Matrioska
  renunciation is declared in `reply.meta["document_guarantee"]`. Set it
  to `True` / `"required"` and, if the document guarantee cannot be
  provided, you get `ModelError(kind="document_guarantee_unavailable")`
  instead of a silent fall back to ordinary chat. Settable on the
  constructor and per call in `chat_full`.
- **General checkpoint (`ram_guard`) tied to identity.** The checkpoint
  is bound to the worker identity, execution parameters and
  `output_tokens`: a different worker no longer silently reuses the
  previous result. The intent is saved before the worker runs
  (write-ahead) with an idempotency key: after an interruption there are
  no silent duplicates; an uncertain resume is declared with
  `CheckpointError`, reconcilable with `on_pending` or
  `worker_idempotent=True`. True exactly-once for external effects
  requires the worker's cooperation — that is declared, not promised.
- **`ask_stepwise` checkpoint honesty.** Save errors are no longer
  hidden (`meta["checkpoint_status"]`, warning in the log); a corrupted
  checkpoint is declared and quarantined with its bytes preserved; the
  checkpoint identity also covers model, client and configuration
  (`client_id` can be declared); old checkpoints without identity are
  declared a mismatch, never silently resumed.
- **`_coverage_reduce`** no longer returns an empty context for non-empty
  input; a reduction to budget stays declared, not "lossless".
- **`_fit_batches`** no longer lets windows larger than the available
  space through: they are sub-split within the space, nothing lost.
- **The registry of already-extracted values and the locator hint now
  really reach the prompt** (two `if False` branches used to block them).
- **Gemini:** `extra_content.google.thought_signature` is preserved in
  tool calls (streaming and non-streaming), so the next turn no longer
  gets HTTP 400.
- **Single log file `~/bocconcini.log`** (change or disable it with the
  `BOCCONCINI_LOG_FILE` variable, `off`/`none`/`0` to disable):
  start/end/error entries with numbers and duration, no content, no
  secrets. Follow it live with `tail -f ~/bocconcini.log`.
- **Temperature-aware pause before each Matrioska leaf**, based on the
  phone's temperature (41 C → 1 s, 42 C → 2 s, formula
  `max(0, int(temp)-40)`); a missing reading means no pause, never an
  error.
- **Weekly update check.** Once a week, if PyPI has a newer version,
  `ask()` appends an English prompt asking whether to update. The update
  starts ONLY on an explicit user action: `python -m bocconcini --update`
  or `bocconcini.update_now()`. No automatic update. Opt out with
  `BOCCONCINI_NO_UPDATE_CHECK=1`.
- **Internal dead code removed.** One public door remains: `ask()` in,
  `ChatReply` out; old scripts that entered through internal functions
  no longer run.
- Module and package version aligned at 5.0.8.

## What changed in 5.0.5

An audit pass on the honesty guarantees, fixed one point at a time on the
reference phone, each with a targeted test before/after and the same live
4-needle empirical test (3/3 present needles found, the absent one
correctly missing, before and after every point):

- **Fixed ceilings removed from hardware decisions.** Output caps of 128
  and 400 tokens, a 12-piece reduction limit, fixed docs/view budgets
  (2000/4000/1200) and a window size computed with an implicit
  chars-per-token are gone: those values now derive from the calibrated
  window, measured chars-per-token, measured speed and real RAM. On the
  reference phone the ask-windows output budget went 128 → 824 tokens; on
  a large-window server the same code allows 30,000. Remaining fixed
  numbers are declared safety/quality policy, named and configurable.
- **Python splitter** never cuts inside a string, docstring or
  parentheses; an indivisible unit stays whole and is declared oversize.
- **RAM guard** reads cgroup v2/v1 limits (`memory.max`/`memory.current`)
  when present and budgets against the quota actually granted, not just
  global free RAM; on Android, where the per-app limit is not readable,
  that is declared instead of invented. The learned leaf cost now records
  the real RSS peak during the work, not the final delta.
- **Validation**: a defective token counter (negative, NaN, zero on
  non-empty text) and impossible RAM-model values (NaN/inf/negative,
  `True` as a measurement) are refused loudly instead of silently
  becoming zero or exploding later.
- **Grounding** accepts a correct value the model wrapped in Markdown
  (`**CHARLIE-3333**`) while still rejecting decoys and absent values.
- **API key over HTTP**: refused for non-loopback addresses unless you
  explicitly opt in (see Servers above).
- Module and package version aligned at 5.0.5.

Honest limits, unchanged: verified live only with KoboldCpp on the
reference phone; `naviga()` remains exploratory (last live measure 1/6 on
large documents — use `ask_stepwise`); Matrioska profile coefficients are
declared policy until `calibra_navigazione` measures the curve on your
configuration; without calibration some paths now declare themselves
infeasible instead of guessing a budget.

## What changed in 5.0.4

Born from real RAM pressure running a local chatbot on a phone: Android could kill the process during long documents, model-written parents rewrote and confused leaf findings, and a crash lost all completed work.

- Internal RAM guard behind the same one door: ask() in, ChatReply out.
- Deterministic Python parents when the deduplicated union fits; model only when compression is needed.
- Shorter leaf output, per-leaf checkpoints, resume interrupted runs only.
- Strong errors stop loudly with completed partial work saved.
- Container IDs carry level/group/leaf range: cont_L2_000_0000-0003.
- Stopword sets separated by purpose; fact frequency counts token boundaries, not substrings.
- Module and package version aligned at 5.0.4.

Phone tests: 31+12+25+17+15+18 checks, zero failed; ask() live on KoboldCpp. Long live needle verdict on final code and real-PC behaviour still need independent testing.
