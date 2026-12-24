// Payroll as its own application: launcher tile, every top menu, payslips, batches, settings, the posted journal
// entry, the employee link and Roles & Permissions. English LTR and Arabic RTL. Synthetic data (database dev19pay).
import { test, expect, Page } from '@playwright/test';

const DB = process.env.NC_PAY_DB || 'dev19pay';
const SHOTS = process.env.NC_SHOTS || 'test-results/owner_directive/shots';

async function rpc(page: Page, model: string, method: string, args: unknown[], kwargs = {}) {
  return page.evaluate(async ([model, method, args, kwargs]) => (await (await fetch('/web/dataset/call_kw', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model, method, args, kwargs } }) })).json()),
  [model, method, args, kwargs] as const);
}

async function settle(page: Page) {
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(2500);
}

for (const lang of ['en_US', 'ar_001']) {
  test(`payroll application tour: ${lang}`, async ({ page }) => {
    test.setTimeout(240_000);
    const tag = lang === 'en_US' ? 'en' : 'ar';
    const shot = (name: string) => page.screenshot({ path: `${SHOTS}/payroll_app_${name}_${tag}.png`, fullPage: true });
    await page.goto(`/web/login?db=${DB}`);
    await page.locator('input[name="login"]').fill(process.env.NC_ADMIN_LOGIN || 'admin');
    await page.locator('input[name="password"]').fill(process.env.NC_ADMIN_PASSWORD || 'admin');
    await page.locator('button[type="submit"]').first().click();
    await page.waitForURL(/\/(odoo|atlas)/);
    await rpc(page, 'res.users', 'write', [[2], { lang }]);
    // dev database only: show full accounting features to admin so Odoo shows the Journal Items of the salary entry
    // (a tenant Owner cannot read ir.model.data - least privilege - and already has the accounting features)
    const imd = await rpc(page, 'ir.model.data', 'search_read', [[['module', '=', 'account'], ['name', '=', 'group_account_user']]], { fields: ['res_id'] });
    if (imd.result?.length) await rpc(page, 'res.users', 'write', [[2], { group_ids: [[4, imd.result[0].res_id]] }]);

    // 1. the launcher: Payroll is a tile of its own
    await page.goto('/odoo');
    await settle(page);
    const tile = page.getByRole('button', { name: lang === 'en_US' ? 'Payroll' : 'الرواتب' }).first();
    await expect(tile).toBeVisible();
    await shot('01_launcher');

    // 2. open it by click; every top menu opened and photographed
    await tile.click();
    await settle(page);
    await shot('02_home');
    const sections = page.locator('.o_menu_sections > .dropdown > button, .o_menu_sections > button, .o_menu_sections > a');
    const n = await sections.count();
    const names: string[] = [];
    for (let i = 0; i < n; i++) {
      const s = sections.nth(i);
      names.push((await s.innerText()).trim());
      await s.click({ force: true });
      await page.waitForTimeout(800);
      await shot(`03_menu_${i + 1}`);
      await page.keyboard.press('Escape');
    }
    console.log(`[${tag}] payroll menus: ${names.join(' | ')}`);
    expect(n).toBeGreaterThan(1);

    // 3. payslips, a confirmed payslip with its lines, its journal entry
    await page.goto('/odoo/action-payroll.hr_payslip_action');
    await settle(page);
    await shot('04_payslips');
    const [slip] = (await rpc(page, 'hr.payslip', 'search_read', [[['state', '=', 'done']]], { fields: ['id', 'move_id'], limit: 1 })).result;
    expect(slip).toBeTruthy();
    await page.goto(`/odoo/action-payroll.hr_payslip_action/${slip.id}`);
    await page.locator('.o_form_view').waitFor();
    await settle(page);
    await shot('05_payslip_done');
    await page.goto(`/odoo/action-account.action_move_journal_line/${slip.move_id[0]}`);
    await page.locator('.o_form_view').waitFor();
    await settle(page);
    await shot('06_journal_entry');
    await page.reload();
    await page.locator('.o_form_view').waitFor();
    await settle(page);
    await shot('06b_journal_items');

    // 4. batches: list and an approved/closed batch
    await page.goto('/odoo/action-payroll.hr_payslip_run_action');
    await settle(page);
    await shot('07_batches');
    const [run] = (await rpc(page, 'hr.payslip.run', 'search', [[]], { order: 'id desc', limit: 1 })).result;
    await page.goto(`/odoo/action-payroll.hr_payslip_run_action/${run}`);
    await page.locator('.o_form_view').waitFor();
    await settle(page);
    await shot('08_batch');

    // 5. settings, register, loans, parameters
    await page.goto('/odoo/action-payroll.payroll_configuration_action');
    await settle(page);
    await shot('09_settings');
    for (const [act, name] of [['ncollection_payroll.action_payroll_loan', '10_loans'],
      ['ncollection_payroll.action_payroll_parameter', '11_parameters'],
      ['ncollection_payroll.action_payroll_register', '12_register']]) {
      await page.goto(`/odoo/action-${act}`);
      await settle(page);
      await shot(name);
    }

    // 6. the same employee record (Employees app), and Roles & Permissions
    const [emp] = (await rpc(page, 'hr.employee', 'search', [[['name', '=', 'Sample Employee One']]])).result;
    await page.goto(`/odoo/employees/${emp}`);
    await page.locator('.o_form_view').waitFor();
    await settle(page);
    await shot('13_employee');
    // Roles & Permissions: Payroll levels were discovered automatically and are offered when building a role
    const ids = (await rpc(page, 'ncollection.permission.profile', 'search',
      [[['discovered', '=', true], ['name', 'ilike', 'Payroll']]], { context: { lang: 'en_US' } })).result;
    const levels = (await rpc(page, 'ncollection.permission.profile', 'read', [ids, ['name']], { context: { lang } })).result;
    console.log(`[${tag}] payroll levels: ${levels.map((l: { name: string }) => l.name).join(' | ')}`);
    expect(levels.length).toBe(2);
    await page.goto('/odoo/action-ncollection_core.action_role/new');
    await page.locator('.o_form_view').waitFor();
    await page.locator('div[name="profile_ids"] .o_field_x2many_list_row_add a').click();
    const dialog = page.locator('.modal-dialog');
    await dialog.locator('.o_searchview_input').click();
    await page.keyboard.type(levels[0].name.split(':')[0]);
    await page.keyboard.press('Enter');
    await settle(page);
    // The search may also match other roles that mention Payroll: both discovered levels must be offered.
    for (const level of levels) {
      await expect(dialog.locator('.o_data_row', { hasText: level.name }).first()).toBeVisible();
    }
    await shot('14_roles');
    if (lang === 'ar_001') {
      expect(await page.locator('.o_action_manager').evaluate((el) => getComputedStyle(el).direction)).toBe('rtl');
    }
  });
}
