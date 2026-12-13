# bocconcini

**Piccoli bocconi per modelli piccoli.**

Una libreria Python senza dipendenze per modelli locali con una finestra di
contesto davvero piccola: Android/Termux, Raspberry Pi, vecchi laptop,
macchine isolate dalla rete.

> Un bambino vuole mangiare una torta enorme. Ha la bocca piccola: la torta
> non ci sta, e se gliela fai mangiare tutta insieme soffoca. La soluzione
> è fargliela mangiare a *bocconcini*. Tutta l'idea è questa.
> ([STORIA.md](STORIA.md) racconta la storia.)

## Il problema, in parole semplici

Un modello locale può dichiarare una finestra di 8k token ma smettere di
capire intorno ai 2k. Quando un documento è troppo lungo, la maggior parte
dei sistemi fa una di queste tre cose, tutte in silenzio:

1. **Tronca** — il centro o la fine spariscono.
2. **Comprime** in un riassunto — e il riassunto cancella proprio il codice
   o il numero che cercavi.
3. **Taglia** in mezzo a una stringa o a una parola.

Poi chiedi un codice sepolto nel documento e il modello se lo inventa —
perché il sistema l'aveva tolto prima che il modello lo vedesse. La colpa
sembra del modello, ma la bugia l'ha detta la pipeline.

bocconcini sistema la pipeline, non il modello:

- Dopo una **calibrazione una tantum sulla tua configurazione**, conosce
  la finestra che il tuo modello capisce davvero (la finestra *cognitiva*)
  e quanto è veloce il tuo dispositivo, e dimensiona ogni boccone di
  conseguenza. È nata su un Samsung S20 Ultra, ma nessun numero di quel
  telefono viene copiato nella tua configurazione: bocconcini è modulare e
  **si autoadatta alla macchina e al modello su cui gira** — se la calibri.
- **Prepara l'informazione senza buttare via niente**: Python legge tutto,
  il modello vede piccoli pezzi testuali, un compito alla volta, e decide.
- Quando una cosa non si può fare onestamente, **rifiuta o lo dichiara**
  nei metadati del risultato. Mai un degrado silenzioso.

Niente compressione. Niente embeddings obbligatori. Niente dipendenze.
Python 3.7 o superiore.

## Per chi è — e per chi non è

**Per te se:** usi un modello piccolo in locale (llama.cpp, KoboldCpp,
Ollama), su hardware modesto, e non puoi permetterti di perdere valori
esatti — codici, ID, misure, righe di log — dentro documenti lunghi.
Oppure vuoi una libreria che puoi leggere tutta, senza installare altro
oltre a Python.

**Non per te se:** ti servono parsing PDF/Office, ricerca semantica su
grandi collezioni con embeddings, o un grande framework per agenti con
tutte le integrazioni. LangChain, LlamaIndex e llmware quelle cose le
fanno meglio. bocconcini fa un lavoro solo: preparare onestamente
l'informazione per un modello locale piccolo.

## Installazione

```bash
pip install bocconcini
```

Tutto qui. Non c'è altro da installare: zero dipendenze runtime.

## Prima prova — senza modello, senza server

Puoi vedere l'idea funzionare prima di avviare qualsiasi modello.
`trova_fatti` legge ogni carattere di un documento e restituisce codici,
ID e misure con la frase intorno. Nessuna chiamata al modello, nessuna
compressione:

```python
from bocconcini import trova_fatti

doc = "riempitivo " * 4000 + "Il codice di sblocco è ALFA-1." + "riempitivo " * 4000
print(trova_fatti(doc))
```

Python legge tutto; niente viene riassunto via. Sul telefono di riferimento
(Samsung S20 Ultra, modello 4B), questo meccanismo ha trovato 4/4 codici
nascosti in 52 secondi, dove la compressione cieca ne ha trovati 0/4 in
42 minuti.

## Passo 0 — Calibra una volta, sulla tua configurazione

**Non saltare questo passo.** bocconcini non indovina quanto grande può
essere il boccone che il tuo modello riesce a masticare. Lo misura, una
volta, sul tuo dispositivo, col tuo modello e le tue impostazioni del
server:

