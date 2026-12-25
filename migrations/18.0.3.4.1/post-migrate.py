# -*- coding: utf-8 -*-
"""18.0.3.4.1: English source text for the two noupdate records of security/line_security.xml.

The module's source language became English in this version, with the former
Chinese text in i18n/zh_TW.po. `-u` rewrites views, menus, actions and field
labels, but the "LINE" category and the LINE manager group are declared inside
`<data noupdate="1">`, so on an existing database their en_US value would stay
Chinese forever.

Only the seeded text is replaced; a name an administrator has changed is kept.
The old text is kept as the zh_TW value unless there already is one, so a zh_TW
site shows exactly what it showed before.
"""
import logging

from odoo.tools import SQL

_logger = logging.getLogger(__name__)

SEEDED_TEXTS = [
    # model, table, column, xml id, former source text, new source text
    ('res.groups', 'res_groups', 'name', 'group_line_manager',
     'LINE 管理者', 'LINE Manager'),
    ('ir.module.category', 'ir_module_category', 'description', 'module_category_line',
     'LINE 平台整合管理', 'LINE platform integration management'),
]


def migrate(cr, version):
    if not version:
        return
    for model, table, column, name, old, new in SEEDED_TEXTS:
        cr.execute(SQL(
            """UPDATE %(table)s
                  SET %(column)s = jsonb_build_object('zh_TW', %(old)s::text) || %(column)s
                                   || jsonb_build_object('en_US', %(new)s::text)
                WHERE id IN (SELECT res_id FROM ir_model_data
                              WHERE module = 'woow_line_base' AND model = %(model)s AND name = %(name)s)
                  AND %(column)s->>'en_US' = %(old)s""",
            table=SQL.identifier(table), column=SQL.identifier(column),
            old=old, new=new, model=model, name=name))
        if cr.rowcount:
            _logger.info('woow_line_base 18.0.3.4.1: source text of %s is now English', name)
