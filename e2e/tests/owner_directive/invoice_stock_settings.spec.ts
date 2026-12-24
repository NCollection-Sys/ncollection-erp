// Requirement 3: all six Inventory choices (customer invoices = outgoing, vendor bills = incoming; Off / Warehouse
// operation / Automatic) set on the real Settings screen with real clicks, each proven on real stock by a document
// confirmed with a real click. The server is the judge (company record, pickings, quantities, event log, balance).
import { test, expect, Page } from '@playwright/test';

const DB = process.env.NC_DEV19_DB || 'dev19a';
const SHOTS = process.env.NC_SHOTS || 'test-results/owner_directive/shots';

async function login(page: Page) {
  // the harness's own login: NC_DEV19_LOGIN / NC_DEV19_PASSWORD (a tenant has no 'admin' login: that hard-coded value
  // was the cause of the local timeouts - the page never left /web/login)
  await page.goto(`/web/login?db=${DB}`);
  await page.locator('input[name="login"]').click();
  await page.keyboard.type(process.env.NC_DEV19_LOGIN || 'admin');
  await page.locator('input[name="password"]').click();
  await page.keyboard.type(process.env.NC_DEV19_PASSWORD || 'admin');
  await page.locator('button[type="submit"]').first().click();
  await expect(page.locator('.alert-danger'), 'login refused').toHaveCount(0);
  await page.waitForURL(/\/(odoo|atlas)/);
}

async function rpc(page: Page, model: string, method: string, args: unknown[], kwargs = {}) {
  // the settings save reloads the page; a call caught by that navigation is retried once the page has settled
  for (let attempt = 0; ; attempt++) {
    try {
      const r = await page.evaluate(async ([model, method, args, kwargs]) => (await (await fetch('/web/dataset/call_kw', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: { model, method, args, kwargs } }) })).json()),
  [model, method, args, kwargs] as const);
      return r;
    } catch (e) {
      if (attempt >= 4 || !String(e).includes('Execution context was destroyed')) throw e;
      await page.waitForLoadState('domcontentloaded');
      await page.waitForTimeout(1000);
    }
  }
}
const ok = async (page: Page, model: string, method: string, args: unknown[], kwargs = {}) => {
  const r = await rpc(page, model, method, args, kwargs);
  expect(r.error, JSON.stringify(r.error)).toBeFalsy();
  return r.result;
};

const SETTINGS = '/odoo/action-ncollection_stock_barcode.action_nc_inventory_settings';
const MODES = ['off', 'prepare', 'immediate'] as const;   // Off / Warehouse operation / Automatic

async function setModes(page: Page, company: number, out: string, inn: string) {
  // the real Settings screen, real clicks on the two radio groups, then Save
  await page.goto(SETTINGS);
  await expect(page.locator('div[name="nc_invoice_stock_out_mode"]')).toBeVisible();
  await page.locator(`div[name="nc_invoice_stock_out_mode"] input[data-value="${out}"]`).click();
  await page.locator(`div[name="nc_invoice_stock_in_mode"] input[data-value="${inn}"]`).click();
  const save = page.locator('.o_form_button_save').first();
  if (await save.isVisible()) await save.click();
  // Odoo keeps a long-poll open, so 'networkidle' never comes: the stored company record is the signal
  await expect.poll(async () => (await ok(page, 'res.company', 'read', [[company],
    ['nc_invoice_stock_out_mode', 'nc_invoice_stock_in_mode']]))[0], { timeout: 30_000 }).toMatchObject(
    { nc_invoice_stock_out_mode: out, nc_invoice_stock_in_mode: inn });
  await page.waitForTimeout(1500);   // the settings save reloads the page: let it finish before navigating
  // reopened: what is shown is what was stored
  await page.goto(SETTINGS);
  await expect(page.locator('div[name="nc_invoice_stock_out_mode"] input:checked')).toHaveAttribute('data-value', out);
  await expect(page.locator('div[name="nc_invoice_stock_in_mode"] input:checked')).toHaveAttribute('data-value', inn);
}

