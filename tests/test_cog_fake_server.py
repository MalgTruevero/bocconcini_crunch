"""Fake OpenAI-compatible server: transport failures vs. cognitive failures
in the cognitive-window ladder. No real model, runs in seconds.

Scenarios:
  1. transport failure mid-ladder (HTTP 500, both tries) -> the best passing
     step is stored but flagged ``degraded: true`` (never a silent bogus limit)
  2. transport failure at the FIRST step -> nothing stored (fail-first kept)
  3. wrong answer mid-ladder -> ladder ends, best pass stored, NOT degraded
  4. probe_all_steps=True -> the ladder keeps climbing past a wrong answer and
     stores the largest passing step
  5. the fit-guard is no longer silent: an oversized target logs and returns None
"""
import io, json, os, pathlib, re, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_tmp_root = tempfile.mkdtemp(prefix="bocconcini_fake_")
# isolate HOME/Cache BEFORE importing the lib: no writes into a real user cache,
# no BOCCONCINI_* env leaking into the scenarios
os.environ["HOME"] = _tmp_root
os.environ["XDG_CACHE_HOME"] = os.path.join(_tmp_root, "cache")
for _k in list(os.environ):
    if _k.startswith("BOCCONCINI_"):
        del os.environ[_k]

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from bocconcini.client import OpenAICompatClient as Client

fails, n_check = [], 0
def check(nome, ok, dettaglio=""):
    global n_check
    n_check += 1
    print(("OK   " if ok else "FAIL ") + nome + ("" if ok else "  <- " + dettaglio))
    if not ok:
        fails.append(nome)

NEEDLE_RE = re.compile(r"codice di verifica e' (\d{4})")

class FakeServer:
    """Always answers the right needle, except where configured to hurt."""
    def __init__(self):
        # Server-side size estimate is len(text)/4, which sits at roughly 0.8x
        # of the probe's own token count for the Italian filler.
        self.wrong_between = None     # (lo, hi): wrong answer when lo <= server size estimate <= hi
        self.http500_above = 10**9    # HTTP 500 when the prompt is bigger than this
        self.http500_first = 0        # 500 on the first N chat requests (any size)
        self.fail_first_try_per_size = False  # 500 on the FIRST request of each new size
        self.body500 = "synthetic server error"
        self.seen_sizes = set()
        self.requests = []
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        import atexit
        atexit.register(httpd.shutdown)
        self.port = httpd.server_address[1]
        self.thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        self.httpd = httpd
        self.thread.start()

    def _handler(self):
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def do_GET(self):
                if self.path.rstrip("/").endswith("/models"):
                    self._send(200, {"data": [{"id": "fake-model"}], "object": "list"})
                else:
                    self._send(404, {"error": "not found"})
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                text = raw.decode("utf-8", "replace")
                if self.path.rstrip("/").endswith("/chat/completions"):
                    m = NEEDLE_RE.search(text)
                    needle = m.group(1) if m else "0000"
                    ptoks = len(text) // 4  # rough; enough for size-based behavior
                    outer.requests.append(ptoks)
                    if len(outer.requests) <= outer.http500_first:
                        self._send(500, {"error": {"message": "synthetic server error"}})
                        return
                    if ptoks > outer.http500_above:
                        self._send(500, {"error": {"message": outer.body500}})
                        return
                    if outer.fail_first_try_per_size and ptoks not in outer.seen_sizes:
                        outer.seen_sizes.add(ptoks)
                        self._send(500, {"error": {"message": outer.body500}})
                        return
                    lo, hi = outer.wrong_between or (0, -1)
                    content = "0000" if lo <= ptoks <= hi else needle
                    self._send(200, {"id": "x", "object": "chat.completion", "model": "fake-model",
                                     "choices": [{"index": 0, "finish_reason": "stop",
                                                  "message": {"role": "assistant", "content": content}}],
                                     "usage": {"prompt_tokens": ptoks, "completion_tokens": 4}})
                else:
                    self._send(404, {"error": "not found"})
        return H

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

def make_client(srv, tmp, probe_all_steps=False):
    c = Client(base_url="http://127.0.0.1:%d/v1" % srv.port, model="fake-model",
               persist_profile=True, probe_all_steps=probe_all_steps)
    c._info = lambda: {"n_ctx": 8192}
    c._hw = lambda: {"prefill_tps": 100000.0, "tps": 100000.0}
    c._cog_path = lambda: pathlib.Path(tmp) / "cognitive_limit.json"
    c._TRANSPORT_BACKOFF_S = 0.0   # tests stay fast; backoff itself is trivial
    return c

import logging
logging.disable(logging.CRITICAL)

CACHE = pathlib.Path(_tmp_root) / "cognitive_limit.json"

def fresh_tmp():
    CACHE.unlink(missing_ok=True)

# -- 1: transport failure mid-ladder -> best pass stored, degraded: true ----
fresh_tmp()
srv = FakeServer()
srv.http500_above = 5600      # ceiling step (server est ~5975) fails; 6144 (est ~4938) passes
c = make_client(srv, CACHE.parent)
limit = c._cognitive_limit(n_ctx=8192)
data = json.loads(CACHE.read_text())
e = list(data["entries"].values())[-1]
check("1 best pass stored despite transport 500", 5800 <= limit <= 6600, "limit=%d" % limit)
check("1 entry flagged degraded", e.get("degraded") is True, json.dumps(e))
srv.stop()

