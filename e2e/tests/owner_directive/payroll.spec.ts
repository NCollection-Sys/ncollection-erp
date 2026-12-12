// Requirement 4: payroll by real clicks - loan with four-eyes approval, batch submit / approve / confirm and post,
// confidentiality for an ordinary employee; English LTR and Arabic RTL. Synthetic data only (database dev19pay).
import { test, expect, Page, Browser } from '@playwright/test';

const DB = process.env.NC_PAY_DB || 'dev19pay';
const SHOTS = process.env.NC_SHOTS || 'test-results/owner_directive/shots';
const PASSWORD = process.env.NC_ACCEPT_PASSWORD || 'Test-Accept-19!';

async function login(page: Page, login: string) {
  await page.goto(`/web/login?db=${DB}`);
  await page.locator('input[name="login"]').fill(login);
  await page.locator('input[name="password"]').fill(PASSWORD);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL(/\/(odoo|atlas)/);
}

async function rpc(page: Page, model: string, method: string, args: unknown[], kwargs = {}) {
  return page.evaluate(async ([model, method, args, kwargs]) => (await (await fetch('/web/dataset/call_kw', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model, method, args, kwargs } }) })).json()),
  [model, method, args, kwargs] as const);
}

async function as(browser: Browser, user: string, lang: string) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await login(page, user);
  const [uid] = (await rpc(page, 'res.users', 'search', [[['login', '=', user]]])).result;
  await rpc(page, 'res.users', 'write', [[uid], { lang }]);
  return { ctx, page };
}

async function clickButton(page: Page, name: string) {
  await page.locator(`.o_form_view button[name="${name}"]`).first().click();
  await page.waitForTimeout(1500);
}

