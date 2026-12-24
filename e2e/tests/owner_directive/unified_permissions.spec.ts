// Requirement 1: ONE permission screen, as the Owner and as a restricted user, English LTR and Arabic RTL.
// Real clicks build a multi-application role and give it; the server (RPC as the restricted user) is the judge.
import { test, expect, Page, Browser } from '@playwright/test';

const DB = process.env.NC_DEV19_DB || 'dev19a';
const SHOTS = process.env.NC_SHOTS || 'test-results/owner_directive/shots';
const PASSWORD = process.env.NC_ACCEPT_PASSWORD || 'Test-Accept-19!';

async function login(page: Page, login: string) {
  await page.goto(`/web/login?db=${DB}`);
  await page.locator('input[name="login"]').click();
  await page.keyboard.type(login);
  await page.locator('input[name="password"]').click();
  await page.keyboard.type(PASSWORD);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL(/\/(odoo|atlas)/);
}

// JSON-RPC as the signed-in user: returns {result} or {error}
async function rpc(page: Page, model: string, method: string, args: unknown[], kwargs = {}) {
  return page.evaluate(async ([model, method, args, kwargs]) => (await (await fetch('/web/dataset/call_kw', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model, method, args, kwargs } }) })).json()),
  [model, method, args, kwargs] as const);
}

async function clerkPage(browser: Browser) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await login(page, 'acc_clerk');
  return { ctx, page };
}

