// Requirement 2: duplicated invoice lines must never disappear. REAL mouse clicks (page.mouse via locator.click),
// no dispatched events. Runs for customer invoices and vendor bills, English LTR and Arabic RTL.
import { test, expect, Page } from '@playwright/test';

const DB = process.env.NC_DEV19_DB || 'dev19a';
const SHOTS = process.env.NC_SHOTS || 'test-results/owner_directive/shots';

async function login(page: Page) {
  await page.goto(`/web/login?db=${DB}`);
  await page.locator('input[name="login"]').click();
  await page.keyboard.type(process.env.NC_DEV19_LOGIN || 'admin');
  await page.locator('input[name="password"]').click();
  await page.keyboard.type(process.env.NC_DEV19_PASSWORD || 'admin');
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL(/\/(odoo|atlas)/);
}

const lines = (page: Page) => page.locator('div[name="invoice_line_ids"] .o_data_row');

async function addProductLine(page: Page, product: string) {
  await page.locator('div[name="invoice_line_ids"] .o_field_x2many_list_row_add a').first().click();
  const input = page.locator('div[name="invoice_line_ids"] .o_data_row.o_selected_row [name="product_id"] input');
  await expect(input).toBeFocused();
  await input.pressSequentially(product, { delay: 30 });
  await page.locator('.o-autocomplete--dropdown-menu .dropdown-item', { hasText: product }).first().click();
  await expect(page.locator('div[name="invoice_line_ids"] .o_data_row', { hasText: product }).first()).toBeVisible();
  await expect(page.locator('div[name="invoice_line_ids"] .o_data_row.o_selected_row [name="price_unit"] input')).not.toHaveValue('0.00');
}

async function rowValues(page: Page) {
  // leave edit mode first (click the tab header) so every row renders its values as text
  await page.locator('.o_notebook .nav-link', { hasText: /Invoice Lines|Bill|بنود|الفاتورة/ }).first().click();
  return lines(page).evaluateAll((rows) => rows.map((r) => {
    const cell = (n: string) => r.querySelector('td[name="' + n + '"]') as HTMLElement;
    const val = (n: string) => { const c = cell(n); const i = c?.querySelector('input') as HTMLInputElement; return (i ? i.value : c?.innerText || '').trim(); };
    return { product: val('product_id'), qty: val('quantity'), price: val('price_unit') };
  }));
}

