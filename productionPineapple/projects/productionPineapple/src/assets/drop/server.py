#!/usr/bin/env python3
"""
productionPineapple drop server (okamotodesigns)

A local-only, PirateBox-style file drop for the WiFi Pineapple Mark VII.
Stdlib only (python3-light on OpenWrt 21.02). Runs under procd via
/etc/init.d/productionpineapple.

Listeners
  drop   10.66.0.1:8080    (tcp/80 on br-waihona is DNAT'd here)
  admin  172.16.42.1:8088  (management LAN, token required)
  dns    10.66.0.1:5353    (udp/53 on br-waihona is DNAT'd here)

No request logging, by design.
"""

import hashlib
import json
import mimetypes
import os
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import wipe   # sibling module: panic wipe + shred

HERE = os.path.dirname(os.path.abspath(__file__))
WWW = os.path.join(HERE, 'www')
DOCS = os.path.join(HERE, 'docs')                 # README + TROUBLESHOOTING, shipped with the module
DOCS_SHELF = 'productionPineapple docs'           # how they appear on the library shelf
FW = os.path.join(HERE, 'fw.sh')
MODDIR = '/root/.productionPineapple'
CONFIG = os.path.join(MODDIR, 'config.json')
STATUS = '/tmp/productionPineapple.status.json'
INTERNAL_ROOT = os.path.join(MODDIR, 'drop')

DROP_IP = '10.66.0.1'
DROP_PORT = 8080
ADMIN_IP = '172.16.42.1'
ADMIN_PORT = 8088
DNS_PORT = 5353
DROP_HOSTS = ('drop.lan', 'productionpineapple.lan', DROP_IP, f'{DROP_IP}:{DROP_PORT}')
# OS connectivity-check names get a public-looking address (TEST-NET-1, never a
# real host): newer Android skips its HTTP probe when the probe name resolves to
# a private IP, so no captive pop-up. fw.sh DNATs every port-80 request to the
# drop whatever the destination, so the probe still lands here and gets the 302.
PROBE_IP = '192.0.2.1'
PROBE_NAMES = frozenset((
    'connectivitycheck.gstatic.com', 'connectivitycheck.android.com',
    'clients1.google.com', 'clients3.google.com', 'www.google.com',
    'play.googleapis.com', 'www.gstatic.com',
    'captive.apple.com', 'www.apple.com', 'www.appleiphonecell.com',
    'www.msftconnecttest.com', 'www.msftncsi.com', 'detectportal.firefox.com',
    'nmcheck.gnome.org', 'connectivity-check.ubuntu.com',
))
WIFI_IF = 'waihona0'

OVERLAY_RESERVE = 400 * 1024 * 1024   # never let the drop eat the last 400 MB of the eMMC
USB_RESERVE = 64 * 1024 * 1024
CHUNK = 64 * 1024
EXPIRY = {'never': 0, '1h': 3600, '1d': 86400, '1w': 604800}
SHOUT_MAX = 300
BOARD_MAX = 200
BOARD_IMG_MAX = 10 * 1024 * 1024
SAFE_INLINE = re.compile(r'^(image/(png|jpeg|gif|webp)|audio/.*|video/.*|text/plain|application/pdf)$')

DEFAULTS = {
    'title': 'productionPineapple',
    'mode': 'private',              # private | public
    'ssid': 'productionPineapple',
    'passphrase': '',
    'internal_cap_mb': 1024,
    'max_file_mb': 4096,
    'blocked_ext': '',               # comma separated, e.g. "exe,apk"
    'default_expiry': 'never',
    'uploads': True,
    'shoutbox': True,
    'board': True,
    'autostart': False,
    'shred': False,
    'admin_token': '',
    'drop_admin': True,              # password admin tab on the drop page
    'drop_admin_public': False,      # ...also in Public mode (session cookie is sniffable there)
    'lockout_clip': '',              # library path of the wrong-password video; blank = built-in gag
    'welcome': '',                   # pinned board post; blank = the built-in welcome
    'admin_salt': '',                # set by module.py from the panel's password field
    'admin_key': '',                 # sha256(salt + password); the password itself is never stored
}

lock = threading.RLock()


# ---------------------------------------------------------------- config

def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    if not cfg.get('admin_token'):
        cfg['admin_token'] = secrets.token_urlsafe(24)
        save_json(CONFIG, cfg)
    return cfg


def save_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f)
    os.chmod(tmp, 0o600)          # config holds the passphrase and admin key
    os.replace(tmp, path)


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


CFG = {}


# ---------------------------------------------------------------- storage

