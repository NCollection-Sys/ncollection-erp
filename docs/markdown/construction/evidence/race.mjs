// Real concurrency proof, over HTTP, with real sessions and roles: node race.mjs http://127.0.0.1:8079 demo
// Every scenario sends the same business event several times AT ONCE and then reads what the database holds.
// It creates its own project in a disposable, synthetic database (users c_<role>, see the checkpoint). Never point it
// at a customer database.
const [, , base, db] = process.argv, N = 6, M = 'ncollection.construction.';
if (!/^http:\/\/(127\.0\.0\.1|localhost)[:/]/.test(base)) throw new Error('local test servers only');
const jar = {};
async function rpc(role, model, method, args = [], kwargs = {}) {
    const res = await fetch(`${base}/web/dataset/call_kw/${model}/${method}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Cookie: jar[role] },
        body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model, method, args, kwargs } }),
    });
    const out = await res.json();
    if (out.error) throw new Error(out.error.data?.message || out.error.message);
    return out.result;
}
const roles = ['manager', 'surveyor', 'site_engineer', 'project_manager', 'approver', 'accountant', 'admin', 'procurement'];
for (const role of roles) {
    const res = await fetch(`${base}/web/session/authenticate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { db, login: `c_${role}`, password: `c_${role}` } }),
    });
    jar[role] = res.headers.getSetCookie().map((c) => c.split(';')[0]).join('; ');
    if (!(await res.json()).result?.uid) throw new Error(`cannot sign in as ${role}`);
}
const one = async (role, model, id, fields) => (await rpc(role, model, 'read', [[id], fields]))[0];
const make = async (role, model, vals) => (await rpc(role, model, 'create', [[vals]]))[0];
async function approve(model, id, by, stop = 0) {
    await rpc(by, model, 'action_submit', [[id]]);
    const used = new Set([by]);
    for (let left = 9; left > 0; left--) {
        if ((await one('admin', model, id, ['state'])).state !== 'submitted') return;
        let done = false;
        for (const role of ['project_manager', 'approver', 'accountant', 'manager', 'admin', 'site_engineer']) {
            if (used.has(role)) continue;
            if (stop && used.size - 1 === stop) return role;
            try { await rpc(role, model, 'action_approve', [[id]]); used.add(role); done = true; break; } catch (e) { if (!/waiting for|not allowed/i.test(e.message)) throw e; }
        }
        if (!done) throw new Error(`nobody can approve ${model} ${id}`);
    }
}
async function together(calls) {
    const all = await Promise.allSettled(calls.map((call) => call()));
    return { ok: all.filter((r) => r.status === 'fulfilled').length, refused: [...new Set(all.filter((r) => r.status === 'rejected').map((r) => r.reason.message.slice(0, 110)))] };
}
let failed = 0;
function check(name, got, want, note) {
    const good = JSON.stringify(got) === JSON.stringify(want);
    failed += !good;
    console.log(`${good ? 'PASS' : 'FAIL'}  ${name}\n      expected ${JSON.stringify(want)}, got ${JSON.stringify(got)}${note ? `\n      refused with: ${note}` : ''}`);
}

const users = (await rpc('admin', 'res.users', 'search', [[['login', 'like', 'c_%']]]));
const party = async (name) => (await rpc('surveyor', 'res.partner', 'search', [[['name', '=', name]]], { limit: 1 }))[0];
const owner = await party('Marina Development Co'), sub = await party('Skyline Subcontracting');
const project = await make('manager', 'project.project', { name: `Race ${Date.now()}`, is_construction: true, nc_member_ids: [[6, 0, users]], date_start: '2026-01-01', date: '2026-12-31' });
const unit = (await rpc('surveyor', 'uom.uom', 'search', [[['name', '=', 'Units']]]))[0];
async function contract(direction, partner, price, source, parent) {
    const id = await make('surveyor', `${M}contract`, { title: `Race ${direction}`, direction, project_id: project, partner_id: partner, date: '2026-01-01', tax_ids: [[5]], ...(parent ? { owner_contract_id: parent } : {}) });
    await make('surveyor', `${M}boq`, { contract_id: id, name: 'BOQ', line_ids: [[0, 0, { code: 'A', name: 'Work', uom_id: unit, quantity: 100, manual_price: price, ...(source ? { source_item_id: source } : {}) }]] });
    return id;
}
const item = async (id) => (await rpc('surveyor', `${M}boq.item`, 'search', [[['contract_id', '=', id]]]))[0];
const main = await contract('owner', owner, 10);
await approve(`${M}contract`, main, 'surveyor');
const work = await item(main);
const certificate = (id, line, quantity) => make('surveyor', `${M}certificate`, { contract_id: id, date: '2026-03-31', line_ids: [[0, 0, { item_id: line, quantity }]] });

// 1. one measurement of 60, six certificates of 40 waiting for the last signature: only one fits
const seen = await make('site_engineer', `${M}measurement`, { contract_id: main, date: '2026-03-01', line_ids: [[0, 0, { item_id: work, quantity: 60 }]] });
await approve(`${M}measurement`, seen, 'site_engineer');
const waiting = [];
for (let i = 0; i < N; i++) { const id = await certificate(main, work, 40); await approve(`${M}certificate`, id, 'surveyor', 1); waiting.push(id); }
let r = await together(waiting.map((id) => () => rpc('approver', `${M}certificate`, 'action_approve', [[id]])));
let state = await one('surveyor', `${M}boq.item`, work, ['certified_qty']);
check(`${N} certificates of 40 approved at once, 60 accepted`, [r.ok, state.certified_qty], [1, 40], r.refused.join(' | '));