for (const lang of ['en_US', 'ar_001']) {
  test(`unified permissions as Owner and restricted user: ${lang}`, async ({ page, browser }) => {
    const roleName = `Acceptance multi-app ${lang}`;
    await login(page, 'acc_owner');
    const [ownerId] = (await rpc(page, 'res.users', 'search', [[['login', '=', 'acc_owner']]])).result;
    const [clerkId] = (await rpc(page, 'res.users', 'search', [[['login', '=', 'acc_clerk']]])).result;
    const langSet = await rpc(page, 'res.users', 'write', [[ownerId], { lang }]);
    expect(langSet.error, JSON.stringify(langSet.error)).toBeFalsy();
    const [me] = (await rpc(page, 'res.users', 'read', [[ownerId], ['lang']])).result;
    expect(me.lang).toBe(lang);
    // previous run's role: take it from the clerk and delete it (setup, not under test)
    await rpc(page, 'res.users', 'nc_set_roles', [[clerkId], []]);
    const old = (await rpc(page, 'ncollection.role', 'search', [[['name', '=', roleName]]])).result;
    if (old.length) await rpc(page, 'ncollection.role', 'unlink', [old]);

    // the Owner is not a system administrator
    expect((await rpc(page, 'res.users', 'has_group', [[ownerId], 'base.group_system'])).result).toBe(false);

    // ONE screen: Roles & Permissions; the old separate profiles menu is gone
    await page.goto('/odoo/action-ncollection_core.action_role');
    await expect(page.locator('.o_list_view')).toBeVisible();
    if (lang === 'ar_001') {
      await page.reload();
      await expect(page.locator('.o_list_view')).toBeVisible();
      expect(await page.locator('.o_action_manager').evaluate((el) => getComputedStyle(el).direction)).toBe('rtl');
    }
    const menus = await page.locator('.o_main_navbar, .o_menu_sections').allInnerTexts();
    expect(menus.join(' ')).not.toMatch(/Module Permission Profiles|ملفات صلاحيات الوحدات/);
    await page.locator('button[name="action_nc_discover"]').click();
    await expect(page.locator('.o_notification')).toBeVisible();
    await page.screenshot({ path: `${SHOTS}/perm_${lang}_1_roles_list.png`, fullPage: true });

    // two applications, both discovered automatically
    const levels = (await rpc(page, 'ncollection.permission.profile', 'search_read',
      [[['discovered', '=', true]]], { fields: ['name', 'category_id', 'source_group_id'], context: { lang } })).result;
    const contacts = levels.find((l: any) => /Contact|جهة الاتصال|جهات الاتصال/.test(l.name)) || levels[0];
    const second = levels.find((l: any) => l.category_id[0] !== contacts.category_id[0] && /Sales|المبيعات/.test(l.category_id[1]))
      || levels.find((l: any) => l.category_id[0] !== contacts.category_id[0]);
    expect(second, 'a second application was discovered').toBeTruthy();

    // build the multi-application role with real clicks
    await page.locator('.o_list_button_add').click();
    await page.locator('div[name="name"] input').click();
    await page.keyboard.type(roleName);
    for (const level of [contacts, second]) {
      await page.locator('div[name="profile_ids"] .o_field_x2many_list_row_add a').click();
      const dialog = page.locator('.modal-dialog');
      await dialog.locator('.o_searchview_input').click();
      await page.keyboard.type(level.name);
      await page.keyboard.press('Enter');
      await dialog.locator('.o_data_row', { hasText: level.name }).first().locator('td[name="name"]').click();
      await expect(dialog).toBeHidden();
      await expect(page.locator('div[name="profile_ids"] .o_data_row', { hasText: level.name })).toBeVisible();
    }
    await page.screenshot({ path: `${SHOTS}/perm_${lang}_2_role_form.png`, fullPage: true });
    await page.locator('.o_form_button_save').click();
    await expect(page.locator('.o_form_button_save')).toBeHidden();
    const [role] = (await rpc(page, 'ncollection.role', 'search_read', [[['name', '=', roleName]]],
      { fields: ['profile_ids', 'grants_administration', 'kind'] })).result;
    expect(role.profile_ids.sort()).toEqual([contacts.id, second.id].sort());
    expect(role.grants_administration).toBe(false);

    // the restricted user before: the server refuses the write
    const clerk = await clerkPage(browser);
    const probe = await rpc(clerk.page, 'res.partner', 'create', [{ name: `perm probe ${lang}` }]);
    expect(probe.error, 'restricted user cannot create a contact').toBeTruthy();
    const roleWrite = await rpc(clerk.page, 'ncollection.role', 'create', [{ name: 'self-made' }]);
    expect(roleWrite.error, 'restricted user cannot make a role').toBeTruthy();
    const selfGrant = await rpc(clerk.page, 'res.users', 'nc_set_roles', [[clerkId], [role.id]]);
    expect(selfGrant.error, 'restricted user cannot give himself a role').toBeTruthy();
    await clerk.page.goto('/odoo/action-ncollection_core.action_role');
    await expect(clerk.page.locator('.o_list_view .o_data_row')).toHaveCount(0);
    await clerk.page.screenshot({ path: `${SHOTS}/perm_${lang}_3_clerk_denied.png`, fullPage: true });

    // give it through the Users screen (real clicks)
    await page.goto(`/odoo/action-ncollection_core.action_workspace_users/${clerkId}`);
    await page.locator('button[name="action_nc_open_roles"]').click();
    const dlg = page.locator('.modal-dialog');
    await dlg.locator('div[name="role_ids"] input').click();
    await page.keyboard.type(roleName);
    await page.locator('.o-autocomplete--dropdown-menu .dropdown-item', { hasText: roleName }).first().click();
    await expect(dlg.locator('div[name="role_ids"] .o_tag', { hasText: roleName })).toBeVisible();
    await page.screenshot({ path: `${SHOTS}/perm_${lang}_4a_change_roles.png`, fullPage: true });
    await dlg.locator('button[name="action_apply"]').click();
    await expect(dlg).toBeHidden();
    await expect(page.locator('div[name="nc_role_ids"] .o_tag', { hasText: roleName })).toBeVisible();
    await page.screenshot({ path: `${SHOTS}/perm_${lang}_4_user_roles.png`, fullPage: true });

    // the restricted user after: the server now allows it, still no administration
    const granted = await rpc(clerk.page, 'res.partner', 'create', [{ name: `perm probe ${lang}` }]);
    expect(granted.error, JSON.stringify(granted.error)).toBeFalsy();
    expect((await rpc(clerk.page, 'res.users', 'has_group', [[clerkId], 'base.group_system'])).result).toBe(false);
    expect((await rpc(clerk.page, 'res.users', 'has_group', [[clerkId], 'ncollection_core.group_tenant_admin'])).result).toBe(false);

    // revoke through the same screen: the server refuses again
    await page.locator('button[name="action_nc_open_roles"]').click();
    await dlg.locator('div[name="role_ids"] .o_tag', { hasText: roleName }).locator('.o_delete').click();
    await dlg.locator('button[name="action_apply"]').click();
    await expect(dlg).toBeHidden();
    await expect(page.locator('div[name="nc_role_ids"] .o_tag', { hasText: roleName })).toHaveCount(0);
    const revoked = await rpc(clerk.page, 'res.partner', 'create', [{ name: `perm probe 2 ${lang}` }]);
    expect(revoked.error, 'revoked: refused again').toBeTruthy();
    await clerk.ctx.close();
    await rpc(page, 'res.users', 'write', [[ownerId], { lang: 'en_US' }]);
  });
}
