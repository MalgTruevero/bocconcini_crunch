import sys, pathlib, re, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bocconcini as t

n = fail = 0
def ok(name, cond):
    global n, fail
    n += 1
    print("OK  " if cond else "FAIL", name)
    if not cond:
        fail += 1

CONT = re.compile(r"^cont_L(\d+)_(\d{3})_(\d{4})-(\d{4})$")
LEAF = re.compile(r"^leaf_(\d{4})$")
CHARS = re.compile(r"\(chars (\d+)-(\d+)\)$")

def span(nid):
    m = LEAF.match(nid)
    if m:
        i = int(m.group(1))
        return i, i
    m = CONT.match(nid)
    return (int(m.group(3)), int(m.group(4))) if m else (None, None)

def level(nid):
    if LEAF.match(nid):
        return 0
    m = CONT.match(nid)
    return int(m.group(1)) if m else None

doc = ("Il modulo di telemetria registra la temperatura del nucleo ogni secondo. "
       "La soglia di allarme e' 75 gradi. ") * 120

def build(td, session):
    tr, sess = t.prepare_matrioska_tree(doc, session, tree=t.DocTree(pathlib.Path(td)),
                                      max_children=2, leaf_max_chars=400, leaf_max_tokens=120)
    return tr, sess, tr.keys(sess)

with tempfile.TemporaryDirectory() as td:
    tr, sess, keys = build(td, "deep")
    leaves = [k for k in keys if LEAF.match(k)]
    conts = [k for k in keys if k not in leaves]
    ok("albero profondo: >=9 foglie", len(leaves) >= 9)
    ok("albero profondo: >=3 livelli di contenitori", max(level(k) for k in conts) >= 3)
    ok("id contenitori: tutti nel formato cont_L<liv>_<gruppo>_<lo>-<hi>",
       all(CONT.match(k) for k in conts))
    ok("id univoci", len(keys) == len(set(keys)))

    lvl_ok = rng_ok = contig_ok = chars_ok = lab_ok = tok_ok = True
    for k, node in keys.items():
        kids = node.get("children") or []
        if not kids:
            continue
        m = CONT.match(k)
        if not m:
            lvl_ok = False
            continue
        L, g, lo, hi = (int(x) for x in m.groups())
        kl = [level(c["id"]) for c in kids]
        if len(set(kl)) != 1 or L != kl[0] + 1:
            lvl_ok = False
        spans = [span(c["id"]) for c in kids]
        if lo != spans[0][0] or hi != spans[-1][1]:
            rng_ok = False
        if any(a[1] + 1 != b[0] for a, b in zip(spans, spans[1:])):
            contig_ok = False
        cc = [CHARS.search(c.get("label") or "") for c in kids]
        pc = CHARS.search(node.get("label") or "")
        if not pc or not all(cc):
            chars_ok = False
        else:
            if int(pc.group(1)) != int(cc[0].group(1)) or int(pc.group(2)) != int(cc[-1].group(2)):
                chars_ok = False
        want = "Container level %d, group %d: leaves %d-%d" % (L, g, lo, hi)
        if not (node.get("label") or "").startswith(want):
            lab_ok = False
        if int(node.get("tokens") or 0) != sum(int(c.get("tokens") or 0) for c in kids):
            tok_ok = False
    ok("livello: L = livello figli + 1, figli uniformi", lvl_ok)
    ok("range foglie: id copre primo..ultimo figlio", rng_ok)
    ok("range foglie: figli contigui e non sovrapposti", contig_ok)
    ok("range chars: label genitore = unione figli", chars_ok)
    ok("label: livello/gruppo/foglie coerenti con id", lab_ok)
    ok("tokens: contenitore = somma figli", tok_ok)

    roots = tr.index(sess)["nodes"]
    ok("radici: tutte allo stesso livello massimo",
       len({level(r["id"]) for r in roots}) == 1)
    v = tr.vista(sess)
    ok("vista: mostra gli id radice", all(r["id"] in v["text"] for r in roots[:v["shown"]]))
    rid = roots[0]["id"]
    v2 = tr.vista(sess, node_id=rid)
    ok("vista: livello figlio navigabile con il nuovo id",
       all(c["id"] in v2["text"] for c in (roots[0].get("children") or [])[:v2["shown"]]))
    ok("foglie: testo integro sul disco",
       all(tr.load(sess, k) and tr.load(sess, k) in doc for k in leaves))

with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
    _, _, k1 = build(td1, "a")
    _, _, k2 = build(td2, "b")
    same_ids = set(k1) == set(k2)
    same_struct = same_ids and all(
        [c["id"] for c in (k1[x].get("children") or [])] ==
        [c["id"] for c in (k2[x].get("children") or [])] for x in k1)
    ok("determinismo: stessi id su due build", same_ids)
    ok("determinismo: stessa struttura padre->figli", same_struct)

with tempfile.TemporaryDirectory() as td:
    tr, sess = t.prepare_matrioska_tree("Testo breve. " * 20, "shallow",
                                      tree=t.DocTree(pathlib.Path(td)), max_children=8)
    keys = tr.keys(sess)
    ok("regressione: documento corto resta piatto (sole foglie)",
       all(LEAF.match(k) for k in keys))

print("\n%d verifiche, %d fallite" % (n, fail))
sys.exit(1 if fail else 0)
