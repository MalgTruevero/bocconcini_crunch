# bocconcini

Client Python per LLM locali con finestra utile piccola. **Zero dipendenze runtime.**
Nata su Samsung S20 Ultra / Termux, per non mentire su cio' che ha fatto.

## Matrioska: aghi oltre la finestra
`ask_stepwise` trova fatti in documenti molto piu' grandi della finestra
cognitiva: Python cerca su tutto il testo e conserva ogni risultato; il modello
vede solo finestre verbatim piccole, un bersaglio per contesto fresco. Nulla
viene evacuato.
- Misurato dal vivo (smol-tools-4b, Samsung S20 Ultra): tutorial Python reale,
  131.313 caratteri = 10x il contesto da 4.096 token; 6/6 aghi, 7 sotto-chiamate,
  prompt massimo 676 caratteri.
- Ricerca ed estrazione tolleranti alla parafrasi (nessun match letterale richiesto).
- Tetto di finestre per bersaglio derivato dalla frequenza: le parole frequenti
  non fanno esplodere le chiamate.

## Si adatta a dispositivo e modello
`matrioska_profile` ricava finestre, budget e spazio di risposta da `n_ctx`,
finestra cognitiva e hardware misurati. Nessun tetto fisso tarato su un
dispositivo: cambi dispositivo o modello e le equazioni si rideterminano.

## Stato verificato

- Verificato dal vivo: KoboldCpp, Samsung S20 Ultra, smol-tools-4b.
- Implementati ma NON verificati dal vivo: llama.cpp native, Ollama, cloud.
- Test: python tests/test_bocconcini.py (31/31) e python tests/test_regressioni.py (12/12), piu' python tests/test_sintesi_ab.py (25/25): 43 + 25 verifiche.

## Cosa fa

- Chunking di testo / Python / JSON: mai dentro stringhe o escape.
- Budget dal context window, non dalla velocita'.
- Finestra cognitiva: client.calibra() misura quanto il modello capisce davvero.
- Rileva il troncamento silenzioso del prompt solo vicino alla finestra.
- Continuazione delle risposte tagliate, senza duplicati.
- Albero su disco: bocconcini_tree.DocTree, naviga, albero_codice.
- trova_fatti: scansione deterministica di codici/sigle/misure/chiavi.

## Quickstart — un solo ingresso, una sola uscita

**Installazione**

```bash
pip install bocconcini
```

Il pacchetto e' `bocconcini` (il repo e' `bocconcini_crunch`). Versione 5.0.2
in questo repo; su PyPI c'e' ancora la 5.0.1 — la 5.0.2 non e' pubblicata.

**Ingresso unico — `ask()`**

```python
import bocconcini as b

b.ask("Rispondi con una sola parola: ok")
# -> 'ok'   (str)
```

`ask(prompt, system="", temperature=0.7, **options) -> str` e' l'unico
ingresso che serve: crea un `LlamaCppClient` di default se non ne passi
uno, misura la finestra utile reale, rifiuta invece di troncare in silenzio.

**Uscita unica — `ChatReply`**

```python
client = b.LlamaCppClient()
reply = client.chat_full("Rispondi con una sola parola: ok")
reply.text     # 'ok'   (str)
reply.tokens   # 2      (int)
reply.meta     # {'cognitive_limit': 2048, 'n_ctx': 4096, ...}
```

`chat_full(...) -> ChatReply` e' l'uscita strutturata. `ask()` e'
`chat_full()` con `.text` restituito.

**Da terminale (stesso ingresso)**

```bash
python3 -m bocconcini "domanda"        # -> ask()
python3 -m bocconcini --check          # vivo / down
python3 -m bocconcini --split file.txt # stampa i chunk, nulla perso
```

**Server**

Indirizzo di default: `http://127.0.0.1:8082` (KoboldCpp / llama.cpp).
Ollama e server OpenAI-compatibili via `OpenAICompatClient`.
Si cambia con `BOCCONCINI_BASE_URL`.

**Contratto**

- Python prepara le informazioni, le passa al modello, il modello decide.
  Niente compressione, niente embedding, niente buttato via.
- Nessun tetto fisso di output: il budget di un turno e' lo spazio libero
  nella finestra. Se `max_tokens` supera lo spazio libero, la risposta
  lo dice in `meta["max_tokens_crushed"]` invece di tagliare in silenzio.
- Se il prompt non entra nella finestra cognitiva, la libreria solleva
  `ModelError(kind="cognitive_overflow")` invece di troncare.
- Se il server e' spento, solleva `ModelError(kind="connection")`.

**Documenti grandi: usa `ask_stepwise`, non `naviga`**

`ask_stepwise` trova un bersaglio per contesto fresco e restituisce
righe `N1: valore` / `N2: MISSING`. Misurato dal vivo su Samsung S20 Ultra
(smol-tools-4b, KoboldCpp, finestra cognitiva 2048): 6/6 aghi in un
documento di 65.333 caratteri (~20.417 token, 10x la finestra) in 331,9 s,
`ungrounded=0`, `synth_valid=True`. `naviga()` e' esplorativa: ultima
misura live su documenti grandi 1/6, non ritestata dopo i fix 5.0.2.

## Cercare fatti senza compressione cieca

    from bocconcini import trova_fatti
    fatti = trova_fatti(documento)

auto_reduce=True e' LOSSY: puo' buttare il centro di un documento.
Per cercare fatti usa trova_fatti o lo chunking esplicito.

## Licenza

MIT.

## Storia

Il nome nasce da una torta troppo grande per una bocca piccola: [STORIA.md](STORIA.md).
Se modifichi e ripubblichi, per cortesia porta con te quel file.