def is_usb_mnt(mnt):
    """Hak5's Mark VII hotplug mounts sticks at /usb; stock OpenWrt block-mount uses /mnt/*."""
    return mnt == '/usb' or mnt.startswith('/mnt/')


def usb_mount():
    """First writable USB mount: a /dev/sd* device on /usb (Hak5 hotplug) or /mnt/*."""
    try:
        with open('/proc/mounts') as f:
            for line in f:
                dev, mnt = line.split()[:2]
                if dev.startswith('/dev/sd') and is_usb_mnt(mnt) and os.access(mnt, os.W_OK):
                    return mnt
    except OSError:
        pass
    return None


def roots():
    """All storage roots that currently exist. Active (upload) root first."""
    out = []
    usb = usb_mount()
    if usb:
        out.append(('usb', os.path.join(usb, 'productionPineapple')))
    out.append(('internal', INTERNAL_ROOT))
    for _, r in out:
        os.makedirs(os.path.join(r, 'items'), exist_ok=True)
        os.makedirs(os.path.join(r, 'library'), exist_ok=True)
    return out


def dir_size(path):
    total = 0
    for dp, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dp, name)).st_size
            except OSError:
                pass
    return total


PENDING = {'bytes': 0}    # uploads in flight, counted against the cap so parallel uploads can't overshoot it
_cache = {}


def cached(key, ttl, fn):
    """Every client polls /api/info every 5 s; don't walk the disk or fork iw for each one."""
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


def capacity():
    """(kind, root, used_bytes, cap_bytes) for the active root."""
    kind, root = roots()[0]
    used = dir_size(root) + PENDING['bytes']
    st = os.statvfs(root)
    free = st.f_bavail * st.f_frsize
    if kind == 'usb':
        cap = used + max(0, free - USB_RESERVE)
    else:
        cap = min(int(CFG['internal_cap_mb']) * 1024 * 1024, used + max(0, free - OVERLAY_RESERVE))
    return kind, root, used, cap


def item_paths(root, item_id):
    base = os.path.join(root, 'items', item_id)
    return base + '.json', base + '.bin'


def all_items():
    items = []
    for kind, root in roots():
        d = os.path.join(root, 'items')
        for name in os.listdir(d):
            if name.endswith('.json'):
                meta = read_json(os.path.join(d, name), None)
                if meta:
                    meta['_root'] = root
                    meta['_store'] = kind
                    items.append(meta)
    return items


def find_item(item_id):
    if not re.fullmatch(r'[0-9a-f]{16}', item_id or ''):
        return None
    for _, root in roots():
        mp, bp = item_paths(root, item_id)
        if os.path.exists(mp) and os.path.exists(bp):
            meta = read_json(mp, None)
            if meta:
                meta['_root'] = root
                return meta
    return None


def delete_item(meta):
    mp, bp = item_paths(meta['_root'], meta['id'])
    for p in (bp, mp):
        try:
            os.unlink(p)
        except OSError:
            pass


def public_view(meta):
    return {k: meta.get(k) for k in ('id', 'name', 'size', 'mime', 'created', 'expires', 'burn', 'downloads')} | {'store': meta.get('_store')}


def pin_hash(salt, pin):
    return hashlib.sha256((salt + pin).encode()).hexdigest()


def library_root_for(path_rel):
    """Resolve a library-relative path to a real file inside some root's library dir."""
    path_rel = (path_rel or '').strip('/')
    for _, root in roots():
        lib = os.path.realpath(os.path.join(root, 'library'))
        target = os.path.realpath(os.path.join(lib, path_rel))
        if target != lib and not target.startswith(lib + os.sep):
            continue
        if os.path.exists(target):
            return lib, target
    return None, None


def docs_visible(admin):
    """Built-in docs: always for the admin, for drop clients only in private mode
    (they describe the admin port, firewall layout and button behaviour)."""
    return admin or CFG.get('mode') == 'private'


def docs_file(rel):
    """Resolve 'productionPineapple docs/<name>' to a shipped doc, or None."""
    prefix = DOCS_SHELF + '/'
    if not rel.startswith(prefix):
        return None
    name = rel[len(prefix):]
    if '/' in name or not os.path.isdir(DOCS):
        return None
    path = os.path.join(DOCS, name)
    return path if name in os.listdir(DOCS) and os.path.isfile(path) else None