```python
import bocconcini as b

client = b.LlamaCppClient()      # il tuo server locale
print(client.calibra())          # es. 2048 — la finestra che capisce davvero
```

La calibrazione manda al modello sonde con un ago in mezzo, di dimensione
crescente, e registra la dimensione più grande che ha davvero superato,
più sonde di tempo che misurano la velocità reale del tuo dispositivo.
Su un telefono ci vogliono minuti. È il costo che si paga una volta sola.

Dopo, il risultato è **salvato su disco, legato a quel modello e a quella
dimensione di contesto**, e ogni esecuzione successiva lo rilegge:
dimensione dei chunk, budget dei prompt, timeout e finestre di Matrioska
vengono calcolati dalle *tue* misure, così i bocconi sono ottimali per il
*tuo* dispositivo — un Raspberry Pi, un vecchio laptop e un PC da gaming
hanno ognuno i propri numeri. Riesegui `calibra()` solo quando cambi
modello, dimensione del contesto o hardware. Se il tuo limite lo conosci
già, impostalo a mano con `cognitive_limit=` o con la variabile
d'ambiente `BOCCONCINI_COGNITIVE_LIMIT`.

**Se non calibri mai, è un casino** — e la libreria non lo nasconde: senza
misura può solo fidarsi della finestra nominale, così i prompt possono
essere molto più grandi di quanto il modello capisce. Il server li
accetta, nessun errore viene sollevato, e le risposte diventano
silenziosamente sbagliate. La calibrazione non parte mai da sola, perché
costa minuti: la esegui una volta, apposta, e da lì bocconcini si adatta
alla tua configurazione.

## Parlare col modello — una porta d'ingresso, una d'uscita

bocconcini ha **un solo punto di entrata** e **un solo punto di uscita**.
Impara questi due e conosci la libreria.

### Entrata: `ask()`

```python
import bocconcini as b

print(b.ask("Rispondi con una sola parola: ok"))
# -> 'ok'
```

`ask()` si collega al tuo server locale (predefinito
`http://127.0.0.1:8082`, KoboldCpp / llama.cpp), lavora dentro la finestra
calibrata del Passo 0, rifiuta invece di troncare in silenzio, e completa
una risposta tagliata dal limite di token. Restituisce una semplice
stringa.

Dal terminale, la stessa porta:

```bash
python3 -m bocconcini "la tua domanda"   # ask()
python3 -m bocconcini --check            # il server è vivo?
python3 -m bocconcini --split file.txt   # stampa i chunk, niente si perde
```

### Uscita: `ChatReply`

Quando vuoi sapere *cosa è successo davvero* — quanto era grande la
finestra misurata, quanti token sono stati mandati, se qualcosa è stato
tagliato — usa l'uscita strutturata:

```python
import bocconcini as b

client = b.LlamaCppClient()
reply = client.chat_full("Rispondi con una sola parola: ok")

print(reply.text)    # 'ok'          la risposta
print(reply.tokens)  # 2             token generati
print(reply.meta)    # {'cognitive_limit': 2048, 'n_ctx': 4096, ...}
```

`ask()` è semplicemente `chat_full()` con `.text` restituito. Il dizionario
`meta` è il rapporto di onestà: finestra cognitiva misurata, token reali
del prompt, e segnali espliciti come `meta["max_tokens_crushed"]` (hai
chiesto più output di quanto la finestra consente) o `meta["truncated"]`.
Niente è nascosto.

## Documenti grandi: Matrioska (`ask_stepwise`)

È il cuore della libreria. Un documento può essere dieci volte più grande
della finestra che il modello capisce. Invece di comprimerlo, Matrioska
funziona come le bambole da cui prende il nome:

1. Python cerca in **tutto** il documento ogni cosa che vuoi trovare.
2. Il modello vede solo **piccole finestre testuali** intorno ai candidati,
   **un obiettivo alla volta**, ognuno in un contesto fresco: non deve mai
   ricordare cosa ha già fatto.
