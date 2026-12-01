import { test, expect } from '@playwright/test';
import { login, TENANTS, TenantKey } from '../fixtures/tenants';

// Requirement 01/02 (after 56b1422e): the bottom of every NCollection client action must be REACHABLE with the
// mouse wheel. The old contract lost to Odoo's `.o_action { overflow: hidden }` and the pages were clipped while
// the CSS "looked" right - so this measures the browser, never the stylesheet.
const PAGES: [string, string][] = [
  ['/odoo/action-ncollection_audit.action_nc_audit_center', '.nc-au'],
  ['/odoo/action-ncollection_mass_mailing.action_nc_marketing_dashboard', '.nc-mkt'],
  ['/odoo/action-ncollection_core.action_ncollection_home', '.o_nc_home'],
];

for (const tenant of ['e2eclienta'] as TenantKey[]) {
  for (const [path, root] of PAGES) {
    test(`${tenant}: ${root} scrolls to its last element`, async ({ page }) => {
      await login(page, tenant);
      const response = await page.goto(`${TENANTS[tenant]}${path}`);
      test.skip(!response || response.status() >= 400, `${path} not installed on ${tenant}`);
      const el = page.locator(root);
      if (!(await el.count())) test.skip(true, `${root} not available on ${tenant}`);
      await el.first().waitFor();
      const box = await el.first().boundingBox();
      await page.mouse.move(box!.x + box!.width / 2, box!.y + 200);
      for (let i = 0; i < 40; i++) await page.mouse.wheel(0, 1500);
      await page.waitForTimeout(500);
      const r = await page.evaluate((sel) => {
        const node = document.querySelector(sel) as HTMLElement;
        const last = node.lastElementChild!.getBoundingClientRect();
        return { overflow: getComputedStyle(node).overflowY,
                 atBottom: Math.abs(node.scrollHeight - node.clientHeight - node.scrollTop) < 2,
                 lastInView: last.bottom <= Math.min(node.getBoundingClientRect().bottom, innerHeight) + 1 };
      }, root);
      expect(r.overflow).toBe('auto');
      expect(r.atBottom).toBe(true);
      expect(r.lastInView).toBe(true);
    });
  }
}