def library_listing(admin=False):
    out, seen = [], set()
    if docs_visible(admin) and os.path.isdir(DOCS):
        for name in sorted(os.listdir(DOCS)):
            full = os.path.join(DOCS, name)
            if os.path.isfile(full):
                out.append({'path': f'{DOCS_SHELF}/{name}', 'size': os.path.getsize(full),
                            'store': 'builtin', 'mime': 'text/plain'})
    for kind, root in roots():
        lib = os.path.join(root, 'library')
        for dp, dirs, files in os.walk(lib):
            dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
            for name in sorted(files):
                if name.startswith('.'):
                    continue
                full = os.path.join(dp, name)
                rel = os.path.relpath(full, lib).replace(os.sep, '/')
                if rel in seen:
                    continue
                seen.add(rel)
                try:
                    size = os.path.getsize(full)
                except OSError:
                    continue
                out.append({'path': rel, 'size': size, 'store': kind,
                            'mime': mimetypes.guess_type(name)[0] or 'application/octet-stream'})
    return out


# ---------------------------------------------------------------- board / shoutbox

SHOUT = os.path.join(MODDIR, 'shout.json')
BOARD = os.path.join(MODDIR, 'board.json')


WELCOME = """Welcome to {title}!

This is a local-only file drop. Nothing here touches the internet, and nothing leaves this network.

Drop: share files with everyone here. Set them to expire, delete after one download, or hide them behind a 6-digit code.
Pick up: got a code? Enter it there to collect your file.
Library: the read-only shelf. Tap Play to stream audio and video right in the browser.
Board: start a thread or reply. Images welcome.
Shout: quick chat with everyone on the network.
Share: QR codes to get the next person on.

Files you upload can be deleted from the same phone. Be cool, and keep it legal."""


def welcome_post():
    text = (CFG.get('welcome') or '').strip() or WELCOME.format(title=CFG.get('title') or 'the drop')
    return {'id': 'welcome', 't': 0, 'name': CFG.get('title') or 'productionPineapple', 'subject': 'Read me first',
            'text': text, 'image': '', 'replies': [], 'pinned': True}


def owner_hash(key):
    return hashlib.sha256(('owner:' + key).encode()).hexdigest()


def clean_text(s, limit):
    s = (s or '').replace('\r', '')
    s = ''.join(ch for ch in s if ch == '\n' or ch >= ' ')
    return s.strip()[:limit]


# ---------------------------------------------------------------- rate limiting

_hits = {}

SESSIONS = {}            # drop-side admin sessions: token -> expiry (memory only; a restart logs everyone out)
NONCES = {}              # login challenges: nonce -> expiry, single use
SESSION_TTL = 12 * 3600


def drop_admin_allowed():
    """Password admin on the drop network: needs a password set, the feature on,
    and Private mode unless explicitly allowed in Public mode."""
    return (bool(CFG.get('drop_admin')) and bool(CFG.get('admin_key'))
            and (CFG.get('mode') == 'private' or bool(CFG.get('drop_admin_public'))))


