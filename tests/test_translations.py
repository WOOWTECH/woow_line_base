# -*- coding: utf-8 -*-
"""The module's source language is English; Traditional Chinese comes from i18n/zh_TW.po.

Two things must stay true: an English user never sees Chinese, and a zh_TW site
shows (and sends to LINE) exactly the Chinese it did when it was in the source.
"""
import importlib.util
import re

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import file_open, file_path
from odoo.tools.translate import TranslationFileReader

from odoo.addons.woow_line_base.models.line_bind_log import line_join, line_reference_text

MODULE = 'woow_line_base'
CJK = re.compile(r'[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
MODELS = ('line.user', 'line.bind.log', 'line.bind.partner.wizard')


@tagged('post_install', '-at_install', 'line_ci', 'line_translations')
class TestTranslations(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # --load-language=zh_TW leaves en_US inactive on a new database
        cls.env['res.lang']._activate_lang('en_US')
        cls.env['res.lang']._activate_lang('zh_TW')
        cls.env['ir.module.module']._load_module_terms([MODULE], ['zh_TW'])
        cls.env.invalidate_all()
        cls.api = cls.env['line.api.service']
        cls.company_partner = cls.env.company.partner_id

    def _records(self, model):
        data = self.env['ir.model.data'].search([('module', '=', MODULE), ('model', '=', model)])
        return self.env[model].browse(data.mapped('res_id')).exists()

    # ── po file ─────────────────────────────────────────────────────

    def test_every_term_is_translated(self):
        with file_open(f'{MODULE}/i18n/zh_TW.po', 'rb') as po_file:
            rows = list(TranslationFileReader(po_file, fileformat='po'))
        self.assertGreater(len(rows), 150, 'sanity: the whole module is in the file')
        self.assertFalse([row['src'] for row in rows if not row['value']])
        self.assertFalse([row['src'] for row in rows if CJK.search(row['src'])], 'source terms are English')

    def test_module_name_and_summary_are_translated(self):
        module = self.env.ref(f'base.module_{MODULE}')
        self.assertFalse(CJK.search(module.with_context(lang='en_US').summary))
        self.assertEqual(module.with_context(lang='zh_TW').shortdesc, 'WOOW LINE 基礎模組')
        self.assertEqual(module.with_context(lang='zh_TW').summary, 'LINE 基礎層：統一 API 客戶端、用戶身份')
        self.assertIn('LINE 平台整合基礎模組', module.with_context(lang='zh_TW').description)

    # ── screens ─────────────────────────────────────────────────────

    def test_screens_are_english_for_english_users(self):
        texts = []
        for model in MODELS:
            for info in self.env[model].with_context(lang='en_US').fields_get(
                    attributes=['string', 'help', 'selection']).values():
                texts += [info.get('string'), info.get('help')]
                texts += [label for _key, label in info.get('selection') or []]
        for view in self._records('ir.ui.view').with_context(lang='en_US'):
            texts.append(re.sub(r'<!--.*?-->', '', view.arch_db, flags=re.S))
        for model in ('ir.ui.menu', 'ir.actions.act_window', 'res.groups', 'ir.module.category'):
            texts += self._records(model).with_context(lang='en_US').mapped('name')
        self.assertFalse([text for text in texts if text and CJK.search(text)])

    def test_screens_are_chinese_on_a_zh_tw_site(self):
        zh = self.env(context=dict(self.env.context, lang='zh_TW'))
        self.assertEqual(zh.ref(f'{MODULE}.menu_line_users').name, 'LINE 用戶')
        self.assertEqual(zh.ref(f'{MODULE}.action_line_bind_log').name, 'LINE 綁定紀錄')
        self.assertEqual(zh.ref(f'{MODULE}.group_line_manager').name, 'LINE 管理者')
        fields = zh['line.user'].fields_get(['partner_auto_created', 'preferred_lang'])
        self.assertEqual(fields['partner_auto_created']['string'], '還沒接上本人')
        self.assertEqual(dict(fields['preferred_lang']['selection'])['zh_TW'], '繁體中文')
        form = zh.ref(f'{MODULE}.line_user_view_form').arch_db
        for text in ('還原上一次綁定', '確定要解除與聯絡人的綁定嗎？', '互動紀錄', '通知偏好'):
            self.assertIn(text, form)

    def test_lists_use_the_separator_of_the_language(self):
        en, zh = (self.env(context=dict(self.env.context, lang=lang)) for lang in ('en_US', 'zh_TW'))
        self.assertEqual(line_join(en, []), '')
        self.assertEqual(line_join(en, ['a', 'b 100%', 'c']), 'a, b 100%, c')
        self.assertEqual(line_join(zh, ['a', 'b 100%', 'c']), 'a、b 100%、c')
        self.assertRegex(line_reference_text(zh, {'line.user': 2, 'res.partner': 1}), r'^LINE 用戶 2 筆、.+ 1 筆$')
        self.assertRegex(line_reference_text(en, {'line.user': 2, 'res.partner': 1}), r'^LINE User \(2\), .+ \(1\)$')

    # ── text that leaves Odoo ───────────────────────────────────────

    def test_file_message_is_chinese_when_nobody_is_logged_in(self):
        """webhook／排程的環境是 en_US 或沒有語言，公司聯絡人也常常是 en_US：客人收到的仍是中文。"""
        for company_lang in ('en_US', 'zh_TW', False):
            self.company_partner.lang = company_lang
            for lang in ('en_US', None):
                message = self.api.with_context(lang=lang).build_file_message('報價單.pdf', 'https://x.test/1')
                self.assertEqual(message['altText'], '[檔案] 報價單.pdf')
                self.assertEqual(message['contents']['body']['action']['label'], '下載')

    def test_message_language_order(self):
        english, chinese = self.env['res.partner'].create([
            {'name': 'English reader', 'lang': 'en_US'}, {'name': 'Chinese reader', 'lang': 'zh_TW'}])
        self.assertEqual(self.api._line_message_lang(english), 'en_US')
        self.assertEqual(self.api._line_message_lang(chinese), 'zh_TW')
        self.assertEqual(self.api.with_context(line_message_lang='en_US')._line_message_lang(chinese), 'en_US')
        message = self.api.with_context(line_message_lang='en_US').build_file_message('a.pdf', 'https://x.test/1')
        self.assertEqual(message['altText'], '[File] a.pdf')
        self.assertEqual(message['contents']['body']['action']['label'], 'Download')

    def test_message_language_of_other_sites(self):
        self.env['res.lang']._activate_lang('ja_JP')
        self.company_partner.lang = 'ja_JP'
        self.assertEqual(self.api._line_message_lang(), 'ja_JP', "the company's own language wins over zh_TW")
        self.company_partner.lang = 'en_US'
        self.assertEqual(self.api._line_message_lang(), 'zh_TW')
        self.env['res.partner'].with_context(active_test=False).search([('lang', '=', 'zh_TW')]).lang = 'en_US'
        self.env['res.lang']._lang_get('zh_TW').active = False
        self.assertEqual(self.api._line_message_lang(), 'en_US', 'never an inactive language')

    def test_blocked_anonymous_change_is_explained_in_chinese(self):
        staff = new_test_user(self.env, login='tr-staff', groups='base.group_user', email='tr@example.com')
        public = self.env.ref('base.public_user')
        with self.assertRaisesRegex(UserError, '這個聯絡人也是後台帳號'):
            staff.partner_id.with_user(public).with_context(lang='en_US').sudo().write({'email': 'x@example.com'})

    # ── upgrade of an existing database ─────────────────────────────

    def test_migration_replaces_only_the_seeded_text(self):
        path = file_path(f'{MODULE}/migrations/18.0.3.4.1/post-migrate.py')
        spec = importlib.util.spec_from_file_location('woow_line_base_migrate_18_0_3_4_1', path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        group = self.env.ref(f'{MODULE}.group_line_manager')
        category = self.env.ref(f'{MODULE}.module_category_line')

        def stored(record, column):
            self.env.cr.execute(f'SELECT {column} FROM {record._table} WHERE id = %s', [record.id])
            return self.env.cr.fetchone()[0]

        self.env.flush_all()
        self.env.cr.execute("""UPDATE res_groups SET name = '{"en_US": "LINE 管理者"}' WHERE id = %s""", [group.id])
        self.env.cr.execute(
            """UPDATE ir_module_category SET description = '{"en_US": "Our own text"}' WHERE id = %s""", [category.id])
        script.migrate(self.env.cr, '18.0.3.4.0')
        self.assertEqual(stored(group, 'name'), {'en_US': 'LINE Manager', 'zh_TW': 'LINE 管理者'})
        self.assertEqual(stored(category, 'description'), {'en_US': 'Our own text'}, 'an edited text is kept')
        script.migrate(self.env.cr, '18.0.3.4.0')
        self.assertEqual(stored(group, 'name'), {'en_US': 'LINE Manager', 'zh_TW': 'LINE 管理者'})