for (const lang of ['en_US', 'ar_001']) {
  for (const [kind, action] of [['invoice', 'account.action_move_out_invoice_type'], ['bill', 'account.action_move_in_invoice_type']]) {
    test(`copy lines survive clicks, save and reload: ${kind} ${lang}`, async ({ page, browser }) => {
      await login(page);
      await page.goto(`/odoo/action-${action}/new${lang === 'ar_001' ? '' : ''}`);
      // the signed-in user's own language, set for BOTH runs (a previous Arabic run must not leak into an English one)
      await page.evaluate(async (lang) => {
        const post = async (url: string, params: any) => (await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params }) })).json()).result;
        const { uid } = await post('/web/session/get_session_info', {});
        await post('/web/dataset/call_kw', { model: 'res.users', method: 'write', args: [[uid], { lang }], kwargs: {} });
      }, lang);
      await page.reload();
      // setup by RPC (not under test): a draft document with two product lines. DETERMINISTIC: the partner and the two
      // products are found or created here, so the spec does not depend on one database's seed data; any RPC error
      // fails the setup loudly instead of producing an empty document.
      const moveId = await page.evaluate(async (moveType) => {
        const call = async (model: string, method: string, args: any[], kwargs: any = {}) => {
          const out = await (await fetch('/web/dataset/call_kw', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model, method, args, kwargs } }) })).json();
          if (out.error) throw new Error(model + '.' + method + ': ' + JSON.stringify(out.error.data?.message || out.error));
          return out.result;
        };
        const findOrCreate = async (model: string, name: string, vals: any) => (await call(model, 'search', [[['name', '=', name]]], { limit: 1 }))[0]
          || call(model, 'create', [{ name, ...vals }]);
        const partner = await findOrCreate('res.partner', 'Test Customer LLC', { is_company: true });
        for (const [name, price] of [['Widget A', 120], ['Widget B', 80]] as [string, number][]) {
          await findOrCreate('product.product', name, { list_price: price, standard_price: price / 2, type: 'consu' });
        }
        const prods = await call('product.product', 'search_read', [[['name', 'in', ['Widget A', 'Widget B']]]], { fields: ['name'], order: 'name' });
        if (prods.length !== 2) throw new Error('setup: expected Widget A and Widget B, got ' + JSON.stringify(prods));
        return await call('account.move', 'create', [{ move_type: moveType, partner_id: partner, invoice_date: '2026-12-11',
          invoice_line_ids: prods.map((p: any) => [0, 0, { product_id: p.id, quantity: 1 }]) }]);
      }, kind === 'invoice' ? 'out_invoice' : 'in_invoice');
      await page.goto(`/odoo/action-${action}/${moveId}`);
      await expect(lines(page)).toHaveCount(2);

      // ten copies of the first line, with real clicks (select the line, press its Copy button)
      for (let i = 1; i <= 10; i++) {
        await lines(page).first().locator('td[name="quantity"]').click();
        await expect(lines(page).first()).toHaveClass(/o_selected_row/);
        await lines(page).first().locator('.o_nc_dup_line').click();
        await expect(lines(page), `after copy ${i}`).toHaveCount(2 + i);
      }
      // the owner's report: click a copy, then another line -> copies vanished one by one. Click EVERY row in turn.
      for (let pass = 0; pass < 2; pass++) {
        for (let j = 0; j < 12; j++) {
          await lines(page).nth(j).locator('td[name="product_id"]').click();
          await expect(lines(page), `pass ${pass}, after clicking row ${j}`).toHaveCount(12);
        }
      }
      const dump = await page.evaluate(() => { const root = (window as any).odoo.__WOWL_DEBUG__.root; let list: any; const seen = new Set();
        const walk = (n: any) => { if (!n || seen.has(n) || list) return; seen.add(n); const l = n.component?.props?.list; if (l && l.resModel === 'account.move.line') { list = l; return; } for (const c of Object.values(n.children || {})) walk(c); };
        walk(root.__owl__); return list.records.map((r: any, i: number) => ({ i, edit: r.isInEdition, dirty: r.dirty, valid: r._checkValidity(), inval: [...r._invalidFields], p: r.data.product_id?.display_name })).filter((x: any) => x.edit || !x.valid); });
      console.log('STATE', JSON.stringify(dump));
      // edit one copy independently
      await lines(page).nth(1).locator('td[name="quantity"]').click();
      const q = page.locator('div[name="invoice_line_ids"] .o_data_row.o_selected_row [name="quantity"] input');
      await q.fill('');
      await q.click();
      await page.keyboard.type('7');
      await lines(page).last().locator('td[name="product_id"]').click();
      await expect(lines(page)).toHaveCount(12);
      // delete one copy only
      await lines(page).nth(2).hover();
      await lines(page).nth(2).locator('.o_list_record_remove button, .o_list_record_remove').first().click();
      await expect(lines(page)).toHaveCount(11);
      const before = await rowValues(page);
      expect(before.filter((r) => r.product?.includes('Widget A')).length).toBe(10);
      expect(before.filter((r) => r.qty?.startsWith('7')).length).toBe(1);
      await page.screenshot({ path: `${SHOTS}/copy_${kind}_${lang}_before_save.png`, fullPage: true });

      await page.locator('.o_form_button_save').click();
      await expect(page.locator('.o_form_button_save')).toBeHidden();
      const saved = await page.evaluate(async (id) => (await (await fetch("/web/dataset/call_kw", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: { model: "account.move.line", method: "search_count", args: [[["move_id", "=", id], ["display_type", "=", "product"]]], kwargs: {} } }) })).json()).result, moveId);
      expect(saved, "product lines stored in the database").toBe(11);
      // stored values, read back from the server, in line order
      const stored = await page.evaluate(async (id) => (await (await fetch('/web/dataset/call_kw', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model: 'account.move.line', method: 'search_read', args: [[['move_id', '=', id], ['display_type', '=', 'product']]], kwargs: { fields: ['product_id', 'quantity'], order: 'sequence, id' } } }) })).json()).result, moveId);
      expect(stored.map((l: any) => [l.product_id[1], l.quantity])).toEqual(before.map((r) => [r.product, parseFloat(r.qty.replace(/[^0-9.]/g, ''))]));
      // reopen in a FRESH browser (new session, new connections)
      await page.close();
      const ctx = await browser.newContext({ baseURL: process.env.NC_DEV19_URL || 'http://localhost:8279', viewport: { width: 1440, height: 900 } });
      page = await ctx.newPage();
      await login(page);
      await page.goto('/odoo/action-' + action + '/' + moveId);
      await expect(page.locator(".o_form_view div[name=invoice_line_ids]")).toBeVisible({ timeout: 180_000 });
      await expect(lines(page)).toHaveCount(11);
      const after = await rowValues(page);
      expect(after).toEqual(before);
      await page.screenshot({ path: `${SHOTS}/copy_${kind}_${lang}_after_reload.png`, fullPage: true });

      if (lang === 'ar_001') {
        const dir = await page.evaluate(() => getComputedStyle(document.querySelector('.o_form_view') as Element).direction);
        await page.evaluate(async () => {
          await fetch('/web/dataset/call_kw/res.users/write', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model: 'res.users', method: 'write', args: [[2], { lang: 'en_US' }], kwargs: {} } }) });
        });
        expect(dir, 'Arabic renders right-to-left').toBe('rtl');
      }
    });
  }
}
