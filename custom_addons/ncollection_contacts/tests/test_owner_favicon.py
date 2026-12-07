from unittest.mock import MagicMock, patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.ncollection_contacts.models import favicon as fav

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 40


def _resp(status=200, body=PNG, location=None):
    r = MagicMock()
    r.status_code = status
    r.is_redirect = status in (301, 302)
    r.headers = {'Location': location} if location else {}
    r.iter_content = lambda n: [body]
    return r


def _resolver(mapping):
    def fake(host, port):
        return [(2, 1, 6, '', (mapping[host], 0))]
    return fake


@tagged('post_install', '-at_install', 'nc_contacts')
class TestContactOwner(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        base = cls.env.ref('base.group_user')
        writer = cls.env['res.groups'].create({'name': 'NC contact writer (test)'})
        cls.env['ir.model.access'].create({
            'name': 'nc test partner write', 'model_id': cls.env.ref('base.model_res_partner').id,
            'group_id': writer.id, 'perm_read': True, 'perm_write': True, 'perm_create': True})
        cls.manager = cls.env['res.users'].create({
            'name': 'Contacts Manager', 'login': 'nc_cmgr',
            'group_ids': [(6, 0, [base.id, cls.env.ref('base.group_partner_manager').id])]})
        cls.rep = cls.env['res.users'].create(
            {'name': 'Rep', 'login': 'nc_rep', 'group_ids': [(6, 0, [base.id, writer.id])]})
        cls.rep2 = cls.env['res.users'].create({'name': 'Rep 2', 'login': 'nc_rep2', 'group_ids': [(6, 0, [base.id])]})
        cls.portal = cls.env['res.users'].create({
            'name': 'Portal', 'login': 'nc_portal', 'group_ids': [(6, 0, [cls.env.ref('base.group_portal').id])]})
        cls.partner = cls.env['res.partner'].create({'name': 'Owned Co', 'is_company': True})

    def test_manager_assigns_anyone(self):
        self.partner.with_user(self.manager).write({'user_id': self.rep.id})
        self.assertEqual(self.partner.user_id, self.rep)
        self.partner.with_user(self.manager).write({'user_id': self.rep2.id})
        self.assertEqual(self.partner.nc_contact_owner_id, self.rep2)

    def test_non_manager_takes_or_releases_only(self):
        p = self.partner.with_user(self.rep)
        p.write({'user_id': self.rep.id})          # take an unowned contact
        p.write({'user_id': False})                # release it
        p.write({'user_id': self.rep.id})
        with self.assertRaises(AccessError):
            p.write({'user_id': self.rep2.id})     # give it away
        self.partner.with_user(self.manager).write({'user_id': self.rep2.id})
        with self.assertRaises(AccessError):
            p.write({'user_id': self.rep.id})      # take someone else's
        with self.assertRaises(AccessError):
            p.write({'nc_contact_owner_id': self.rep.id})  # the import column obeys the same rule

    def test_owner_must_be_internal(self):
        with self.assertRaises(ValidationError):
            self.partner.write({'user_id': self.portal.id})


@tagged('post_install', '-at_install', 'nc_contacts')
class TestFavicon(TransactionCase):

    def test_domain_parsing(self):
        self.assertEqual(fav.favicon_domain('Example.COM/about'), 'example.com')
        self.assertEqual(fav.favicon_domain('https://www.example.ae'), 'www.example.ae')
        self.assertEqual(fav.favicon_domain('javascript:alert(1)'), '')
        self.assertEqual(fav.favicon_domain('ftp://example.com'), '')
        self.assertEqual(fav.favicon_domain('not a url'), '')

    def test_private_and_metadata_addresses_refused(self):
        for addr in ('127.0.0.1', '10.0.0.5', '192.168.1.1', '172.17.0.1', '169.254.169.254', '100.64.0.1',
                     '::1', 'fd00::1', '0.0.0.0'):
            with patch('socket.getaddrinfo', _resolver({'evil.test': addr})):
                with self.assertRaises(fav.UnsafeUrl, msg=addr):
                    fav.check_public_host('evil.test')

    def test_fetch_public_png_ok_and_svg_refused(self):
        with patch('socket.getaddrinfo', _resolver({'good.example': '93.184.216.34'})), \
                patch.object(fav.requests, 'get', return_value=_resp()):
            self.assertEqual(fav.fetch_favicon('good.example'), PNG)
        with patch('socket.getaddrinfo', _resolver({'good.example': '93.184.216.34'})), \
                patch.object(fav.requests, 'get', return_value=_resp(body=b'<svg onload=alert(1)>')):
            self.assertIsNone(fav.fetch_favicon('good.example'))
        with patch('socket.getaddrinfo', _resolver({'good.example': '93.184.216.34'})), \
                patch.object(fav.requests, 'get', return_value=_resp(body=PNG + b'0' * fav.MAX_BYTES)):
            self.assertIsNone(fav.fetch_favicon('good.example'), 'oversized icon refused')

    def test_redirect_to_private_refused(self):
        hosts = {'good.example': '93.184.216.34', 'internal.example': '10.1.2.3'}
        with patch('socket.getaddrinfo', _resolver(hosts)), \
                patch.object(fav.requests, 'get', return_value=_resp(302, location='http://internal.example/x.ico')):
            with self.assertRaises(fav.UnsafeUrl):
                fav.fetch_favicon('good.example')

    def test_cron_states_and_reuse_per_domain(self):
        P = self.env['res.partner']
        a = P.create({'name': 'A', 'website': 'https://good.example'})
        b = P.create({'name': 'B', 'website': 'good.example/contact'})
        c = P.create({'name': 'C', 'website': 'http://intranet.local'})
        d = P.create({'name': 'D'})
        self.assertEqual((a.nc_favicon_state, d.nc_favicon_state), ('pending', 'none'))
        calls = []

        def get(url, **kw):
            calls.append(url)
            return _resp()
        with patch('socket.getaddrinfo', _resolver({'good.example': '93.184.216.34', 'intranet.local': '10.0.0.9'})), \
                patch.object(fav.requests, 'get', side_effect=get):
            P._cron_nc_fetch_favicons()
        self.assertEqual((a.nc_favicon_state, b.nc_favicon_state, c.nc_favicon_state), ('ok', 'ok', 'blocked'))
        self.assertEqual(len(calls), 1, 'one fetch per domain')
        a.website = 'https://other.example'
        self.assertEqual((a.nc_favicon_state, bool(a.nc_favicon)), ('pending', False))
