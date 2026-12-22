# -*- coding: utf-8 -*-
"""python3 live/test_update_live.py"""

import update_live as u

CHANNEL = {"name": "ERT 1", "website": None, "info": "30093", "streams": [
    {"url": "http://dead", "drm": None, "headers": None},
    {"url": "http://drm", "drm": ["org.w3.clearkey", {"a": "b"}], "headers": None},
    {"url": "http://ok", "drm": None, "headers": {"Referer": "r"}},
]}

u.best_first([CHANNEL], probe=lambda url, headers=None: url != "http://dead")
assert [s["url"] for s in CHANNEL["streams"]] == ["http://ok", "http://drm", "http://dead"]
# What add-on 2.0.16 and older read.
assert (CHANNEL["url"], CHANNEL["headers"], CHANNEL["drm"]) == (["http://ok"], {"Referer": "r"}, None)
assert CHANNEL["website"] == "None"

assert [u.is_radio(n, {"ONAR TV"}) for n in ("ERT 90S RADIO", "Klik FM", "ONAR TV", "RADIOFONO", "KISS TV")] == [
    True, True, True, False, False]
assert "KLIK FM" not in u.apply_overrides("#EXTM3U\n#EXTINF:-1,KLIK FM\nhttp://a\n#EXTINF:-1,ERT 1\nhttp://b\n", {})

# An unknown format is skipped for the next source, and fails the run when nothing is left.
answers = {u.API_JSON: '{"updated": "x", "channels": [{"name": "n", "sources": []}]}',
           u.GIST_JSON: '{"updated": "y", "channels": [{"name": "n", "streams": [{"url": "z"}]}]}'}
u.fetch = lambda url: answers[url]
assert u.fetch_channels()["updated"] == "y"
answers[u.GIST_JSON] = "<html>"
try:
    u.fetch_channels()
except SystemExit:
    print("ok")
else:
    raise AssertionError("a broken upstream must fail the run")