# -- 1b: read side — degraded entry returned, warning logged exactly once ----
logging.disable(logging.NOTSET)
buf1 = io.StringIO()
h1 = logging.StreamHandler(buf1)
logging.getLogger("bocconcini").addHandler(h1)
c_read = make_client(srv, CACHE.parent)
r1 = c_read._cog_stored()
r2 = c_read._cog_stored()
logging.getLogger("bocconcini").removeHandler(h1)
logging.disable(logging.CRITICAL)
log1 = buf1.getvalue()
check("1b degraded value is returned", r1 == limit, "r1=%s limit=%d" % (r1, limit))
check("1b warns exactly once per process",
      log1.count("using a degraded cognitive measurement") == 1, repr(log1))
srv.stop()

# -- 2: transport failure at the first step -> nothing stored ---------------
fresh_tmp()
srv = FakeServer()
srv.http500_first = 999
c = make_client(srv, CACHE.parent)
limit = c._cognitive_limit(n_ctx=8192)
check("2 fail-first stores nothing", limit == 0, "limit=%d" % limit)
check("2 no file written", not CACHE.exists())
srv.stop()

# -- 3: wrong answer mid-ladder (no transport noise) -> best pass, clean ----
fresh_tmp()
srv = FakeServer()
srv.wrong_between = (500, 900)  # passes at 512, hole at 768/1024, passes from 1536
c = make_client(srv, CACHE.parent)
limit = c._cognitive_limit(n_ctx=8192)
data = json.loads(CACHE.read_text())
e = list(data["entries"].values())[-1]
check("3 best pass before wrong answer", 400 <= limit < 700, "limit=%d" % limit)
check("3 not degraded", e.get("degraded") is not True, json.dumps(e))
srv.stop()

# -- 4: probe_all_steps climbs past the hole (same config, own servers) -----
fresh_tmp()
srv = FakeServer()
srv.wrong_between = (500, 2000)  # hole from 768 up to ~2048, passes from ~3072
c = make_client(srv, CACHE.parent)
limit_default = c._cognitive_limit(n_ctx=8192)
srv.stop()

fresh_tmp()
srv = FakeServer()
srv.wrong_between = (500, 2000)
c = make_client(srv, CACHE.parent, probe_all_steps=True)
limit_all = c._cognitive_limit(n_ctx=8192)
data = json.loads(CACHE.read_text())
e = list(data["entries"].values())[-1]
check("4 all-steps finds a higher pass", limit_all > limit_default,
      "all=%d default=%d" % (limit_all, limit_default))
check("4 largest step stored", limit_all >= 1000, "limit=%d" % limit_all)
check("4 not degraded", e.get("degraded") is not True, json.dumps(e))
srv.stop()

# -- 5: oversized target: logged + None, not a silent skip ------------------
logging.disable(logging.NOTSET)
srv = FakeServer()
c = make_client(srv, CACHE.parent)
buf = io.StringIO()
handler = logging.StreamHandler(buf)
logging.getLogger("bocconcini").addHandler(handler)
got = c._cog_probe(100000, 8192)
log_out = buf.getvalue()
logging.getLogger("bocconcini").removeHandler(handler)
logging.disable(logging.CRITICAL)
check("5 oversized target returns None", got is None, repr(got))
check("5 fit-guard logs now", "over the reserved window" in log_out)
srv.stop()

# -- 6: all-steps with plateau-then-fail -> the low pass survives -----------
fresh_tmp()
srv = FakeServer()
srv.wrong_between = (500, 10 ** 9)   # pass at 512, everything above wrong
c = make_client(srv, CACHE.parent, probe_all_steps=True)
limit6 = c._cognitive_limit(n_ctx=8192)
check("6 plateau-then-fail keeps the low pass", 400 <= limit6 < 700, "limit=%d" % limit6)
srv.stop()

# -- 7: transport error on the first try, recovery on the retry -------------
fresh_tmp()
srv = FakeServer()
srv.fail_first_try_per_size = True   # every new prompt size: 500 once, then success
c = make_client(srv, CACHE.parent)
limit7 = c._cognitive_limit(n_ctx=8192)
data = json.loads(CACHE.read_text())
e = list(data["entries"].values())[-1]
check("7 retry recovers, full ladder completes", 5800 <= limit7 <= 7600, "limit=%d" % limit7)
check("7 recovery is not degraded", e.get("degraded") is not True, json.dumps(e))
srv.stop()

# -- 8: HTTP 500 with "context" in the body is STILL transport (regression) --
fresh_tmp()
srv = FakeServer()
srv.http500_above = 5600
srv.body500 = "the context buffer is full: prompt exceeds the model too long window"
c = make_client(srv, CACHE.parent)
limit8 = c._cognitive_limit(n_ctx=8192)
data = json.loads(CACHE.read_text())
e = list(data["entries"].values())[-1]
check("8 5xx+context-body flagged degraded (transport, not cognitive)", e.get("degraded") is True,
      json.dumps(e))
check("8 best pass still stored", 5800 <= limit8 <= 6600, "limit=%d" % limit8)
srv.stop()

print("\n%d verifiche, %d fallite" % (n_check, len(fails)))
if fails:
    print("Da guardare:", ", ".join(fails))
sys.exit(1 if fails else 0)
