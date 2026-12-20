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
  split text, Python and JSON without ever cutting inside a string or an
  escape sequence. Chunks carry their exact position in the source.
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
OpenAI-compatible servers go through `OpenAICompatClient`.

**Verification status, honestly:** verified live only with KoboldCpp on a
Samsung S20 Ultra with smol-tools-4b. llama.cpp native, Ollama and cloud
paths are implemented but **not verified live**. Independent tests on
other configurations are exactly what this project needs most.

## Tests

```bash
python tests/test_bocconcini.py      # 31/31
python tests/test_regressioni.py     # 12/12
python tests/test_sintesi_ab.py      # 25/25
python tests/benchmark_tank.py --no-model   # scan only, milliseconds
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
