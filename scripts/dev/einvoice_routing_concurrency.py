# Real PostgreSQL concurrency for UAE e-invoicing with several providers. Run through `odoo shell` on a THROWAWAY
# database whose name starts with "mprace" (it commits fixtures and is dropped afterwards):
#     odoo shell -d mprace1 --no-http < scripts/dev/einvoice_routing_concurrency.py
# Odoo's own tests run on ONE connection, so they cannot show a race. Here every worker has its own connection and
# transaction, and the two providers are stand-ins that keep EVERY document they are given (no uniqueness of their
# own), so a second send would be seen. No network.
import os
import signal
import sys
import threading
import time
from datetime import timedelta
from unittest.mock import patch

import psycopg2

import odoo
from odoo import fields
from odoo.modules.registry import Registry
from odoo.tests import TransactionCase

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.tests.common import EInvoiceCase, use_connection

DB = env.cr.dbname  # noqa: F821
if not DB.startswith('mprace'):
    raise SystemExit('REFUSE: only a throwaway database named mprace*')
PROVIDER, SUB, EINV = 'ncollection.einvoice.provider', 'ncollection.einvoice.submission', 'ncollection.einvoice'
dsn = odoo.sql_db.connection_info_for(DB)[1]
failures = []


def server(query, args=()):
    """The provider's own books: a connection that commits at once, whatever happens to Odoo's transaction."""
    connection = psycopg2.connect(**dsn)
    connection.autocommit = True
    try:
        with connection.cursor() as cr:
            cr.execute(query, args)
            return cr.fetchall() if cr.description else None
    finally:
        connection.close()


class RaceAdapter(contract.AdapterBase):
    CAPABILITIES = contract.KNOWN_CAPABILITIES
    delay = 0.3
    die = False

    def submit(self, request):
        time.sleep(self.delay)
        (number,), = server('INSERT INTO nc_race_server (provider, key) VALUES (%s, %s) RETURNING id',
                            (self.code, request.idempotency_key))
        if RaceAdapter.die:
            os.kill(os.getpid(), signal.SIGKILL)  # the provider holds it; nobody will ever hear the answer
        return self._result(request, number)

    def _result(self, request, number, duplicate=False):
        return contract.SubmissionResult(
            status='accepted', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            asp_document_id='%s-%d' % (self.code, number), duplicate=duplicate)

    def find_submission(self, request):
        found = server('SELECT id FROM nc_race_server WHERE provider = %s AND key = %s',
                       (self.code, request.idempotency_key))
        return self._result(request, found[0][0], True) if found else None


class RaceA(RaceAdapter):
    code = 'nc_race_a'


class RaceB(RaceAdapter):
    code = 'nc_race_b'


class RaceC(RaceAdapter):
    code = 'nc_race_c'


def work(call, results, index, barrier=None, wait=0):
    """One worker: its own connection, its own transaction, the way a job runs."""
    try:
        with Registry(DB).cursor() as cr:
            mine = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {'allowed_company_ids': company.ids})
            if barrier:
                barrier.wait()
            time.sleep(wait)
            results[index] = call(mine)
    except Exception as exc:  # noqa: BLE001 - a refused worker is a result here
        results[index] = '%s: %s' % (type(exc).__name__, str(exc).strip().split('\n')[0][:90])