// 2. the approved certificate invoiced six times at once
const won = (await rpc('surveyor', `${M}certificate`, 'search', [[['contract_id', '=', main], ['state', '=', 'approved']]]))[0];
r = await together(Array.from({ length: N }, () => () => rpc('accountant', `${M}certificate`, 'action_create_invoice', [[won]])));
const { name } = await one('surveyor', `${M}certificate`, won, ['name']);
check(`one certificate invoiced ${N} times at once`, await rpc('accountant', 'account.move', 'search_count', [[['invoice_origin', '=', name], ['move_type', '=', 'out_invoice']]]), 1, r.refused.join(' | '));

// 3. the same owner item given to two subcontractors, 100 each, at once
const first = await contract('subcontract', sub, 5, work, main), second = await contract('subcontract', sub, 6, work, main);
for (const id of [first, second]) await approve(`${M}contract`, id, 'surveyor', 1);
r = await together([first, second].map((id) => () => rpc('approver', `${M}contract`, 'action_approve', [[id]])));
check('two subcontracts of 100 for the same 100, at once', r.ok, 1, r.refused.join(' | '));
const live = (await rpc('surveyor', `${M}contract`, 'search', [[['id', 'in', [first, second]], ['state', '=', 'approved']]]))[0];

// 4. a subcontract certificate billed six times at once, its measurement taken by the subcontractor
const share = await item(live);
const done = await make('site_engineer', `${M}measurement`, { contract_id: main, subcontract_id: live, date: '2026-03-02', line_ids: [[0, 0, { item_id: work, quantity: 30 }]] });
await approve(`${M}measurement`, done, 'site_engineer');
const part = await certificate(live, share, 30);
await approve(`${M}certificate`, part, 'surveyor');
r = await together(Array.from({ length: N }, () => () => rpc('accountant', `${M}certificate`, 'action_create_invoice', [[part]])));
const bill = (await one('accountant', `${M}certificate`, part, ['move_id'])).move_id[0];
const label = (await one('surveyor', `${M}certificate`, part, ['name'])).name;
check(`one subcontract certificate billed ${N} times at once`, await rpc('accountant', 'account.move', 'search_count', [[['invoice_origin', '=', label], ['move_type', '=', 'in_invoice']]]), 1, r.refused.join(' | '));
await rpc('accountant', 'account.move', 'write', [[bill], { invoice_date: '2026-03-31', ref: label }]);
await rpc('accountant', 'account.move', 'action_post', [[bill]]);
const owed = (await one('accountant', 'account.move', bill, ['amount_residual'])).amount_residual;

// 5. two requests that together promise more than the bill, last signature at once
const asked = [];
for (const amount of [owed, owed * 0.6]) {
    const id = await make('procurement', `${M}payment.request`, { kind: 'subcontract', project_id: project, partner_id: sub, certificate_id: part, amount, purpose: 'Race' });
    asked.push(id);
}
r = await together(asked.map((id) => () => rpc('procurement', `${M}payment.request`, 'action_submit', [[id]])));
check('two requests for more than the bill, submitted at once', r.ok, 1, r.refused.join(' | '));

// 6. the approved request paid six times at once
const open = (await rpc('procurement', `${M}payment.request`, 'search', [[['id', 'in', asked], ['state', '=', 'submitted']]]))[0];
await rpc('manager', `${M}payment.request`, 'read', [[open], ['name']]);
for (const role of ['site_engineer', 'project_manager', 'accountant', 'manager']) await rpc(role, `${M}payment.request`, 'action_approve', [[open]]);
const { amount } = await one('accountant', `${M}payment.request`, open, ['amount']);
const bank = (await rpc('accountant', 'account.journal', 'search', [[['type', '=', 'bank']]]))[0];
const slips = [];
for (let i = 0; i < N; i++) slips.push(await make('accountant', `${M}pay.wizard`, { operation: 'request', request_id: open, amount, journal_id: bank, date: '2026-04-01' }));
r = await together(slips.map((id) => () => rpc('accountant', `${M}pay.wizard`, 'action_confirm', [[id]])));
const paid = await one('accountant', `${M}payment.request`, open, ['paid_amount', 'payment_ids']);
check(`one request paid ${N} times at once`, [r.ok, paid.paid_amount, paid.payment_ids.length], [1, amount, 1], r.refused.join(' | '));

// 7. one posted cost of 1000 shared twice, 700 each, last signature at once
const account = async (type) => (await rpc('accountant', 'account.account', 'search', [[['account_type', '=', type]]], { limit: 1 }))[0];
const misc = (await rpc('accountant', 'account.journal', 'search', [[['type', '=', 'general']]], { limit: 1 }))[0];
const entry = await make('accountant', 'account.move', { journal_id: misc, date: '2026-03-31', line_ids: [
    [0, 0, { name: 'Payroll', account_id: await account('expense'), debit: 1000 }],
    [0, 0, { name: 'Due', account_id: await account('liability_current'), credit: 1000 }]] });
await rpc('accountant', 'account.move', 'action_post', [[entry]]);
const cost = (await rpc('accountant', 'account.move.line', 'search', [[['move_id', '=', entry], ['debit', '>', 0]]]))[0];
const shares = [];
for (let i = 0; i < 2; i++) {
    const id = await make('accountant', `${M}allocation`, { source_line_id: cost, basis: 'Hours', date: '2026-03-31', line_ids: [[0, 0, { project_id: project, amount: 700 }]] });
    await rpc('accountant', `${M}allocation`, 'action_submit', [[id]]);
    shares.push(id);
}
r = await together(shares.map((id) => () => rpc('manager', `${M}allocation`, 'action_approve', [[id]])));
check('one cost of 1000 shared as 700 twice, at once', r.ok, 1, r.refused.join(' | '));
console.log(failed ? `${failed} FAILED` : 'all passed');
process.exit(failed ? 1 : 0);
