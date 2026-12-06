#!/usr/bin/env python3
"""productionPineapple module backend (okamotodesigns).

Control plane only: settings, start/stop, status, panic wipe, button binding.
The drop itself is assets/drop/server.py, run by procd via
/etc/init.d/productionpineapple so it outlives this process.
"""

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess

from pineapple.modules import Module, Request

module = Module('productionPineapple', logging.INFO)

HERE = os.path.dirname(os.path.abspath(__file__))
DROP = os.path.join(HERE, 'assets', 'drop')
STATE = '/root/.productionPineapple'
CONFIG = os.path.join(STATE, 'config.json')
LIVE = os.path.join(STATE, 'live')
STATUS = '/tmp/productionPineapple.status.json'
JOB_RESULT = '/tmp/productionPineapple.job.json'
INIT = '/etc/init.d/productionpineapple'
BUTTON = '/etc/pineapple/button_script'
BUTTON_BACKUP = os.path.join(STATE, 'button_script.orig')
BUTTON_MARK = '# productionPineapple panic wipe'

DEFAULTS = {
    'title': 'productionPineapple',
    'mode': 'private',
    'ssid': 'productionPineapple',
    'passphrase': '',
    'internal_cap_mb': 1024,
    'max_file_mb': 4096,
    'blocked_ext': '',
    'default_expiry': 'never',
    'uploads': True,
    'shoutbox': True,
    'board': True,
    'autostart': False,
    'shred': False,
    'drop_admin': True,
    'drop_admin_public': False,
    'lockout_clip': '',
    'welcome': '',
    'admin_token': '',
    'admin_salt': '',
    'admin_key': '',     # sha256(salt + password); the password itself is never stored
}
SECRET_KEYS = ('admin_token', 'admin_salt', 'admin_key')
EDITABLE = [k for k in DEFAULTS if k not in SECRET_KEYS]
NETWORK_KEYS = ('mode', 'ssid', 'passphrase')   # changing these rebuilds radio0


def run(cmd, timeout=60):
    p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).decode(errors='replace').strip()


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    if not cfg['admin_token']:
        cfg['admin_token'] = secrets.token_urlsafe(24)
        save_config(cfg)
    return cfg


def save_config(cfg):
    os.makedirs(STATE, exist_ok=True)
    tmp = CONFIG + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(cfg, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)


def install_service():
    """(Re)install the init script so the drop runs under procd."""
    shutil.copyfile(os.path.join(DROP, 'init.sh'), INIT)
    os.chmod(INIT, 0o755)
    for name in ('server.py', 'fw.sh', 'net.sh', 'job.sh'):
        os.chmod(os.path.join(DROP, name), 0o755)
    run([INIT, 'enable'])


def is_live():
    rc, out = run(['pgrep', '-f', 'productionPineapple/assets/drop/server.py'])
    return rc == 0 and bool(out)


def evil_portal_running():
    rc, out = run(['iptables', '-t', 'nat', '-L', 'PREROUTING', '-n'])
    return '172.16.42.1' in out


def button_bound():
    try:
        with open(BUTTON) as f:
            return BUTTON_MARK in f.read()
    except OSError:
        return False


def validate(cfg):
    if cfg['mode'] not in ('private', 'public'):
        return 'Mode must be private or public.'
    if not (1 <= len(cfg['ssid'].encode()) <= 32):
        return 'SSID must be 1 to 32 bytes.'
    if cfg['mode'] == 'private' and not (8 <= len(cfg['passphrase']) <= 63):
        return 'Private mode needs a passphrase of 8 to 63 characters.'
    if re.search(r"['\"\\`$]", cfg['ssid'] + cfg['passphrase']):
        return 'SSID and passphrase cannot contain quotes, backslashes, backticks or $.'
    if not (64 <= int(cfg['internal_cap_mb']) <= 1024):
        return 'Internal cap must be between 64 and 1024 MB.'
    if not (1 <= int(cfg['max_file_mb']) <= 32768):
        return 'Max file size must be between 1 MB and 32 GB.'
    if cfg['default_expiry'] not in ('never', '1h', '1d', '1w'):
        return 'Bad default expiry.'
    return None


@module.handles_action('get_status')
def get_status(request: Request):
    cfg = load_config()
    status = {}
    try:
        with open(STATUS) as f:
            status = json.load(f)
    except (OSError, ValueError):
        pass
    return {
        'live': is_live(),
        'wanted': os.path.exists(LIVE),
        'status': status,
        'evil_portal': evil_portal_running(),
        'button_bound': button_bound(),
        'admin_url': f'http://172.16.42.1:8088/?token={cfg["admin_token"]}',
        'drop_url': 'http://drop.lan',
        'job': job_state(),
    }


