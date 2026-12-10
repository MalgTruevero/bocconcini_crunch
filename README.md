# bocconcini

[![tests](https://github.com/MalgTruevero/bocconcini_crunch/actions/workflows/tests.yml/badge.svg)](https://github.com/MalgTruevero/bocconcini_crunch/actions/workflows/tests.yml)

**Use it for:** documents and prompts on local LLMs with a genuinely
small context - Android/Termux, Raspberry Pi, old laptops, air-gapped machines.

**Zero runtime dependencies.** A Python client for local LLMs whose *usable*
window is smaller than the advertised one. Born on a Samsung S20 Ultra in
Termux, built to never lie about what it did.

## The problem

A local model advertises 8k context but stops understanding around 2k. Long
documents get silently truncated, compressed into summaries that delete the
answer, or split in the middle of a string. You ask for a code buried in a log
and the model invents one - because the pipeline removed it before the model
ever saw it.

bocconcini fixes the pipeline, not the model:

- **Measures the real usable window** instead of trusting the advertised one.
- **Refuses instead of silently degrading** - no quiet loss of the middle.
- **Scans long documents deterministically**, then sends the model only the
  sentences that matter.

Why "bocconcini"? A child, a huge cake, a small mouth: [STORIA.md](STORIA.md).
Italian edition: [README.it.md](README.it.md).

## Matrioska: needles far beyond the window
`ask_stepwise` finds facts in documents far larger than the cognitive window:
Python searches the whole text and keeps every finding; the model sees only
small verbatim windows, one target per fresh context. Nothing is evicted.
- Measured live (smol-tools-4b, Samsung S20 Ultra): real Python tutorial,
  131,313 chars = 10x the 4,096-token context; 6/6 needles, 7 sub-calls,
  largest prompt 676 chars.
- Paraphrase-tolerant search and extraction (no verbatim match required).
- Per-target window cap derived from term frequency: frequent words do not
  explode the call count.

## Adapts to device and model
`matrioska_profile` derives windows, budgets and answer room from measured
`n_ctx`, cognitive window and hardware. No fixed caps tuned on one device:
change device or model and the equations re-derive themselves.

## Verification status

- **Verified live:** KoboldCpp, Samsung S20 Ultra, smol-tools-4b.
- **Implemented but NOT verified live:** llama.cpp native, Ollama, cloud.
- 43 checks: `python tests/test_bocconcini.py` (31/31) and `python tests/test_regressioni.py` (12/12), plus `python tests/test_sintesi_ab.py` (25/25).

## What it does

- Chunks text / Python / JSON, never inside a string or an escape sequence.
- Output budget from the context window, not from generation speed.
- **Lossless spill:** in a loop, oversized content goes to disk and the prompt
  keeps only a one-line index with its address. Nothing is deleted; the model
  reopens a branch by id and gets byte-identical content. `pin: True` keeps a
  message inline at any size.
- **Cognitive window:** `client.calibra()` measures how much the model actually
  understands, not how much the server can hold. Only a passed probe is stored.
- Detects silent prompt truncation, and only near the window: far from it a
  shortfall is our own estimate, not a cut.
- Continues answers cut by the token limit, stitching without duplicates.
- Disk-backed tree: `DocTree`, `naviga`, `albero_codice` (lossless AST partition).
- `trova_fatti`: deterministic scan for codes / IDs / measurements / keys,
  each with its surrounding sentence.

Some public names are Italian (`trova_fatti`, `contesto`, `invia_adattivo`).
They are kept as-is for compatibility.

## Install

Python 3.7+. **No runtime dependencies.** On PyPI.

    pip install bocconcini

## Quickstart — one entry point, one exit point

**Install**

```bash
pip install bocconcini
```

The package is `bocconcini` (the repo is `bocconcini_crunch`). Version 5.0.2
in this repo; PyPI still has 5.0.1 — 5.0.2 is not published yet.

**Entry point — `ask()`**

```python
import bocconcini as b

b.ask("Rispondi con una sola parola: ok")
# -> 'ok'   (str)
```

`ask(prompt, system="", temperature=0.7, **options) -> str` is the only
entry point you need. It creates a default `LlamaCppClient` if you do
not pass one, measures the real context window, refuses instead of
silently truncating, and finishes a cut answer by tail-continuation.

**Exit point — `ChatReply`**

```python
client = b.LlamaCppClient()
reply = client.chat_full("Rispondi con una sola parola: ok")
reply.text     # 'ok'   (str)
reply.tokens   # 2      (int)
reply.meta     # {'cognitive_limit': 2048, 'n_ctx': 4096,
               #  'prompt_tokens': ..., 'prompt_tokens_real': ...}
```

`chat_full(...) -> ChatReply` is the structured exit. `ask()` is
`chat_full()` with `.text` returned.

**CLI — same entry point, from the terminal**

```bash
python3 -m bocconcini "domanda"        # -> ask()
python3 -m bocconcini --check          # vivo / down
python3 -m bocconcini --split file.txt # print chunks, nothing lost
```

**Server**

Default base URL: `http://127.0.0.1:8082` (KoboldCpp / llama.cpp).
Ollama and OpenAI-compatible servers are supported via
`OpenAICompatClient`. Override with `BOCCONCINI_BASE_URL`.

**Contract**

- Python prepares the information, passes it to the model, the model
  decides. No compression, no embedding, nothing is thrown away.
- No fixed output ceiling: the budget for one turn is the free space
  in the window. If `max_tokens` is larger than the free space, the
  reply says so in `meta["max_tokens_crushed"]` instead of cutting silently.
- If a prompt does not fit the cognitive window, the library raises
  `ModelError(kind="cognitive_overflow")` instead of truncating silently.
- If the server is down, it raises `ModelError(kind="connection")`.

**Large documents: use `ask_stepwise`, not `naviga`**

`ask_stepwise` finds one target per fresh context and returns lines in
the format `N1: valore` / `N2: MISSING`. Measured live on a Samsung S20
Ultra (smol-tools-4b, KoboldCpp, cognitive window 2048): 6/6 needles in
a 65,333-character document (~20,417 tokens, 10x the window) in 331.9 s,
`ungrounded=0`, `synth_valid=True`. `naviga()` is exploratory: last live
measure on large documents was 1/6, not retested after the 5.0.2 fixes.



## First result — no model, no server

    from bocconcini import trova_fatti
    doc = "filler " * 4000 + "The unlock code is ALFA-1." + "filler " * 4000
    print(trova_fatti(doc))

Python reads every character and returns the code with its sentence. This is the
mechanism that found 4/4 hidden codes in 52 s where blind compression found 0/4
in 42 min, on a Samsung S20 Ultra with a 4B model.

Reproduce it:

    python tests/benchmark_tank.py --no-model   # scan only, no server, milliseconds
    python tests/benchmark_tank.py              # scan + one model call

Exits 1 if a needle is missed.

## With a local server

Needs a running llama.cpp / KoboldCpp server. **Verified live: KoboldCpp only.**

    import bocconcini as b
    print(b.ask("Answer with one word: ok"))   # default server http://127.0.0.1:8082

Ollama and OpenAI-compatible cloud paths are implemented but **not verified live**.
## Finding facts without blind compression

    from bocconcini import trova_fatti
    facts = trova_fatti(document)      # reads every character, no model call
    context = "\n".join(f["contesto"] for f in facts)

Measured on the reference phone, 4 codes hidden in 32,000 characters:
blind compression 0/4 in 2562 s; trova_fatti 4/4 in 52 s,
~265 prompt tokens instead of ~10923.

`auto_reduce=True` is **lossy**: it can discard the middle of a document.
To find facts, use `trova_fatti` or explicit chunking.

## License

MIT. Keeping the name and the story is a courtesy, not a requirement.

## The name

"BOCCONCINI" reads like mozzarella to an English speaker. It is not: it means
small bites. If you fork and republish, please carry STORIA.md along — a
courtesy, not a licence requirement.