3. I risultati si accumulano **fuori** dal modello, in Python, così niente
   viene mai buttato via.

```python
import bocconcini as b

client = b.LlamaCppClient()
result = b.ask_stepwise(
    client,
    documento=testo_lungo,               # molto oltre la finestra
    question="Riporta codice e valore esatti per ciascun caso.",
    targets=[
        ("limite richieste", "limite richieste per clienti enterprise: codice e valore"),
        ("timeout rollback", "timeout rollback su shard replicati: codice e valore"),
    ],
)
print(result["text"])   # una riga per obiettivo: N1: ... / N2: MISSING
print(result["meta"])   # found_count, ungrounded_count, sub_calls
```

Misurato dal vivo su Samsung S20 Ultra (smol-tools-4b via KoboldCpp,
finestra cognitiva 2048): 6/6 aghi in un documento di 65.333 caratteri
(circa 20.417 token, 10 volte la finestra), 7 sub-chiamate, prompt più
grande 676 caratteri, niente inventato (`ungrounded=0`).

Per i documenti grandi usa `ask_stepwise`. La vecchia navigazione ad
albero `naviga()` è esplorativa: la sua ultima misura dal vivo su documenti
grandi è stata 1/6. Resta per gli esperimenti, non è raccomandata.

## Gli altri pezzi, in breve

- **Taglio che rispetta la struttura** — `split_text` / `iter_chunks`
  tagliano testo, Python e JSON senza mai spezzare dentro una stringa o un
  escape. Ogni chunk porta la sua posizione esatta nella sorgente.
- **Profilo di calibrazione** — solo una sonda superata viene salvata,
  senza scadenza: è una proprietà del tuo modello e della tua
  configurazione, non del momento. I budget derivano da quelle misure,
  senza tetti fissi tarati su un solo dispositivo.
- **Spill senza perdita** — in un ciclo di conversazione, il contenuto
  troppo grande va su disco e nel prompt resta un indice di una riga con
  l'indirizzo. Il modello riapre un ramo per id e ritrova il contenuto
  identico byte per byte. `pin: True` tiene un messaggio inline a
  qualsiasi dimensione.
- **Albero del documento** — `DocTree`, `albero_codice` (partizione AST
  senza perdita del codice Python), `prepara_albero_ricco`.
- **Errori onesti** — se un prompt non entra nella finestra cognitiva,
  ricevi `ModelError(kind="cognitive_overflow")`, non un taglio silenzioso.
  Se il server è giù, `ModelError(kind="connection")`.

Alcuni nomi pubblici sono in italiano (`trova_fatti`, `contesto`,
`invia_adattivo`). Restano così: sono il luogo da cui la libreria viene.

## Server

Indirizzo predefinito: `http://127.0.0.1:8082` (KoboldCpp / llama.cpp).
Si cambia con la variabile d'ambiente `BOCCONCINI_BASE_URL`. Ollama e i
server compatibili OpenAI passano da `OpenAICompatClient`.

**Stato di verifica, onestamente:** verificato dal vivo solo con KoboldCpp
su Samsung S20 Ultra con smol-tools-4b. llama.cpp nativo, Ollama e cloud
sono implementati ma **non verificati dal vivo**. Prove indipendenti su
altre configurazioni sono esattamente ciò che serve di più a questo
progetto.

## Test

```bash
python tests/test_bocconcini.py      # 31/31
python tests/test_regressioni.py     # 12/12
python tests/test_sintesi_ab.py      # 25/25
python tests/benchmark_tank.py --no-model   # solo scansione, millisecondi
```

## Licenza e nome

MIT. Usala, copiala, costruiscici sopra.

*Bocconcini* vuol dire piccoli bocconi, non mozzarella. Mantenere nome e
storia ([STORIA.md](STORIA.md)) quando fai un fork e ripubblichi è una
cortesia, non un obbligo di licenza.

Il pacchetto su PyPI è `bocconcini`; il repository è `bocconcini_crunch`.
Edizione inglese: [README.md](README.md).