def allow(ip, bucket, per_window, window):
    now = time.time()
    with lock:
        key = (ip, bucket)
        hits = [t for t in _hits.get(key, []) if now - t < window]
        ok = len(hits) < per_window
        if ok:
            hits.append(now)
        _hits[key] = hits
        return ok


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = 'productionPineapple'
    sys_version = ''
    protocol_version = 'HTTP/1.1'
    is_admin_listener = False
    timeout = 120                   # idle sockets get dropped (slow-connection DoS on a 247 MB box)

    def log_message(self, *args):   # no logs, by design
        pass

    # ---- helpers

    @property
    def ip(self):
        return self.client_address[0]

    def session_valid(self):
        m = re.search(r'pp_session=([A-Za-z0-9_\-]+)', self.headers.get('Cookie', ''))
        if not m:
            return False
        with lock:
            exp = SESSIONS.get(m.group(1), 0)
        return exp > time.time()

    def is_admin(self):
        if not self.is_admin_listener:
            # drop network: password login (challenge-response), when allowed
            return drop_admin_allowed() and self.session_valid()
        token = CFG.get('admin_token', '')
        if not token:
            return False
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if secrets.compare_digest(qs.get('token', [''])[0], token):
            return True
        cookie = self.headers.get('Cookie', '')
        m = re.search(r'pp_admin=([A-Za-z0-9_\-]+)', cookie)
        return bool(m) and secrets.compare_digest(m.group(1), token)

    def send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if code >= 400:
            # the request body may be unread; don't let it be parsed as the next request
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def err(self, msg, code=400):
        self.send_json({'error': msg}, code)

    def roll(self, msg, code):
        """Wrong admin password: the page rickrolls the guesser.
        Plays the panel's lockout clip from the library if set, else the built-in gag."""
        clip = (CFG.get('lockout_clip') or '').strip('/')
        _, target = library_root_for(clip) if clip else (None, None)
        url = '/l/' + urllib.parse.quote(clip) + '?inline=1' if target and os.path.isfile(target) else ''
        self.send_json({'error': msg, 'roll': True, 'clip': url, 'locked': code == 429}, code)

    def read_body(self, limit=64 * 1024):
        n = int(self.headers.get('Content-Length') or 0)
        if n < 0 or n > limit:          # read(-1) would block until the client hangs up
            raise ValueError('bad length')
        return self.rfile.read(n) if n else b''

    def json_body(self):
        try:
            body = json.loads(self.read_body() or b'{}')
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def send_static(self, rel):
        path = os.path.realpath(os.path.join(WWW, rel))
        if not path.startswith(os.path.realpath(WWW) + os.sep) or not os.path.isfile(path):
            return self.err('not found', 404)
        with open(path, 'rb') as f:
            body = f.read()
        self.send_response(200)
        self.send_header('Content-Type', mimetypes.guess_type(path)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; media-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, name, mime, inline, allow_range=True):
        size = os.path.getsize(path)
        start, end = 0, size - 1
        rng = self.headers.get('Range') if allow_range else None
        m = re.match(r'bytes=(\d*)-(\d*)$', rng or '')
        partial = bool(m) and size > 0
        if partial:
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return False
        safe_inline = inline and bool(SAFE_INLINE.match(mime))
        quoted = urllib.parse.quote(name)
        ascii_name = re.sub(r'[^A-Za-z0-9._ -]', '_', name) or 'file'
        self.send_response(206 if partial else 200)
        ctype = mime if safe_inline else 'application/octet-stream'
        if ctype == 'text/plain':
            ctype += '; charset=utf-8'
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Content-Disposition',
                         f'{"inline" if safe_inline else "attachment"}; filename="{ascii_name}"; filename*=UTF-8\'\'{quoted}')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', 'sandbox; default-src none; img-src data:; media-src *')
        if allow_range:
            self.send_header('Accept-Ranges', 'bytes')
        if partial:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if self.command == 'HEAD':
            return False
        sent = 0
        with open(path, 'rb') as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(CHUNK, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)
                sent += len(chunk)
        return (not partial) and sent == size

    # ---- captive portal

    def captive_redirect(self):
        # Both modes: any foreign Host gets bounced to the drop, so phones pop the
        # page up the moment they join.
        if self.is_admin_listener:
            return False
        host = (self.headers.get('Host') or '').lower()
        if host in DROP_HOSTS:
            return False
        self.send_response(302)
        self.send_header('Location', 'http://drop.lan/')
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        return True

    # ---- routing

    def do_GET(self):
        try:
            self.route('GET')
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        try:
            self.route('POST')
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_PUT(self):
        try:
            self.route('PUT')
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_DELETE(self):
        try:
            self.route('DELETE')
        except (BrokenPipeError, ConnectionResetError):
            pass

    def route(self, method):
        if self.captive_redirect():
            return
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        qs = urllib.parse.parse_qs(url.query)
        admin = self.is_admin()

        if self.is_admin_listener and not admin:
            return self.err('admin token required', 403)

        if method == 'GET':
            if path in ('/', '/index.html'):
                return self.index(admin, qs)
            if path in ('/app.js', '/style.css', '/sha256.js', '/vendor/qrcode.js'):
                return self.send_static(path.lstrip('/'))
            if path == '/api/info':
                return self.api_info(admin)
            if path == '/api/files':
                return self.send_json([public_view(m) for m in all_items()
                                       if m.get('kind') == 'file' and not m.get('pin') and not m.get('attached')])
            if path == '/api/library':
                return self.send_json(library_listing(admin))
            if path.startswith('/f/'):
                return self.get_item(path[3:].split('/')[0], 'inline' in qs)
            if path.startswith('/l/'):
                return self.get_library(urllib.parse.unquote(path[3:]), 'inline' in qs, admin)
            if path.startswith('/p/'):
                return self.pickup(path[3:].split('/')[0])
            if path == '/api/shout' and CFG.get('shoutbox'):
                return self.send_json(read_json(SHOUT, []))
            if path == '/api/board' and CFG.get('board'):
                return self.send_json([welcome_post()] + read_json(BOARD, []))
            if path == '/api/share':
                # Share tab, for everyone on the drop: they're already on the network
                return self.send_json({'ssid': CFG['ssid'], 'mode': CFG['mode'],
                                       'passphrase': CFG['passphrase'] if CFG['mode'] == 'private' else '',
                                       'url': 'http://drop.lan/'})
            if path == '/api/admin/challenge':
                return self.login_challenge()
            return self.err('not found', 404)

        if method == 'PUT':
            if path == '/api/upload':
                return self.upload(qs, admin)
            if path == '/api/library' and admin:
                return self.library_upload(qs)
            return self.err('not found', 404)

        if method == 'POST':
            if path == '/api/shout' and CFG.get('shoutbox'):
                return self.post_shout()
            if path == '/api/board' and CFG.get('board'):
                return self.post_board()
            if path == '/api/admin/login':
                return self.login()
            if path == '/api/admin/logout':
                return self.logout()
            if path == '/api/admin/wipe' and admin:
                body = self.json_body()
                shred = body.get('shred')
                return self.send_json(panic_wipe(bool(body.get('library')), None if shred is None else bool(shred)))
            return self.err('not found', 404)

        if method == 'DELETE' and not admin and path.startswith('/api/files/'):
            # uploaders can delete their own files with the key their phone got at upload
            meta = find_item(path.rsplit('/', 1)[1])
            key = qs.get('key', [''])[0]
            if not meta or not key or not meta.get('owner') or \
                    not secrets.compare_digest(meta['owner'], owner_hash(key)):
                return self.err('not found', 404)
            delete_item(meta)
            return self.send_json({'ok': True})

        if method == 'DELETE' and admin:
            if path.startswith('/api/files/'):
                meta = find_item(path.rsplit('/', 1)[1])
                if not meta:
                    return self.err('not found', 404)
                delete_item(meta)
                return self.send_json({'ok': True})
            if path.startswith('/api/board/'):
                return self.delete_post(path.rsplit('/', 1)[1])
            if path.startswith('/api/shout/'):
                return self.delete_shout(path.rsplit('/', 1)[1])
            if path == '/api/library':
                lib, target = library_root_for(qs.get('path', [''])[0])
                if not target or not os.path.isfile(target):
                    return self.err('not found', 404)
                os.unlink(target)
                return self.send_json({'ok': True})
        return self.err('not found', 404)

    # ---- pages

    def index(self, admin, qs):
        if admin and 'token' in qs:
            # trade the URL token for a cookie, then drop it from the address bar
            self.send_response(302)
            self.send_header('Set-Cookie', f'pp_admin={CFG["admin_token"]}; HttpOnly; SameSite=Strict; Path=/')
            self.send_header('Location', '/')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_static('index.html')

    # ---- drop-side admin login
    #
    # Plain HTTP, so the password must never cross the air. The device stores
    # key = sha256(salt + password). Login: server hands out a one-use nonce;
    # the page sends proof = sha256(nonce + key). A sniffer sees nonce+proof,
    # which can't be replayed (nonce is single-use) but could be brute-forced
    # offline, so use a real password. The session cookie is still sniffable
    # on an open SSID, which is why drop admin is off in Public mode by default.

    def login_challenge(self):
        if not drop_admin_allowed() or self.is_admin_listener:
            return self.err('drop admin is off', 403)
        nonce = secrets.token_hex(16)
        with lock:
            now = time.time()
            for n in [n for n, exp in NONCES.items() if exp < now]:
                del NONCES[n]
            NONCES[nonce] = now + 120
        return self.send_json({'salt': CFG['admin_salt'], 'nonce': nonce})

    def login(self):
        if not drop_admin_allowed() or self.is_admin_listener:
            return self.err('drop admin is off', 403)
        if not allow(self.ip, 'login', 5, 600):
            return self.roll('too many tries, wait 10 minutes', 429)
        body = self.json_body()
        nonce, proof = str(body.get('nonce', '')), str(body.get('proof', ''))
        with lock:
            fresh = NONCES.pop(nonce, 0) > time.time()       # single use
        want = hashlib.sha256((nonce + CFG['admin_key']).encode()).hexdigest()
        if not fresh or not secrets.compare_digest(proof, want):
            return self.roll('wrong password', 403)
        token = secrets.token_urlsafe(24)
        with lock:
            now = time.time()
            for t in [t for t, exp in SESSIONS.items() if exp < now]:
                del SESSIONS[t]
            SESSIONS[token] = now + SESSION_TTL
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header('Set-Cookie', f'pp_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def logout(self):
        m = re.search(r'pp_session=([A-Za-z0-9_\-]+)', self.headers.get('Cookie', ''))
        if m:
            with lock:
                SESSIONS.pop(m.group(1), None)
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header('Set-Cookie', 'pp_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def api_info(self, admin):
        kind, _, used, cap = cached('capacity', 5, capacity)
        data = {
            'title': CFG['title'],
            'mode': CFG['mode'],
            'admin': admin,
            'drop_admin': self.is_admin_listener or drop_admin_allowed(),
            'session': admin and not self.is_admin_listener,
            'uploads': bool(CFG['uploads']) or admin,
            'shoutbox': bool(CFG['shoutbox']),
            'board': bool(CFG['board']),
            'store': kind,
            'used': used,
            'cap': cap,
            'max_file': int(CFG['max_file_mb']) * 1024 * 1024,
            'blocked_ext': [e.strip().lower().lstrip('.') for e in CFG['blocked_ext'].split(',') if e.strip()],
            'default_expiry': CFG['default_expiry'],
            'expiry_options': list(EXPIRY),
            'clients': cached('stations', 5, station_count),
            'address': 'http://drop.lan',
            'ip': DROP_IP,
        }
        self.send_json(data)

    # ---- files

    def upload(self, qs, admin):
        if not (CFG['uploads'] or admin):
            return self.err('uploads are switched off', 403)
        if not allow(self.ip, 'upload', 60, 3600):
            return self.err('slow down', 429)
        name = clean_text(qs.get('name', ['file'])[0], 200).replace('/', '_').replace('\\', '_') or 'file'
        ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
        blocked = [e.strip().lower().lstrip('.') for e in CFG['blocked_ext'].split(',') if e.strip()]
        if ext and ext in blocked:
            return self.err(f'.{ext} files are not allowed here', 415)
        try:
            length = int(self.headers.get('Content-Length') or -1)
        except ValueError:
            length = -1
        if length < 0:
            return self.err('Content-Length required', 411)
        attached = qs.get('attach', ['0'])[0] == '1'
        max_file = BOARD_IMG_MAX if attached else int(CFG['max_file_mb']) * 1024 * 1024
        if length > max_file:
            return self.err('file too big', 413)
        mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
        if attached and not re.match(r'^image/(png|jpeg|gif|webp)$', mime):
            return self.err('board images must be png, jpg, gif or webp', 415)

        with lock:
            kind, root, used, cap = capacity()
            if used + length > cap:
                return self.err('the drop is full', 507)
            item_id = secrets.token_hex(8)
            mp, bp = item_paths(root, item_id)
            PENDING['bytes'] += length
        try:
            return self.receive_upload(qs, item_id, mp, bp, name, mime, length, attached)
        finally:
            with lock:
                PENDING['bytes'] -= length

    def receive_upload(self, qs, item_id, mp, bp, name, mime, length, attached):

        expiry = qs.get('expiry', [CFG['default_expiry']])[0]
        ttl = EXPIRY.get(expiry, 0)
        burn = qs.get('burn', ['0'])[0] == '1'
        want_pin = qs.get('pin', ['0'])[0] == '1'
        meta = {
            'id': item_id, 'kind': 'file', 'name': name, 'size': length, 'mime': mime,
            'created': int(time.time()), 'expires': int(time.time()) + ttl if ttl else 0,
            'burn': burn, 'attached': attached, 'downloads': 0, 'pin': '', 'salt': '',
        }
        owner = secrets.token_urlsafe(16)
        meta['owner'] = owner_hash(owner)
        pin = None
        if want_pin and not attached:
            pin = unique_pin()
            meta['salt'] = secrets.token_hex(8)
            meta['pin'] = pin_hash(meta['salt'], pin)

        got = 0
        try:
            with open(bp, 'wb') as f:
                while got < length:
                    chunk = self.rfile.read(min(CHUNK, length - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
        except OSError:
            pass
        if got != length:
            try:
                os.unlink(bp)
            except OSError:
                pass
            return self.err('upload interrupted', 400)
        save_json(mp, meta)
        out = {'id': item_id, 'name': name, 'owner': owner}
        if pin:
            out['pin'] = pin
        return self.send_json(out)

    def get_item(self, item_id, inline):
        meta = find_item(item_id)
        if not meta or meta.get('pin'):
            return self.err('not found', 404)   # PIN drops are only reachable through /p/<pin>
        return self.serve_item(meta, inline)

    def serve_item(self, meta, inline):
        _, bp = item_paths(meta['_root'], meta['id'])
        burn = bool(meta.get('burn'))
        if burn and self.command != 'HEAD':
            # claim it first: a second simultaneous download finds nothing
            claimed = bp + '.claimed'
            with lock:
                try:
                    os.rename(bp, claimed)
                except OSError:
                    return self.err('not found', 404)
            try:
                complete = self.send_file(claimed, meta['name'], meta['mime'], False, allow_range=False)
            except OSError:
                complete = False
            if complete:
                for p in (claimed, item_paths(meta['_root'], meta['id'])[0]):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass
            else:
                os.rename(claimed, bp)       # interrupted: it's still unread
            return
        complete = self.send_file(bp, meta['name'], meta['mime'], inline and not burn, allow_range=not burn)
        if self.command == 'HEAD':
            return
        if complete:
            meta['downloads'] = int(meta.get('downloads', 0)) + 1
            if burn:
                delete_item(meta)
            else:
                mp, _ = item_paths(meta['_root'], meta['id'])
                save_json(mp, {k: v for k, v in meta.items() if not k.startswith('_')})

    def pickup(self, pin):
        if not allow(self.ip, 'pin', 12, 600):   # the page does HEAD then GET, so 6 real tries
            return self.err('too many tries, wait 10 minutes', 429)
        if not re.fullmatch(r'\d{6}', pin or ''):
            return self.err('bad code', 404)
        for meta in all_items():
            if meta.get('pin') and secrets.compare_digest(meta['pin'], pin_hash(meta.get('salt', ''), pin)):
                return self.serve_item(meta, False)
        return self.err('no drop with that code', 404)

    def get_library(self, rel, inline, admin=False):
        doc = docs_file(rel)
        if doc:
            if not docs_visible(admin):
                return self.err('not found', 404)
            # markdown is shown as plain text so it reads on any phone
            return self.send_file(doc, os.path.basename(doc), 'text/plain', True)
        lib, target = library_root_for(rel)
        if not target or not os.path.isfile(target):
            return self.err('not found', 404)
        mime = mimetypes.guess_type(target)[0] or 'application/octet-stream'
        self.send_file(target, os.path.basename(target), mime, inline)

    def library_upload(self, qs):
        rel = (qs.get('path', [''])[0] or '').strip('/')
        if not rel or '..' in rel.split('/'):
            return self.err('bad path', 400)
        try:
            length = int(self.headers.get('Content-Length') or -1)
        except ValueError:
            length = -1
        if length < 0:
            return self.err('Content-Length required', 411)
        with lock:
            kind, root, used, cap = capacity()
            if used + length > cap:
                return self.err('the drop is full', 507)
        lib = os.path.realpath(os.path.join(root, 'library'))
        target = os.path.realpath(os.path.join(lib, rel))
        if not target.startswith(lib + os.sep):
            return self.err('bad path', 400)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        got = 0
        try:
            with open(target + '.part', 'wb') as f:
                while got < length:
                    chunk = self.rfile.read(min(CHUNK, length - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
        except OSError:
            pass
        if got != length:
            try:
                os.unlink(target + '.part')
            except OSError:
                pass
            return self.err('upload interrupted', 400)
        os.replace(target + '.part', target)
        return self.send_json({'ok': True, 'path': rel})

    # ---- shoutbox / board

    def post_shout(self):
        if not allow(self.ip, 'shout', 1, 3):
            return self.err('slow down', 429)
        body = self.json_body()
        msg = clean_text(body.get('msg'), 500)
        if not msg:
            return self.err('empty message')
        with lock:
            shouts = read_json(SHOUT, [])
            shouts.append({'id': secrets.token_hex(4), 't': int(time.time()),
                           'name': clean_text(body.get('name'), 24) or 'anon', 'msg': msg})
            save_json(SHOUT, shouts[-SHOUT_MAX:])
        return self.send_json({'ok': True})

    def delete_shout(self, sid):
        with lock:
            shouts = [s for s in read_json(SHOUT, []) if s.get('id') != sid]
            save_json(SHOUT, shouts)
        return self.send_json({'ok': True})

    def post_board(self):
        if not allow(self.ip, 'board', 1, 10):
            return self.err('slow down', 429)
        body = self.json_body()
        text = clean_text(body.get('text'), 4000)
        image = body.get('image') or ''
        if image:
            meta = find_item(image)
            if not meta or not meta.get('attached'):
                image = ''
        if not text and not image:
            return self.err('empty post')
        post = {'id': secrets.token_hex(6), 't': int(time.time()),
                'name': clean_text(body.get('name'), 24) or 'anon',
                'subject': clean_text(body.get('subject'), 120), 'text': text, 'image': image}
        with lock:
            board = read_json(BOARD, [])
            parent = body.get('parent')
            if parent:
                for thread in board:
                    if thread['id'] == parent:
                        thread.setdefault('replies', []).append(post)
                        thread['bump'] = post['t']
                        break
                else:
                    return self.err('thread is gone', 404)
            else:
                post['replies'] = []
                post['bump'] = post['t']
                board.append(post)
            board.sort(key=lambda th: th.get('bump', th['t']), reverse=True)
            for dead in board[BOARD_MAX:]:
                drop_post_images(dead)
            save_json(BOARD, board[:BOARD_MAX])
        return self.send_json({'ok': True})

    def delete_post(self, pid):
        with lock:
            board = read_json(BOARD, [])
            keep = []
            for thread in board:
                if thread['id'] == pid:
                    drop_post_images(thread)
                    continue
                replies = []
                for r in thread.get('replies', []):
                    if r['id'] == pid:
                        drop_post_images(r)
                    else:
                        replies.append(r)
                thread['replies'] = replies
                keep.append(thread)
            save_json(BOARD, keep)
        return self.send_json({'ok': True})


class AdminHandler(Handler):
    is_admin_listener = True


def drop_post_images(post):
    for p in [post] + post.get('replies', []):
        if p.get('image'):
            meta = find_item(p['image'])
            if meta:
                delete_item(meta)


def unique_pin():
    active = [m for m in all_items() if m.get('pin')]
    while True:
        pin = f'{secrets.randbelow(1000000):06d}'
        if not any(secrets.compare_digest(m['pin'], pin_hash(m.get('salt', ''), pin)) for m in active):
            return pin


def panic_wipe(include_library, shred=None):
    """Files vanish from the drop immediately; with shred they're then
    overwritten in the background (see wipe.py for what shred can't promise)."""
    if shred is None:
        shred = bool(CFG.get('shred'))
    with lock:
        result = wipe.local_wipe([r for _, r in roots()], include_library, shred, background=True, state=MODDIR)
        for path in (SHOUT, BOARD):
            if not os.path.exists(path):
                save_json(path, [])
    return result


def station_count():
    try:
        out = subprocess.run(['iw', 'dev', WIFI_IF, 'station', 'dump'], capture_output=True, timeout=3).stdout
        return out.count(b'Station ')
    except Exception:
        return 0


# ---------------------------------------------------------------- DNS

def dns_server():
    """Answers every A query with the drop's IP (public) or only drop names (private)."""
    while True:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((DROP_IP, DNS_PORT))
            break
        except OSError:
            time.sleep(3)
    ip_bytes = socket.inet_aton(DROP_IP)
    probe_bytes = socket.inet_aton(PROBE_IP)
    while True:
        try:
            data, addr = sock.recvfrom(512)
            if len(data) < 12:
                continue
            qid, flags, qd = struct.unpack('>HHH', data[:6])
            if qd != 1:
                continue
            i, labels = 12, []
            while i < len(data) and data[i] != 0:
                n = data[i]
                labels.append(data[i + 1:i + 1 + n].decode('ascii', 'ignore').lower())
                i += 1 + n
            qend = i + 5
            if qend > len(data):
                continue
            qtype, _ = struct.unpack('>HH', data[i + 1:qend])
            name = '.'.join(labels)
            question = data[12:qend]
            # every name resolves to the drop in both modes (there is no upstream
            # anyway); OS probe names get PROBE_IP so phones show the pop-up
            if qtype == 1:
                addr_bytes = probe_bytes if name in PROBE_NAMES else ip_bytes
                rcode, answers = 0, b'\xc0\x0c' + struct.pack('>HHIH', 1, 1, 30, 4) + addr_bytes
            else:
                rcode, answers = 0, b''                      # NOERROR, no AAAA etc.
            header = struct.pack('>HHHHHH', qid, 0x8180 | rcode, 1, 1 if answers else 0, 0, 0)
            sock.sendto(header + question + answers, addr)
        except Exception:
            continue


# ---------------------------------------------------------------- janitor

def janitor():
    while True:
        try:
            now = time.time()
            for meta in all_items():
                if meta.get('expires') and meta['expires'] < now:
                    delete_item(meta)
            subprocess.run(['sh', FW, 'up'], capture_output=True, timeout=20)   # re-assert isolation rules
            kind, _, used, cap = capacity()
            save_json(STATUS, {'running': True, 'pid': os.getpid(), 'store': kind, 'used': used, 'cap': cap,
                               'clients': station_count(), 'files': len(all_items()), 't': int(now)})
        except Exception:
            pass
        time.sleep(15)


# ---------------------------------------------------------------- main

def serve(addr, handler):
    while True:
        try:
            httpd = ThreadingHTTPServer(addr, handler)
            httpd.daemon_threads = True
            httpd.serve_forever()
        except OSError:
            time.sleep(3)


def main():
    global CFG
    os.makedirs(MODDIR, exist_ok=True)
    CFG = load_config()
    roots()
    for target in (janitor, dns_server):
        threading.Thread(target=target, daemon=True).start()
    # finish any shred a power cut interrupted
    threading.Thread(target=lambda: [wipe.shred_quarantine(r) for _, r in roots()], daemon=True).start()
    threading.Thread(target=serve, args=((ADMIN_IP, ADMIN_PORT), AdminHandler), daemon=True).start()
    serve((DROP_IP, DROP_PORT), Handler)


if __name__ == '__main__':
    main()
