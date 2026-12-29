"""Earlier questions become one conversation per person, and this release's terms are loaded in every active language
(a targeted `-u` does not import terms a language did not have yet; a translation someone changed is kept)."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Message = env['ncollection.ai.chat.message']
    for user, messages in Message._read_group([('conversation_id', '=', False)], ['user_id'], ['id:recordset']):
        messages.conversation_id = env['ncollection.ai.conversation'].create({
            'user_id': user.id, 'last_date': max(messages.mapped('create_date')),
            'name': env(context={'lang': user.lang})._("Earlier questions")})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module'].search([('name', '=', 'ncollection_ai')])._update_translations(langs, overwrite=False)
