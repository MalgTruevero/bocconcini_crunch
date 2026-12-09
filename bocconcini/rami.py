"""Spill senza perdita: il contenuto va su disco, nel prompt resta l'indice.

Nessun messaggio viene cancellato durante il loop. Il modello apre un ramo
per indirizzo e riottiene i byte identici. Zero dipendenze, Python 3.7+.
"""
import hashlib
import json
import os
import re


def _tipo(testo):
    s = testo.lstrip()
    if s[:1] in "{[":
        try:
            json.loads(s)
            return "json"
        except Exception:
            pass
    if re.search(r"^\s*(def |class |@|import |from )", testo, re.M):
        return "codice"
    return "testo"


def _anteprima(testo, max_righe=6):
    t = _tipo(testo)
    if t == "json":
        try:
            o = json.loads(testo)
            if isinstance(o, dict):
                return "chiavi: " + ", ".join(list(o.keys())[:12])
            return "lista di %d elementi" % len(o)
        except Exception:
            pass
    if t == "codice":
        righe = []
        for i, r in enumerate(testo.splitlines(), 1):
            if re.match(r"\s*(def |class |@)", r):
                righe.append("%d:%s" % (i, r.strip()[:60]))
            if len(righe) >= max_righe:
                break
        if righe:
            return " | ".join(righe)
    return re.sub(r"\s+", " ", testo.strip().split(". ")[0])[:100]


