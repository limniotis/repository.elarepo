import json, os, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urljoin
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import linkcheck_diag as lc
C = json.load(open("live/gr_ch.json", encoding="utf-8"))["channels"]
def run(job):
    n, k, s = job; src = s["url"] + ("|" + urlencode(s["headers"]) if s.get("headers") else ""); o = {"n": n, "k": k}
    a = lc.live_stream(src, 12)
    if not a: o["r"] = "dead"; return o
    o["r"] = "native" if a[1] else "adaptive"; o["changed"] = a[0] != src; o["u"] = a[0][:120]
    if a[1]:
        try:
            u, h = lc.split_headers(a[0]); f = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": lc.DEFAULT_USER_AGENT, **h}), timeout=15); t = f.read(600000).decode("utf-8", "replace")
            seg = [l for l in t.splitlines() if l and l[0] != "#"]; o["media"] = "#EXTINF" in t
            g = urllib.request.urlopen(urllib.request.Request(urljoin(f.geturl(), seg[-1].strip()), headers={"User-Agent": lc.DEFAULT_USER_AGENT, **h}), timeout=15); o["seg"] = len(g.read(2000)) > 1000
        except Exception as e: o["e"] = repr(e)[:80]
    return o
jobs = [(c["name"], k, s) for c in C for k, s in enumerate(c["streams"]) if not s.get("drm") and lc.is_direct_stream(s["url"]) and ".m3u8" in s["url"]]
with ThreadPoolExecutor(24) as p:
    for r in p.map(run, jobs): print("DIAG", json.dumps(r, ensure_ascii=False), flush=True)
