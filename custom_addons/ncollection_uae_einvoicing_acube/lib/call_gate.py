# -*- coding: utf-8 -*-
"""One pace for one provider account, across every process and every tenant database of this server. Pure: no Odoo.

The provider counts the requests of an ACCOUNT, and the operator's account serves every company; a limit kept per
company, per database or per worker process would not add up. The state is a small file per account, locked for the
moment of a decision (never during a request): when the next request may leave, and until when the account is held
because the provider answered 429. It holds no credential and no document.

Requests are spaced evenly. A short wait is waited here; a long one is an AdapterError the engine retries later
(TRANSIENT 'rate-limited', nothing was sent)."""

import fcntl
import hashlib
import json
import os
import stat
import tempfile
import time

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract

FOLDER_ENV = 'NC_EINVOICE_GATE_DIR'
MAX_WAIT = 20  # seconds a job may wait for its turn
DEFAULT_HOLD = 60  # a 429 without Retry-After
MAX_HOLD = 3600


class CallGate:

    def __init__(self, account, per_minute=0, folder=None, clock=time.time, sleep=time.sleep):
        self.per_minute, self.clock, self.sleep = per_minute, clock, sleep
        self.folder = folder or os.environ.get(FOLDER_ENV) or os.path.join(
            tempfile.gettempdir(), 'nc-einvoice-gate-%d' % os.getuid())
        self.path = os.path.join(self.folder, hashlib.sha256(account.encode()).hexdigest()[:32])

    def _update(self, change):
        """``change(state) -> result`` under the account's lock."""
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        found = os.lstat(self.folder)
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid() or found.st_mode & 0o022:
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'gate-folder',
                                        'the folder of the request limit is not a private folder of this service')
        with os.fdopen(os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'r+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                state = json.loads(handle.read() or '{}')
            except ValueError:
                state = {}
            result = change(state)
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(state))
        return result

    def _turn(self, state):
        now = self.clock()
        held = min(state.get('hold', 0), now + MAX_HOLD)  # a clock that was wrong never closes the gate for good
        if held > now:
            return None, held - now
        slot = max(now, min(state.get('next', 0), now + MAX_HOLD))
        if slot - now > MAX_WAIT:
            return None, slot - now
        if self.per_minute:
            state['next'] = slot + 60.0 / self.per_minute
        return slot - now, 0

    def wait(self):
        wait, later = self._update(self._turn)
        if wait is None:
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'rate-limited',
                                        'the provider account is at its request limit', retry_after=int(later) + 1)
        if wait:
            self.sleep(wait)

    def hold(self, seconds):
        until = self.clock() + min(max(seconds, 1), MAX_HOLD)
        self._update(lambda state: state.update(hold=max(until, state.get('hold', 0))))

    def guard(self, transport):
        """``transport`` behind this gate."""
        def guarded(method, url, headers=None, body=None):
            self.wait()
            response = transport(method, url, headers, body)
            if response.status == 429:
                value = next((v for k, v in response.headers.items() if str(k).lower() == 'retry-after'), '')
                self.hold(int(value) if str(value).isdigit() else DEFAULT_HOLD)
            return response
        return guarded
