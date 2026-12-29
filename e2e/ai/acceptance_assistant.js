// The assistant's panel in a browser, on the built-in demonstration provider.
//   NC_URL=http://localhost:8169 NC_DB=aiweb NC_LOGIN=admin NC_PASSWORD=... node acceptance_assistant.js [light|dark] [en_US|ar_001] [width]
// Typed questions must be switched on in that database. It creates one contact named "Assistant check ...".
const { chromium } = require('playwright');

const { NC_URL: url = 'http://localhost:8169', NC_DB: db, NC_LOGIN: login = 'admin', NC_PASSWORD: password } = process.env;
const [scheme = 'light', lang = 'en_US', width = '1440'] = process.argv.slice(2);

(async () => {
  const browser = await chromium.launch(process.env.NC_CHANNEL ? { channel: process.env.NC_CHANNEL } : {});
  const page = await browser.newPage({ viewport: { width: +width, height: +width < 600 ? 812 : 900 } });
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(url + '/web/login');
  await page.evaluate(async ([db, login, password, lang, scheme]) => {
    const call = (path, params) => fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', params }) }).then((r) => r.json());
    await call('/web/session/authenticate', { db, login, password });
    const { uid } = (await call('/web/session/get_session_info', {})).result;
    const run = (method, args) => call('/web/dataset/call_kw', { model: 'res.users', method, args, kwargs: {} });
    await run('write', [[uid], { lang }]);
    await run('nc_set_color_scheme', [scheme]);
  }, [db, login, password, lang, scheme]);

  let failed = 0;
  const check = (name, ok) => { failed += !ok; console.log(ok ? 'ok  ' : 'FAIL', name); };
  const say = async (text) => {
    await page.fill('.nc-ai textarea', text);
    await page.keyboard.press('Enter');
    await page.waitForTimeout(400);
    await page.waitForSelector('.nc-ai__working', { state: 'detached', timeout: 30000 });
  };
  const count = (name) => page.evaluate((name) => fetch('/web/dataset/call_kw', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', params: { model: 'res.partner',
      method: 'search_count', args: [[['name', '=', name]]], kwargs: {} } }) }).then((r) => r.json()).then((r) => r.result), name);

  await page.goto(url + '/odoo/action-base.action_partner_form');
  await page.click('.nc-ai-button');
  await page.waitForSelector('.nc-ai__ideas button');
  const box = await page.locator('.nc-ai').boundingBox();
  check('the panel fits the screen', box.x >= 0 && box.x + box.width <= +width + 1);
  await say('How are we doing?');
  check('an answer and its steps', await page.locator('.nc-ai__text').count() === 1 && await page.locator('.nc-ai__steps li').count() > 0);

  const name = 'Assistant check ' + Date.now();
  const create = `/tool create_record {"model":"res.partner","values":{"name":"${name}"}}`;
  await say(create);
  check('a card, and nothing saved', await page.locator('.nc-ai__card.is-pending').count() === 1 && await count(name) === 0);
  await page.click('.nc-ai__card.is-pending .btn-secondary');
  await page.waitForSelector('.nc-ai__card.is-declined');
  check('cancel saves nothing', await count(name) === 0);
  await page.waitForSelector('.nc-ai__working', { state: 'detached' });
  await say(create);
  await page.click('.nc-ai__card.is-pending .btn-primary');
  await page.waitForSelector('.nc-ai__card.is-done');
  check('confirm saves exactly one', await count(name) === 1);
  await page.waitForSelector('.nc-ai__working', { state: 'detached' });
  await say('<img src=x onerror="window.hacked=1"><b>hi</b>');
  check('hostile text stays text', await page.locator('.nc-ai__me img, .nc-ai__me b').count() === 0
    && !(await page.evaluate(() => window.hacked)));
  await page.fill('.nc-ai textarea', 'the wifi password is p4ssW0rd2026');
  await page.keyboard.press('Enter');
  await page.waitForSelector('.nc-ai__error');
  check('a password is refused and the text kept', (await page.inputValue('.nc-ai textarea')).includes('wifi'));
  check('no page errors', errors.length === 0);
  if (errors.length) console.log(errors);
  await browser.close();
  process.exit(failed ? 1 : 0);
})();
