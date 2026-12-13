import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bocconcini
from test_11x_aghi_diagnostico import NEEDLES, build_hard_corpus, build_prompt, make_client
cls = type(make_client(bocconcini))
c = cls(auto_reduce=True, auto_reduce_mode="local", cognitive_limit=2048)
meta = {}
out = c._reduce_messages([{"role":"user","content":build_prompt()+"\n\n"+build_hard_corpus(2040,11.0)}], 2048, None, meta)
red = out[0]["content"] if out else ""
sig = "".join("1" if (n.expected_code in red and n.expected_value in red) else "0" for n in NEEDLES)
print("MIRATO signature(N1..N6)=", sig, "len_red=", len(red))
for n in NEEDLES:
    print(n.needle_id, n.expected_code in red, n.expected_value in red)