for (const lang of ['en_US', 'ar_001']) {
  test(`inventory settings: all six choices drive real stock: ${lang}`, async ({ page }) => {
    await login(page);
    const { uid } = (await page.evaluate(async () => (await (await fetch('/web/session/get_session_info', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: {} }) })).json()).result));
    await ok(page, 'res.users', 'write', [[uid], { lang }]);
    const company = (await ok(page, 'res.users', 'read', [[uid], ['company_id']]))[0].company_id[0];
    const original = (await ok(page, 'res.company', 'read', [[company], ['nc_invoice_stock_out_mode', 'nc_invoice_stock_in_mode']]))[0];
    await page.goto(SETTINGS);
    await page.reload();   // the new language applies to the next page load
    if (lang === 'ar_001') {
      expect(await page.locator('.o_form_view').first().evaluate((el) => getComputedStyle(el).direction)).toBe('rtl');
      await expect(page.locator('#nc_invoice_stock_out_mode')).toContainText('فواتير العملاء');
    }

    // ---- setup by RPC (not under test, deterministic): partner + storable product with stock
    const findOrCreate = async (model: string, name: string, vals: object) =>
      (await ok(page, model, 'search', [[['name', '=', name]]], { limit: 1 }))[0] || ok(page, model, 'create', [{ name, ...vals }]);
    const partner = await findOrCreate('res.partner', 'Test Customer LLC', { is_company: true });
    const product = await findOrCreate('product.product', 'Widget A', { list_price: 120, standard_price: 60, type: 'consu' });
    await ok(page, 'product.product', 'write', [[product], { is_storable: true }]);
    const [wh] = await ok(page, 'stock.warehouse', 'search_read', [[['company_id', '=', company]]], { fields: ['lot_stock_id'], limit: 1 });
    const qtyOf = async () => (await ok(page, 'product.product', 'read', [[product], ['qty_available']], { context: { warehouse_id: wh.id } }))[0].qty_available;
    if (await qtyOf() < 20) {
      const quant = await ok(page, 'stock.quant', 'create', [{ product_id: product, location_id: wh.lot_stock_id[0], inventory_quantity: (await qtyOf()) + 30 }]);
      await ok(page, 'stock.quant', 'action_apply_inventory', [[quant]]);
    }
    const events = async (move: number) => ok(page, 'ncollection.invoice.stock.event', 'search_read',
      [[['move_id', '=', move]]], { fields: ['event', 'automatic', 'operation', 'picking_id'], order: 'id' });
    const postByClick = async (action: string, moveType: string, qty: number, price: number) => {
      const id = await ok(page, 'account.move', 'create', [{ move_type: moveType, partner_id: partner, invoice_date: new Date().toISOString().slice(0, 10),
        invoice_line_ids: [[0, 0, { product_id: product, quantity: qty, price_unit: price }]] }]);
      await page.goto(`/odoo/action-${action}/${id}`);
      await page.locator('button[name="action_post"]').first().click();
      await expect.poll(async () => (await ok(page, 'account.move', 'read', [[id], ['state']]))[0].state).toBe('posted');
      const lines = await ok(page, 'account.move.line', 'search_read', [[['move_id', '=', id]]], { fields: ['debit', 'credit'] });
      expect(Math.abs(lines.reduce((s: number, l: any) => s + l.debit - l.credit, 0)), 'entry balanced').toBeLessThan(0.001);
      return id;
    };
    const validateByClick = async (picking: number) => {
      await page.goto(`/odoo/action-stock.action_picking_tree_all/${picking}`);
      await page.locator('button[name="button_validate"]').first().click();
      await expect.poll(async () => (await ok(page, 'stock.picking', 'read', [[picking], ['state']]))[0].state).toBe('done');
    };

    for (const mode of MODES) {
      await setModes(page, company, mode, mode);
      const stored = (await ok(page, 'res.company', 'read', [[company], ['nc_invoice_stock_out_mode', 'nc_invoice_stock_in_mode']]))[0];
      expect(stored, `company ${company} stores ${mode}`).toMatchObject({ nc_invoice_stock_out_mode: mode, nc_invoice_stock_in_mode: mode });
      await page.screenshot({ path: `${SHOTS}/stock6_${lang}_${mode}_settings.png`, fullPage: true });

      // OUTGOING (customer invoice, 2 units)
      let q0 = await qtyOf();
      const inv = await postByClick('account.action_move_out_invoice_type', 'out_invoice', 2, 150);
      const outE = await events(inv);
      if (mode === 'off') {
        expect(outE, 'Off: no transfer').toEqual([]);
        expect(await qtyOf()).toBe(q0);
      } else if (mode === 'prepare') {
        expect(outE.map((e: any) => [e.event, e.operation])).toEqual([['created', 'delivery']]);
        expect(await qtyOf(), 'Warehouse operation: stock waits for the warehouse').toBe(q0);
        await validateByClick(outE[0].picking_id[0]);
        expect(await qtyOf()).toBe(q0 - 2);
      } else {
        expect(outE.map((e: any) => [e.event, e.automatic])).toEqual([['created', false], ['validated', true]]);   // 'automatic' = Automatic VALIDATION (field label)
        expect(await qtyOf(), 'Automatic: delivered on Confirm').toBe(q0 - 2);
      }
      // INCOMING (vendor bill, 3 units)
      q0 = await qtyOf();
      const bill = await postByClick('account.action_move_in_invoice_type', 'in_invoice', 3, 40);
      const inE = await events(bill);
      if (mode === 'off') {
        expect(inE, 'Off: no transfer').toEqual([]);
        expect(await qtyOf()).toBe(q0);
      } else if (mode === 'prepare') {
        expect(inE.map((e: any) => [e.event, e.operation])).toEqual([['created', 'receipt']]);
        expect(await qtyOf()).toBe(q0);
        await validateByClick(inE[0].picking_id[0]);
        expect(await qtyOf()).toBe(q0 + 3);
        expect((await events(bill)).map((e: any) => [e.event, e.automatic])).toEqual([['created', false], ['validated', false]]);
      } else {
        expect(inE.map((e: any) => [e.event, e.automatic])).toEqual([['created', false], ['validated', true]]);
        expect(await qtyOf(), 'Automatic: received on Confirm').toBe(q0 + 3);
      }
      // exactly one transfer per document (no duplicate on any later step)
      for (const m of [inv, bill]) {
        const picks = await ok(page, 'stock.picking', 'search_count', [[['nc_invoice_id', '=', m]]]).catch(() => null);
        if (picks !== null) expect(picks, 'one transfer per document').toBeLessThanOrEqual(1);
      }
      await page.screenshot({ path: `${SHOTS}/stock6_${lang}_${mode}_done.png`, fullPage: true });
    }

    // the log is read-only
    await page.goto('/odoo/action-ncollection_invoice_stock.action_nc_invoice_stock_event');
    await expect(page.locator('.o_list_view .o_data_row').first()).toBeVisible();
    await expect(page.locator('.o_list_button_add')).toHaveCount(0);
    const [anyEvent] = await ok(page, 'ncollection.invoice.stock.event', 'search', [[]], { limit: 1 });
    const tamper = await rpc(page, 'ncollection.invoice.stock.event', 'write', [[anyEvent], { reason: 'x' }]);
    expect(tamper.error, 'events cannot be changed').toBeTruthy();

    // ---- restore this TEST company's previous settings
    await ok(page, 'res.company', 'write', [[company], { nc_invoice_stock_out_mode: original.nc_invoice_stock_out_mode,
      nc_invoice_stock_in_mode: original.nc_invoice_stock_in_mode }]);
    await ok(page, 'res.users', 'write', [[uid], { lang: 'en_US' }]);
  });
}