for (const lang of ['en_US', 'ar_001']) {
  test(`payroll loan and batch, four eyes, posting: ${lang}`, async ({ browser }) => {
    const tag = lang === 'en_US' ? 'en' : 'ar';
    const officer = await as(browser, 'pay_officer', lang);
    const manager = await as(browser, 'pay_manager', lang);
    const manager2 = await as(browser, 'pay_manager2', lang);
    const p = officer.page;

    // --- loan: the officer creates and submits it by clicks
    const [emp] = (await rpc(p, 'hr.employee', 'search', [[['name', '=', 'Sample Employee One']]])).result;
    await p.goto('/odoo/action-ncollection_payroll.action_payroll_loan/new');
    await p.locator('.o_field_widget[name="employee_id"] input').click();
    await p.locator('.o_field_widget[name="employee_id"] input').pressSequentially('Sample Employee One', { delay: 30 });
    await p.locator('.o-autocomplete--dropdown-item', { hasText: 'Sample Employee One' }).first().click();
    await expect(p.locator('.o_field_widget[name="employee_id"] input')).toHaveValue('Sample Employee One');
    await p.locator('.o_field_widget[name="amount"] input').fill('1200');
    await p.locator('.o_field_widget[name="installment_count"] input').fill('2');
    if (lang === 'ar_001') {
      expect(await p.locator('.o_action_manager').evaluate((el) => getComputedStyle(el).direction)).toBe('rtl');
    }
    await clickButton(p, 'action_submit');
    await expect(p.locator('.o_statusbar_status button.o_arrow_button_current')).toBeVisible();
    const [loanId] = (await rpc(p, 'ncollection.payroll.loan', 'search', [[['employee_id', '=', emp]]], { order: 'id desc', limit: 1 })).result;
    let [loan] = (await rpc(p, 'ncollection.payroll.loan', 'read', [[loanId], ['state', 'name']])).result;
    expect(loan.state).toBe('submitted');
    // the officer has no Approve button, and the server refuses the call
    await expect(p.locator('.o_form_view button[name="action_approve"]')).toHaveCount(0);
    expect((await rpc(p, 'ncollection.payroll.loan', 'action_approve', [[loanId]])).error).toBeTruthy();
    await p.screenshot({ path: `${SHOTS}/payroll_loan_submitted_${tag}.png`, fullPage: true });

    // the manager approves by click; installments planned
    const m = manager.page;
    await m.goto(`/odoo/action-ncollection_payroll.action_payroll_loan/${loanId}`);
    await clickButton(m, 'action_approve');
    [loan] = (await rpc(m, 'ncollection.payroll.loan', 'read', [[loanId], ['state', 'line_ids', 'balance']])).result;
    expect(loan.state).toBe('approved');
    expect(loan.line_ids.length).toBe(2);
    await m.screenshot({ path: `${SHOTS}/payroll_loan_approved_${tag}.png`, fullPage: true });

    // --- batch for the month of the first installment (setup by RPC, the decisions by clicks)
    const today = new Date();
    const first = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), 1)).toISOString().slice(0, 10);
    const last = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() + 1, 0)).toISOString().slice(0, 10);
    const emps = (await rpc(m, 'hr.employee', 'search', [[['name', 'like', 'Sample Employee']]])).result;
    const run = (await rpc(m, 'hr.payslip.run', 'create', [{ name: `Acceptance ${tag} ${Date.now()}`, date_start: first,
      date_end: last }])).result;
    for (const e of emps) {
      const [ver] = (await rpc(m, 'hr.employee', 'read', [[e], ['version_id']])).result;
      const slip = await rpc(m, 'hr.payslip', 'create', [{ employee_id: e, contract_id: ver.version_id[0],
        date_from: first, date_to: last, payslip_run_id: run }]);
      expect(slip.error, JSON.stringify(slip.error)).toBeFalsy();
    }
    await m.goto(`/odoo/action-payroll.hr_payslip_run_action/${run}`);
    // confirmation is not offered before approval, and the server refuses it
    await expect(m.locator('.o_form_view button[name="action_nc_confirm_payslips"]')).toHaveCount(0);
    expect((await rpc(m, 'hr.payslip.run', 'action_nc_confirm_payslips', [[run]])).error).toBeTruthy();
    await clickButton(m, 'action_nc_submit');
    // the submitter cannot approve
    await clickButton(m, 'action_nc_approve');
    await expect(m.locator('.o_error_dialog')).toBeVisible();
    await m.screenshot({ path: `${SHOTS}/payroll_batch_self_approval_refused_${tag}.png`, fullPage: true });
    await m.keyboard.press('Escape');

    const m2 = manager2.page;
    await m2.goto(`/odoo/action-payroll.hr_payslip_run_action/${run}`);
    await clickButton(m2, 'action_nc_approve');
    await clickButton(m2, 'action_nc_confirm_payslips');
    await m2.waitForTimeout(1500);
    const slips = (await rpc(m2, 'hr.payslip', 'search_read', [[['payslip_run_id', '=', run]], ['state', 'move_id',
      'employee_id']])).result;
    expect(slips.length).toBe(2);
    for (const s of slips) {
      expect(s.state).toBe('done');
      const [mv] = (await rpc(m2, 'account.move', 'read', [[s.move_id[0]], ['state', 'line_ids']])).result;
      expect(mv.state).toBe('posted');
      const lines = (await rpc(m2, 'account.move.line', 'read', [mv.line_ids, ['debit', 'credit']])).result;
      const d = lines.reduce((a: number, l: any) => a + l.debit, 0), c = lines.reduce((a: number, l: any) => a + l.credit, 0);
      expect(Math.abs(d - c)).toBeLessThan(0.01);
    }
    const loanLine = (await rpc(m2, 'hr.payslip.line', 'search_read', [[['slip_id.payslip_run_id', '=', run],
      ['code', '=', 'LOAN']], ['total']])).result;
    expect(loanLine.map((l: any) => l.total)).toEqual([-600]);
    await m2.reload();
    await expect(m2.locator('.o_form_view')).toBeVisible();
    await m2.waitForTimeout(1000);
    await m2.screenshot({ path: `${SHOTS}/payroll_batch_posted_${tag}.png`, fullPage: true });
    await m2.goto('/odoo/action-ncollection_payroll.action_payroll_register');
    await expect(m2.locator('.o_pivot table').first()).toBeVisible();
    await m2.screenshot({ path: `${SHOTS}/payroll_register_${tag}.png`, fullPage: true });

    for (const s of [officer, manager, manager2]) await s.ctx.close();
  });
}

test('an ordinary employee sees no payroll and the server refuses every read', async ({ browser }) => {
  const { ctx, page } = await as(browser, 'pay_plain', 'en_US');
  await page.goto('/odoo');
  await expect(page.locator('.o_app[data-menu-xmlid="payroll.payroll_menu_root"]')).toHaveCount(0);
  for (const model of ['hr.payslip', 'hr.payslip.line', 'hr.payslip.run', 'ncollection.payroll.loan',
    'ncollection.payroll.parameter']) {
    const r = await rpc(page, model, 'search_read', [[], ['id']], { limit: 1 });
    expect(r.error, model).toBeTruthy();
  }
  const [ver] = (await rpc(page, 'hr.version', 'search', [[]], { limit: 1 })).result || [];
  if (ver) expect((await rpc(page, 'hr.version', 'read', [[ver], ['nc_housing_allowance']])).error).toBeTruthy();
  await page.screenshot({ path: `${SHOTS}/payroll_plain_employee.png`, fullPage: true });
  await ctx.close();
});
