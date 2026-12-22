# -*- coding: utf-8 -*-

# IPARHO TV Addon
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSES/GPL-3.0-only for more information.

"""
The link checker behind the "Auto" source choice.

A resolved stream is probed with a one-byte ranged GET before it is handed to Kodi, so a dead
source (a 404 "file was deleted" page, an HTML placeholder served with 200, a host that no
longer answers) is skipped and the next one is tried, instead of Kodi opening a broken link.

Kept free of any Kodi import so it runs, and is tested, under plain Python.
"""

import http.client
import json
import re
import socket
import ssl
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urljoin

# One probe must never stall the sequential check for long: a host the ISP blocks at IP/SNI
# level answers nothing at all, and only the timeout moves the check on to the next source.
PROBE_TIMEOUT = 8

DEFAULT_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/124.0.0.0 Safari/537.36'
)

# Request headers a resolver may append after '|' that the real playback request would carry
# too, so the probe must carry them as well or a token-protected CDN would reject it.
_FORWARDED_HEADERS = ('user-agent', 'referer', 'origin', 'cookie', 'authorization')


def split_headers(stream):
    """'url|User-Agent=x&Referer=y' -> ('url', {'User-Agent': 'x', 'Referer': 'y'})."""

    if not stream or '|' not in stream:
        return stream, {}

    url, _, query = stream.rpartition('|')

    return url, dict(parse_qsl(query))


# A URL whose path is a streaming manifest or a transport stream is played as is by Kodi or
# inputstream.adaptive;
# no ResolveURL resolver turns such a URL into anything else, so offering it to the resolver
# scan on every live channel click only costs time. Media-file suffixes (.mp4 and friends)
# are deliberately NOT here: hoster embed pages carry a file name in their path
# (streamtape-style /e/<id>/<name>.mp4) and those must still be resolved.
DIRECT_STREAM_SUFFIXES = ('.m3u8', '.m3u', '.mpd', '.ism', '.isml', '.ts')
LOCAL_PROXY_PREFIXES = ('http://127.0.0.1:', 'http://localhost:')


def is_direct_stream(stream):
    """
    True for a URL that needs no resolving: a streaming manifest by path suffix, or the
    add-on's own local proxy. Query strings and a '|headers' suffix are ignored for the
    decision. Everything else, page URLs included, returns False so the resolvers get it.
    """

    if not stream:
        return False

    url, _ = split_headers(stream)
    lowered = url.lower()

    if lowered.startswith(LOCAL_PROXY_PREFIXES):
        return True

    if not lowered.startswith(('http://', 'https://')):
        return False

    path = lowered.split('?', 1)[0].split('#', 1)[0]

    return path.endswith(DIRECT_STREAM_SUFFIXES)


# What Kodi's own HLS player passes on; it drops any other request header.
_NATIVE_HEADERS = {'user-agent', 'referer', 'origin', 'cookie'}


def plays_natively(stream):
    """True for a plain HLS stream that Kodi's own player can open without inputstream.adaptive."""

    url, headers = split_headers(stream)

    return url.lower().split('?', 1)[0].endswith('.m3u8') and {key.lower() for key in headers} <= _NATIVE_HEADERS


def drm_from_header(value):
    """
    The DRM header a live channel carries, as (licence_type, licence_key), or None.

    live.py stores json.dumps([licence_type, licence_key]) in the '|' headers; after the
    urlencode/parse_qsl round trip it is that JSON text again. The old player read drm[0]
    and drm[1] straight off the text, which yielded '[' and '"\""'. The licence key goes to
    inputstream.adaptive.license_key, which takes its own 'url|headers|post|response' text,
    so a string is passed through untouched; anything structured is JSON-encoded, as before.
    """

    if value is None:
        return None

    drm = value

    if isinstance(drm, str):
        try:
            drm = json.loads(drm)
        except ValueError:
            return None

    if isinstance(drm, dict):
        # {"type": ..., "key": ...} is the other shape the admin tool could emit.
        drm = [drm.get('type') or drm.get('licence_type'), drm.get('key') or drm.get('licence_key')]

    if not isinstance(drm, (list, tuple)) or len(drm) < 2 or not drm[0]:
        return None

    key = drm[1] if isinstance(drm[1], str) else json.dumps(drm[1])

    return str(drm[0]), key


def _is_html(content_type):

    return (content_type or '').strip().lower().startswith('text/html')