@module.handles_action('get_config')
def get_config(request: Request):
    cfg = load_config()
    out = {k: cfg[k] for k in EDITABLE}
    out['admin_password'] = ''                     # write-only
    out['admin_password_set'] = bool(cfg['admin_key'])
    return out


@module.handles_action('save_config')
def save_config_action(request: Request):
    cfg = load_config()
    before = {k: cfg[k] for k in NETWORK_KEYS}
    incoming = getattr(request, 'config', {}) or {}
    try:
        for k in EDITABLE:
            if k in incoming:
                cfg[k] = type(DEFAULTS[k])(incoming[k]) if not isinstance(DEFAULTS[k], bool) else bool(incoming[k])
    except (TypeError, ValueError):
        return 'Numbers only in the size fields.', False
    password = str(incoming.get('admin_password') or '')
    if password:
        if len(password) < 8:
            return 'Admin password needs at least 8 characters.', False
        cfg['admin_salt'] = secrets.token_hex(16)
        cfg['admin_key'] = hashlib.sha256((cfg['admin_salt'] + password).encode()).hexdigest()
    problem = validate(cfg)
    if problem:
        return problem, False
    save_config(cfg)
    if not is_live():
        return 'Saved.'
    if any(cfg[k] != before[k] for k in NETWORK_KEYS):
        # SSID/passphrase/mode changes need radio0 rebuilt: background job
        install_service()
        return launch_job('apply')
    # everything else only needs the drop server to reread its config
    run([INIT, 'restart'], timeout=30)
    return 'Saved and applied.'


def job_state():
    try:
        with open(JOB_RESULT) as f:
            job = json.load(f)
    except (OSError, ValueError):
        return None
    # a 'running' job whose process died (reboot, kill) is not running
    if job.get('state') == 'running' and not os.path.exists(f'/proc/{job.get("pid")}'):
        job['state'] = 'failed'
        job['message'] = 'The job was interrupted.'
    return job


def launch_job(name):
    """Network rebuilds take 10-30 s, longer than the Pineapple API waits for a
    module reply (that produced false errors in the panel). Run
    them detached and let the panel poll get_status for the result."""
    job = job_state()
    if job and job.get('state') == 'running':
        return 'Already working on it. Wait for the current job to finish.', False
    try:
        os.unlink(JOB_RESULT)
    except OSError:
        pass
    subprocess.Popen(['sh', os.path.join(DROP, 'job.sh'), name],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
    return {'job': name, 'state': 'running'}


@module.handles_action('start')
def start(request: Request):
    cfg = load_config()
    problem = validate(cfg)
    if problem:
        return problem, False
    install_service()
    return launch_job('start')


@module.handles_action('stop')
def stop(request: Request):
    return launch_job('stop')


@module.handles_action('wipe')
def wipe(request: Request):
    args = ['python3', os.path.join(DROP, 'wipe.py')]
    if getattr(request, 'library', False):
        args.append('--library')
    if hasattr(request, 'shred'):
        args.append('--shred' if request.shred else '--no-shred')
    # with the drop live this returns as soon as files are gone; shredding
    # continues in the server. With it down, wipe.py shreds in the foreground.
    rc, out = run(args, timeout=3600)
    try:
        return json.loads(out.splitlines()[-1])
    except (ValueError, IndexError):
        return f'Wipe failed: {out}', False


@module.handles_action('bind_button')
def bind_button(request: Request):
    """Short press of the hardware button = panic wipe (drop only, library kept)."""
    if getattr(request, 'enabled', False):
        if button_bound():
            return 'Already bound.'
        if not os.path.exists(BUTTON_BACKUP):
            shutil.copyfile(BUTTON, BUTTON_BACKUP)
        with open(BUTTON, 'w') as f:
            f.write('#!/bin/bash\n'
                    f'{BUTTON_MARK}. Original saved at {BUTTON_BACKUP}\n'
                    'LED R FAST\n'
                    f'python3 {os.path.join(DROP, "wipe.py")}\n'
                    'LED B SOLID\n')
        os.chmod(BUTTON, 0o755)
        return 'Button bound: a short press wipes the drop.'
    if os.path.exists(BUTTON_BACKUP):
        shutil.copyfile(BUTTON_BACKUP, BUTTON)
        os.chmod(BUTTON, 0o755)
        os.unlink(BUTTON_BACKUP)
    return 'Button restored to its original script.'


if __name__ == '__main__':
    module.start()
