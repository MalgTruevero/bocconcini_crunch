import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bocconcini
from test_11x_aghi_diagnostico import NEEDLES, build_hard_corpus, build_prompt, make_client
cls = type(make_client(bocconcini))
for lim in (512, 1024, 2048):
    c = cls(auto_reduce=True, auto_reduce_mode="local", cognitive_limit=lim)
    out = c._reduce_messages([{"role":"user","content":build_prompt()+"\n\n"+build_hard_corpus(2040,11.0)}], lim, None, {})
    red = out[0]["content"] if out else ""
    sig = "".join("1" if (n.expected_code in red and n.expected_value in red) else "0" for n in NEEDLES)
    print("limit", lim, "signature", sig, "len", len(red))
