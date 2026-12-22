import json, re, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin
C = json.load(open("live/gr_ch.json", encoding="utf-8"))["channels"]
def get(u, h, n=None, t=15):
    r = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0", **(h or {})}); s = time.time()
    with urllib.request.urlopen(r, timeout=t) as f: b = f.read(n) if n else f.read(); return b, round(time.time() - s, 2), f.geturl()
def probe(job):
    n, k, s = job; o = {"n": n, "k": k, "u": s["url"][:95]}
    try:
        b, o["t"], u = get(s["url"], s.get("headers"), 300000); t = b.decode("utf-8", "replace")
        if "#EXTM3U" not in t: o["e"] = "not hls: " + t[:40].replace("\n", " "); return o
        v = re.findall(r"#EXT-X-STREAM-INF:([^\n]*)\n+([^\n#]+)", t); o["variants"] = [(int((re.search(r"[:,]BANDWIDTH=(\d+)", ":" + a) or [0, 0])[1]) // 1000, (re.search(r"RESOLUTION=\d+x(\d+)", a) or [0, 0])[1]) for a, _ in v]
        o["audio_media"] = len(re.findall(r"#EXT-X-MEDIA:[^\n]*TYPE=AUDIO[^\n]*URI=", t))
        if v:
            i = max(range(len(v)), key=lambda x: o["variants"][x][0]); b, o["t2"], u = get(urljoin(u, v[i][1].strip()), s.get("headers")); t = b.decode("utf-8", "replace")
        o["seg_s"] = re.findall(r"#EXTINF:([\d.]+)", t)[-1:]; segs = [l for l in t.splitlines() if l and l[0] != "#"]; o["nseg"] = len(segs)
        b, o["t3"], _ = get(urljoin(u, segs[-1].strip()), s.get("headers"), None, 25); o["seg_kb"] = len(b) // 1024
    except Exception as e: o["e"] = repr(e)[:90]
    return o
jobs = [(c["name"], k, s) for c in C for k, s in enumerate(c["streams"]) if not s.get("drm") and ".m3u8" in s["url"]]
with ThreadPoolExecutor(24) as p:
    for r in p.map(probe, jobs): print("DIAG", json.dumps(r, ensure_ascii=False), flush=True)