class Spill:
    """Contenuto su disco, indice append-only in memoria."""

    def __init__(self, cartella):
        self.cartella = str(cartella)
        os.makedirs(self.cartella, exist_ok=True)
        self._voci = []
        self._id = {}

    def ident(self, contenuto, etichetta="ramo"):
        """Content-addressed id, computed without touching the disk."""
        testo = contenuto if isinstance(contenuto, str) else json.dumps(contenuto, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(testo.encode("utf-8")).hexdigest()[:12]
        nome = re.sub(r"[^A-Za-z0-9_]+", "_", etichetta)[:24]
        return "%s-%s" % (nome, digest)

    def put(self, contenuto, etichetta="ramo", tipo=None):
        if isinstance(contenuto, str):
            testo = contenuto
        else:
            testo = json.dumps(contenuto, ensure_ascii=False, sort_keys=True)
        dati = testo.encode("utf-8")
        ident = self.ident(contenuto, etichetta)
        if ident not in self._id:
            percorso = os.path.join(self.cartella, ident + ".txt")
            with open(percorso, "wb") as f:
                f.write(dati)
            self._id[ident] = percorso
            self._voci.append({"id": ident, "byte": len(dati),
                               "tipo": tipo or _tipo(testo),
                               "anteprima": _anteprima(testo)})
        return ident

    _ID_RE = re.compile(r"^[A-Za-z0-9_]{1,24}-[0-9a-f]{12}$")

    def get(self, ident):
        percorso = self._id.get(ident)
        if percorso is None:
            # Content-addressed id, deterministic path: a branch written
            # by an earlier process is still on disk. Validate the shape
            # first: the id comes from the model, it must not escape here.
            if not self._ID_RE.match(ident or ""):
                raise KeyError(ident)
            percorso = os.path.join(self.cartella, ident + ".txt")
            self._id[ident] = percorso
        with open(percorso, "rb") as f:
            return f.read().decode("utf-8")

    def indice(self):
        return "\n".join("[%s] %s %d byte - %s" % (v["id"], v["tipo"],
                         v["byte"], v["anteprima"]) for v in self._voci)


_STUB_FMT = '[content on disk: id=%s, %d chars. Reply with exactly {"tool": "leggi_ramo(id=%s, offset=0)"} to read it. Preview: %s]'


def spill_messaggi(msgs, store, budget_cognitivo_chars=None, prefisso="tool"):
    """Sostituisce i contenuti oltre soglia con la loro voce d'indice.

    NON cancella messaggi. L'ultimo non si tocca mai: e' la richiesta.
    Un messaggio con ``pin: True`` resta in linea per intero, a qualunque
    dimensione: chi lo marca si prende la responsabilita' del budget.
    """
    # Share of the measured budget per message; 0 means no budget was given
    # Count only messages that can actually be spilled: not system,
    # not the last message if it's a user request, not pinned messages.
    ultimo = len(msgs) - 1
    spostabili = sum(1 for idx, m in enumerate(msgs)
                     if isinstance(m.get("content"), str)
                     and not m.get("pin")
                     and m.get("role") != "system"
                     and not (idx == ultimo and m.get("role") != "tool"))
    soglia_caratteri = (int(budget_cognitivo_chars) // max(1, spostabili)) if budget_cognitivo_chars else 0
    
    out = []
    for i, m in enumerate(msgs):
        c = m.get("content")
        if not isinstance(c, str) or m.get("pin"):
            out.append(m)
            continue
        # Last message is spilled only if it is tool output, never a real user request
        role = m.get("role")
        if role == "system":
            out.append(m)
            continue
        if i == ultimo and role != "tool":
            out.append(m)
            continue
        # Floor derived from the real stub: the branch id is part of it
        etich = "%s%d" % (prefisso, i)
        ident = store.ident(c, etich)
        stub = _STUB_FMT % (ident, len(c), ident, _anteprima(c))
        if len(c) <= max(soglia_caratteri, len(stub)):
            out.append(m)
            continue
        store.put(c, etichetta=etich)
        voce = dict(m)
        voce['content'] = stub
        voce["ramo"] = ident
        out.append(voce)
    return out

def collapse_history(msgs, store, tools_schema, cost):
    """Bifurcate history: integral text + deterministic index on disk, one marker in context.
    
    The model never sees N stubs (each ~48 tokens). It sees one marker that declares the
    history is incomplete, with a branch id for recovery. Cost: constant, not linear in N.
    
    Returns: (new_msgs, integral_branch_id, index_branch_id, collapsed_count) or None if no win.
    """
    # Unknown tool schema: never guess a recovery tool name (leggi_ramo lesson)
    if not tools_schema:
        return None
    # Keep tool results and native tool_calls in place: pairs must stay intact
    candidates = [i for i, m in enumerate(msgs[:-1])
                  if m.get("role") not in ("system", "tool") and not m.get("tool_calls")
                  and not m.get("pin") and not m.get("_stub")]
    if not candidates:
        return None
    # Build integral branch: all candidate contents concatenated
    texts = []
    for i in candidates:
        rid = msgs[i].get("ramo")
        if rid:
            try:
                texts.append(store.get(rid))
            except Exception:
                texts.append(str(msgs[i].get("content") or ""))
        else:
            texts.append(str(msgs[i].get("content") or ""))
    integral = "\n\n".join(texts)
    bid_int = store.ident(integral, "history")
    # Build deterministic index: offset, role, chars, sha per message
    idx_lines, off = [], 0
    for i in candidates:
        m = msgs[i]
        rid = m.get("ramo")
        if rid:
            try:
                c = store.get(rid)
            except Exception:
                c = str(m.get("content") or "")
        else:
            c = str(m.get("content") or "")
        sha = hashlib.sha256(c.encode("utf-8")).hexdigest()[:12]
        idx_lines.append("%s|%d|%d|%s" % (m.get("role", "unknown"), off, len(c), sha))
        off += len(c) + 2  # +2 for the separator
    idx = "\n".join(idx_lines)
    bid_idx = store.ident(idx, "history_index")
    # Only leggi_ramo can read spill branches: if the turn cannot call it, do not collapse
    names = _tool_names(tools_schema)
    if "leggi_ramo" not in names:
        return None
    tool_name = "leggi_ramo"
    marker = ("[history collapsed: %d earlier messages are on disk. "
             "Index in branch %s, full text in branch %s. What you see is NOT the whole history. "
             "If a fact is missing, read the full text with %s(id=%s, offset=0) "
             "or the index with %s(id=%s, offset=0).]") % (
             len(candidates), bid_idx, bid_int, tool_name, bid_int, tool_name, bid_idx)
    # Measure cost before vs after
    before = cost(msgs)
    # Build new history: keep system/pinned/last, replace candidates with one marker
    new_msgs = []
    for i, m in enumerate(msgs):
        if i in candidates:
            if i == candidates[0]:  # only the first gets the marker
                new_msgs.append(dict(m, content=marker, _stub=True, ramo=bid_idx))
        else:
            new_msgs.append(m)
    after = cost(new_msgs)
    if after >= before:
        return None
    # Write both branches to disk
    store.put(integral, etichetta="history")
    store.put(idx, etichetta="history_index")
    # Fonde messaggi consecutivi con lo stesso ruolo per compatibilità template
    new_msgs = _merge_consecutive_same_role(new_msgs)
    
    return new_msgs, bid_int, bid_idx, len(candidates)


def _tool_names(tools_schema):
    """Tool names actually offered this turn (flat or OpenAI-wrapped)."""
    return {(t.get("name") or (t.get("function") or {}).get("name")) for t in (tools_schema or []) if isinstance(t, dict)}


def ensure_store(client):
    """One place that creates the spill store: the existing cache dir, never mkdtemp."""
    if getattr(client, "_store", None) is None:
        cartella = getattr(client, "spill_dir", None) or os.path.expanduser("~/.cache/bocconcini/spill")
        os.makedirs(cartella, exist_ok=True)
        client._store = Spill(cartella)
    return client._store


def archive_message(m, client, label="hist", tools_schema=None):
    """Move one message content to disk; keep a reversible stub."""
    store = ensure_store(client)
    testo = m.get("content") or ""
    rid = store.put(testo, etichetta=label)
    # Order a recovery tool only if this turn can actually call it
    if "leggi_ramo" in _tool_names(tools_schema):
        stub = "[content on disk: id=%s. Reply with exactly {\"tool\": \"leggi_ramo(id=%s, offset=0)\"} to read it]" % (rid, rid)
    else:
        stub = "[content archived on disk: id=%s, %d chars. No recovery tool in this turn; it stays readable from disk.]" % (rid, len(testo))
    return dict(m, content=stub, ramo=rid, _stub=True)

def read_branch_page(store, branch_id, args, cap_chars):
    """Return one integral page of a spilled branch: no summary, no loss."""
    content = store.get(branch_id)
    total = len(content)
    offset = max(0, min(int(args.get("offset") or 0), total))
    want = args.get("limit")
    limit = cap_chars if want is None else min(int(want), cap_chars)
    limit = max(1, limit)
    # Find natural boundary near limit to avoid splitting code/strings
    raw_end = min(offset + limit, total)
    if raw_end < total:
        # The page about to be served IS the search bound: no arbitrary window.
        segment = content[offset:raw_end]
        best = -1
        for marker in ['\n\n', '\n', '. ', ') ', '] ', '" ', "' "]:
            idx = segment.rfind(marker)
            if idx >= 0:
                candidate = offset + idx + len(marker)
                if candidate > best:      # keep the latest natural boundary
                    best = candidate
        # Accept it only if it keeps more page than it drops: two measured
        # lengths compared, not a tuned tolerance.
        if best > offset and (best - offset) > (raw_end - best):
            raw_end = best
    page = content[offset:raw_end]
    end = offset + len(page)  # actual end after natural boundary search
    info = "[page %d-%d of %d chars]" % (offset, end, total)
    if end < total:
        info += " Next: reply with exactly {\"tool\": \"leggi_ramo(id=%s, offset=%d)\"}" % (branch_id, end)
    return {"page": page, "content": page + "\n\n" + info, "next": end if end < total else None, "total": total}


def _fuse_messages(msgs):
    """Fonde una lista di messaggi con lo stesso ruolo in uno solo.
    
    Crea un messaggio strutturato che mostra:
    - I contenuti originali separati
    - I metadati preservati in un blocco esplicito
    """
    role = msgs[0].get("role", "user")
    
    # Raccogli contenuti e metadati
    contents = []
    nodes = []
    facts_list = []
    has_original = False
    
    for i, msg in enumerate(msgs, 1):
        content = msg.get("content", "")
        contents.append(f"[MESSAGGIO {i}]\n{content}")
        
        # Preserva i metadati
        if msg.get("_node"):
            nodes.append(msg["_node"])
        if msg.get("_facts"):
            facts_list.append(msg["_facts"])
        if msg.get("_original_content"):
            has_original = True
    
    # Costruisci il contenuto fuso
    parts = [f"[MESSAGGI FUSI: {len(msgs)}]"]
    parts.extend(contents)
    
    # Aggiungi sezione metadati se presente
    metadata_parts = []
    if nodes:
        metadata_parts.append(f"_node: {', '.join(nodes)}")
    if facts_list:
        metadata_parts.append(f"_facts: {' | '.join(facts_list)}")
    if has_original:
        metadata_parts.append("_original_content: disponibile per recupero")
    
    # Metadata stays in dict fields only: never leak bookkeeping into the prompt.
    
    fused_content = "\n\n".join(parts)
    
    # Crea il messaggio fuso con i metadati aggregati
    fused_msg = {
        "role": role,
        "content": fused_content,
        "_fused": True,
        "_fused_count": len(msgs),
    }

    # Preserve tool linkage fields from the first message
    tcids = [m.get('tool_call_id') for m in msgs if m.get('tool_call_id')]
    names = [m.get('name') for m in msgs if m.get('name')]
    if tcids:
        fused_msg['tool_call_id'] = tcids[0]
        fused_msg['_all_tool_call_ids'] = tcids
    if names:
        fused_msg['name'] = names[0]
        fused_msg['_all_names'] = names
    
    # Aggrega i metadati (il primo vince se conflitti)
    if nodes:
        fused_msg["_node"] = nodes[0]
        if len(nodes) > 1:
            fused_msg["_all_nodes"] = nodes
    if facts_list:
        fused_msg["_facts"] = facts_list[0]
        if len(facts_list) > 1:
            fused_msg["_all_facts"] = facts_list
    
    return fused_msg


def _merge_consecutive_same_role(msgs):
    """Fonde messaggi consecutivi con lo stesso ruolo per compatibilità template.
    
    Quando due messaggi hanno lo stesso ruolo (es. user→user), molti template
    Jinja falliscono. Questa funzione li fonde preservando i metadati e
    informando esplicitamente il modello della loro presenza.
    
    Deterministico: stesso input → stesso output. O(N) con N = numero messaggi.
    """
    if not msgs:
        return msgs
    
    result = []
    buffer = [msgs[0]]
    
    for msg in msgs[1:]:
        # Controlla se il ruolo è lo stesso del precedente
        prev = buffer[-1]
        # Protocol messages must never be fused: one tool message per
        # tool_call_id, and assistant tool_calls must survive intact.
        protected = (msg.get("role") == "tool" or msg.get("tool_calls")
                     or msg.get("tool_call_id") or prev.get("role") == "tool"
                     or prev.get("tool_calls") or prev.get("tool_call_id"))
        if msg.get("role") == prev.get("role") and not protected:
            buffer.append(msg)
        else:
            # Ruolo diverso: svuota il buffer
            if len(buffer) == 1:
                result.append(buffer[0])
            else:
                # Fonde i messaggi nel buffer
                result.append(_fuse_messages(buffer))
            buffer = [msg]
    
    # Svuota il buffer finale
    if len(buffer) == 1:
        result.append(buffer[0])
    elif len(buffer) > 1:
        result.append(_fuse_messages(buffer))
    
    return result