def together(*calls, waits=None):
    results, barrier = [None] * len(calls), threading.Barrier(len(calls))
    threads = [threading.Thread(target=work, args=(call, results, i, barrier, (waits or {}).get(i, 0)))
               for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(50)
    env.cr.rollback()  # noqa: F821 - see what they committed
    env.invalidate_all()  # noqa: F821
    return results


def expect(what, good, detail=''):
    print('%s %s %s' % ('OK  ' if good else 'FAIL', what, detail))
    if not good:
        failures.append(what)


def held(key):
    return [row[0] for row in server('SELECT provider FROM nc_race_server WHERE key = %s', (key,))]


# ---------------------------------------------------------------- fixtures, committed
server('CREATE TABLE IF NOT EXISTS nc_race_server (id serial PRIMARY KEY, provider text, key text)')
EInvoiceCase.env = env  # noqa: F821
with patch.object(TransactionCase, 'setUpClass', classmethod(lambda cls: None)):
    EInvoiceCase.setUpClass()
company = EInvoiceCase.company
env = EInvoiceCase.env
case = EInvoiceCase('_invoice')
patch.object(type(env[EINV]), '_nc_adapter', lambda rec, provider: contract.get(provider.adapter)(
    provider, lambda name: 'x')).start()


def connection(cls, use=False):
    contract.register(cls)
    record = env[PROVIDER].sudo().create({'name': cls.code, 'company_id': company.id})
    if use:
        return use_connection(record, cls)
    env.flush_all()
    env.cr.execute('UPDATE ncollection_einvoice_provider SET adapter = %s WHERE id = %s', (cls.code, record.id))
    record.invalidate_recordset()
    record.write({'state': 'verified'})
    record.action_nc_approve()
    return record


def document():
    record = case._einvoice()
    record.action_prepare()
    record.action_generate_xml()
    return case._validated(record)


def queued():
    record = document()
    record.action_submit()
    record.current_submission_id.sudo().next_attempt_at = fields.Datetime.now() - timedelta(minutes=1)
    env.cr.commit()
    return record.current_submission_id


def send(submission):
    return lambda mine: mine[SUB].browse(submission.id)._nc_job_submit()


a, b, c = connection(RaceA, use=True), connection(RaceB), connection(RaceC)
env.cr.commit()

# ---------------------------------------------------------------- 1. six workers, one document
submission = queued()
results = together(*[send(submission)] * 6)
expect('six workers send ONE document once', held(submission.idempotency_key) == ['nc_race_a']
       and submission.state == 'done' and results.count('accepted') == 1, results)

# ---------------------------------------------------------------- 2. six documents at once
several = [queued() for _i in range(6)]
results = together(*[send(one) for one in several])
for _again in range(3):  # a worker that lost a serialization race runs again, as the job queue would
    waiting = [one for one in several if one.state != 'done']
    if waiting:
        together(*[send(one) for one in waiting])
expect('six documents are each sent once', all(held(one.idempotency_key) == ['nc_race_a'] and one.state == 'done'
                                               for one in several), results)

# ---------------------------------------------------------------- 3. six people press Submit on one document
record = document()
env.cr.commit()
results = together(*[lambda mine: mine[EINV].browse(record.id).action_submit() and None] * 6)
expect('six submits queue ONE submission', len(record.submission_ids) == 1, results)
submission = record.submission_ids
together(send(submission))

# ---------------------------------------------------------------- 4. one fiscal number through two records
first, twin = document(), document()
env.flush_all()
env.cr.execute('UPDATE ncollection_einvoice SET invoice_number = %s WHERE id = %s', (first.invoice_number, twin.id))
env.invalidate_all()
env.cr.commit()
results = together(*[lambda mine, one=one: mine[EINV].browse(one.id).action_submit() and None
                     for one in (first, twin)])
open_ones = (first | twin).submission_ids
expect('one fiscal number is queued once', len(open_ones) == 1, results)
together(send(open_ones))

# ---------------------------------------------------------------- 5. the process dies after the provider accepted
submission = queued()
kept = (odoo.sql_db._Pool, odoo.sql_db._Pool_readonly, Registry(DB)._db, Registry(DB)._db_readonly)  # noqa: F841
child = os.fork()
if not child:
    odoo.sql_db._Pool = None  # its own connections; the parent's stay referenced and untouched
    odoo.sql_db._Pool_readonly = None
    Registry(DB)._db, Registry(DB)._db_readonly = odoo.sql_db.db_connect(DB), None
    RaceAdapter.die = True
    work(send(submission), [None], 0)
    os._exit(1)
_pid, status = os.waitpid(child, 0)
time.sleep(1)
env.cr.rollback()
env.invalidate_all()
killed = os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
expect('killed after the provider stored it', killed and held(submission.idempotency_key) == ['nc_race_a']
       and submission.state != 'done', submission.state)
a.action_nc_drain()
env.cr.commit()
blocked = together(lambda mine: mine[PROVIDER].browse(b.id).action_nc_activate() and None)
expect('no other provider is put to use while its outcome is unknown', b.nc_link_state == 'approved', blocked)
results = together(*[send(submission)] * 3)
expect('the next run finds it and never sends it again', held(submission.idempotency_key) == ['nc_race_a']
       and submission.state == 'done', results)

# ---------------------------------------------------------------- 6. two activations at once
generation = a.nc_generation
results = together(*[lambda mine, one=one: mine[PROVIDER].browse(one.id).action_nc_activate() and None
                     for one in (b, c)])
in_use = (a | b | c).filtered(lambda one: one.nc_link_state == 'active')
expect('two activations at once: ONE wins', len(in_use) == 1 and in_use in (b | c)
       and max((a | b | c).mapped('nc_generation')) == generation + 1, results)

# ---------------------------------------------------------------- 7. a switch while a document is on its way
winner, other = in_use, (b | c) - in_use
for round_ in range(3):
    submission = queued()
    RaceAdapter.delay = 1.0
    results = together(
        send(submission),
        lambda mine: mine[PROVIDER].browse(winner.id).action_nc_drain() and None,
        lambda mine: mine[PROVIDER].browse(other.id).action_nc_activate() and None,
        waits={1: 0.3 * round_, 2: 0.3 * round_ + 0.2})
    RaceAdapter.delay = 0.3
    where = held(submission.idempotency_key)
    active = env[PROVIDER].sudo()._nc_outgoing(company)
    expect('switch during a send, round %d: never through the other one' % (round_ + 1),
           where in ([], [winner.adapter]) and len(active) == 1 and submission.provider_id == winner
           and (submission.state == 'done') == bool(where), (where, submission.state, results))
    if winner.nc_link_state == 'draining':
        if submission.state != 'done':
            submission.sudo().next_attempt_at = fields.Datetime.now() - timedelta(minutes=1)
        winner.action_nc_resume()
        env.cr.commit()
        together(send(submission))
    expect('  and the document arrived exactly once', held(submission.idempotency_key) == [winner.adapter],
           submission.state)

# ---------------------------------------------------------------- the whole run
twice = server('SELECT key, count(*) FROM nc_race_server GROUP BY key HAVING count(*) > 1')
expect('no document was received twice in the whole run', not twice, twice)
print('RESULT %s' % ('FAILED: %s' % '; '.join(failures) if failures else 'all passed'))
sys.stdout.flush()
os._exit(1 if failures else 0)