def _probe(url, headers, timeout, context=None, limit=0):
    """Returns (status, content_type, final url, up to limit bytes); raises on connection failure."""

    request = urllib.request.Request(url, headers=headers, method='GET')

    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            body = response.read(limit) if limit else b''
            return response.status, response.headers.get('Content-Type', ''), response.geturl(), body
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get('Content-Type', ''), url, b''


def _ask(url, extra, timeout, limit=0):
    """_probe() with the headers playback would send; None when the host does not answer."""

    headers = {'User-Agent': DEFAULT_USER_AGENT}

    if not limit:
        headers['Range'] = 'bytes=0-0'

    for key, value in extra.items():
        if (key.lower() in _FORWARDED_HEADERS or key.lower().startswith('x-')) and value:
            headers[key] = value

    try:
        try:
            return _probe(url, headers, timeout, limit=limit)
        except urllib.error.URLError as error:
            # Kodi's bundled Python on some devices ships without a usable CA bundle. The probe
            # is a liveness check, not the playback request, so verification failing must not
            # condemn every https source: retry once without it.
            if not isinstance(error.reason, ssl.SSLCertVerificationError):
                raise
            return _probe(url, headers, timeout, ssl._create_unverified_context(), limit)
    except (
        urllib.error.URLError, http.client.HTTPException, socket.timeout, ssl.SSLError, ConnectionError, OSError,
        ValueError
    ):
        return None


# Bits per second. Kodi's own player does not step down when the line cannot keep up.
LIVE_BANDWIDTH = 4000000


def one_quality(playlist):

    """
    The entry of a master playlist to play: the best within LIVE_BANDWIDTH, else the smallest.
    None when it is not a master playlist or its sound comes as a separate track.
    """

    if re.search(r'#EXT-X-MEDIA:[^\n]*TYPE=AUDIO[^\n]*URI=', playlist):
        return None

    entries = re.findall(r'#EXT-X-STREAM-INF:([^\n]*)\n\s*([^#\s][^\n]*)', playlist)
    # An entry without a picture size next to ones that have it is sound only.
    entries = [entry for entry in entries if 'RESOLUTION=' in entry[0]] or entries
    rated = []

    for attributes, url in entries:
        rate = re.search(r'(?:^|,)\s*BANDWIDTH=(\d+)', attributes)
        rated.append((int(rate.group(1)) if rate else 0, url.strip()))

    if not rated:
        return None

    return max([entry for entry in rated if entry[0] <= LIVE_BANDWIDTH] or [min(rated)])[1]


def live_stream(stream, timeout=PROBE_TIMEOUT):

    """
    A live source that answers, as (stream, native), or None when it does not. native: Kodi's
    own player can take it. That one loads a piece of every quality before it starts, so it is
    given a single one here; the playlist read for it doubles as the liveness check.
    """

    if not plays_natively(stream):
        return (stream, False) if is_playable(stream, timeout) else None

    url, extra = split_headers(stream)
    answer = _ask(url, extra, timeout, limit=512 * 1024)

    if not answer or not 200 <= answer[0] < 300:
        return None

    _, content_type, final_url, body = answer
    playlist = body.decode('utf-8', 'replace').replace('\r\n', '\n')

    if '#EXTM3U' not in playlist:
        return None if _is_html(content_type) else (stream, False)

    if '#EXT-X-STREAM-INF' not in playlist:
        return stream, True

    entry = one_quality(playlist)

    if not entry:
        return stream, False

    return urljoin(final_url, entry) + stream[len(url):], True


def is_playable(stream, timeout=PROBE_TIMEOUT):
    """
    True when the stream answers a ranged GET with a non-HTML success (2xx, or 416 for a file
    too small for the range, which still proves it exists). False for a 4xx/5xx, an HTML body,
    a refused connection, a TLS failure or a timeout - all of which mean: skip to the next
    source. Anything that is not an http(s) URL (plugin://, rtmp://, local paths) is handed to
    Kodi unprobed.
    """

    if not stream:
        return False

    url, extra = split_headers(stream)

    if not url.lower().startswith(('http://', 'https://')):
        return True

    answer = _ask(url, extra, timeout)

    if not answer:
        return False

    status, content_type = answer[:2]

    if status == 416:
        return not _is_html(content_type)

    return 200 <= status < 300 and not _is_html(content_type)
