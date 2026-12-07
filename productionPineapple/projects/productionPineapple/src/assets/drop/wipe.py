#!/usr/bin/env python3
"""productionPineapple panic wipe (okamotodesigns).

    python3 wipe.py                      wipe drop files, board, shoutbox
    python3 wipe.py --library            ...and the library too
    python3 wipe.py --shred / --no-shred override the configured shred setting
    python3 wipe.py --resume             finish any shredding a power cut interrupted

Without shred: unlink + sync (fast, but undelete tools can recover data).
With shred: files are moved into a hidden quarantine folder instantly (they
vanish from the drop), then overwritten with random data, synced and unlinked.
On flash (eMMC / USB) wear-levelling can keep stale copies out of the OS's
reach, so shred defeats undelete tools, not a chip-off lab.

If the drop server is up we ask it to do the work (it holds the lock);
otherwise we work straight off disk.
"""

import json
import os
import shutil
import sys
import threading
import time
import urllib.request

STATE = '/root/.productionPineapple'
CONFIG = os.path.join(STATE, 'config.json')
QUARANTINE = '.shred'
CHUNK = 1024 * 1024


def load_config():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def storage_roots():
    roots = [os.path.join(STATE, 'drop')]
    try:
        with open('/proc/mounts') as f:
            for line in f:
                dev, mnt = line.split()[:2]
                if dev.startswith('/dev/sd') and (mnt == '/usb' or mnt.startswith('/mnt/')):
                    roots.append(os.path.join(mnt, 'productionPineapple'))
    except OSError:
        pass
    return [r for r in roots if os.path.isdir(r)]


def overwrite(path, noise):
    """Overwrite a file in place with random data, then unlink it."""
    try:
        size = os.path.getsize(path)
        with open(path, 'r+b', buffering=0) as f:
            done = 0
            while done < size:
                n = min(CHUNK, size - done)
                f.write(noise[:n])
                done += n
            os.fsync(f.fileno())
    except OSError:
        pass
    try:
        os.unlink(path)
    except OSError:
        pass


def shred_quarantine(root):
    """Overwrite + remove everything waiting in <root>/.shred/."""
    q = os.path.join(root, QUARANTINE)
    if not os.path.isdir(q):
        return 0
    noise = os.urandom(CHUNK)   # one random block reused: cheap on a 580 MHz MIPS, still destroys content
    n = 0
    for dp, dirs, files in os.walk(q, topdown=False):
        for name in files:
            overwrite(os.path.join(dp, name), noise)
            n += 1
        for d in dirs:
            try:
                os.rmdir(os.path.join(dp, d))
            except OSError:
                pass
    shutil.rmtree(q, ignore_errors=True)
    os.sync()
    return n


def local_wipe(roots, include_library, shred, background=False, state=STATE):
    """Wipe straight off disk. Returns {'ok', 'deleted', 'library', 'shred'}."""
    deleted = 0
    stamp = str(int(time.time() * 1000))
    for root in roots:
        items = os.path.join(root, 'items')
        targets = [items] + ([os.path.join(root, 'library')] if include_library else [])
        if shred:
            q = os.path.join(root, QUARANTINE, stamp)
            os.makedirs(q, exist_ok=True)
        for t in targets:
            if not os.path.isdir(t):
                continue
            if t == items:
                deleted += len([n for n in os.listdir(t) if n.endswith('.bin')])
            if shred:
                os.replace(t, os.path.join(q, os.path.basename(t)))   # instant: gone from the drop
            else:
                shutil.rmtree(t, ignore_errors=True)
            os.makedirs(t, exist_ok=True)
    # board + shoutbox (small text, internal)
    for name in ('shout.json', 'board.json'):
        p = os.path.join(state, name)
        if os.path.exists(p):
            if shred:
                overwrite(p, os.urandom(CHUNK))
            else:
                os.unlink(p)
    os.sync()
    if shred:
        work = lambda: [shred_quarantine(r) for r in roots]
        if background:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
    return {'ok': True, 'deleted': deleted, 'library': include_library, 'shred': shred}


def wipe(include_library=False, shred=None):
    cfg = load_config()
    if shred is None:
        shred = bool(cfg.get('shred'))
    try:
        req = urllib.request.Request(
            'http://172.16.42.1:8088/api/admin/wipe',
            data=json.dumps({'library': include_library, 'shred': shred}).encode(),
            headers={'Cookie': f'pp_admin={cfg.get("admin_token", "")}', 'Content-Type': 'application/json'},
            method='POST')
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except Exception:
        pass
    return local_wipe(storage_roots(), include_library, shred)


if __name__ == '__main__':
    if '--resume' in sys.argv:
        print(json.dumps({'resumed': sum(shred_quarantine(r) for r in storage_roots())}))
    else:
        s = True if '--shred' in sys.argv else False if '--no-shred' in sys.argv else None
        print(json.dumps(wipe('--library' in sys.argv, s)))
