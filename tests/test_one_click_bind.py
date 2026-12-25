# -*- coding: utf-8 -*-
"""「綁定聯絡人」一鍵綁定：把員工第一次點 LINE 選單時自動建的 LINE 用戶，接到本人的聯絡人。

員工第一次點選單時，LINE 流程會自動建一個聯絡人（和入口帳號），那不是員工本人的聯絡人，
所以員工頁面看不到他的打卡、報帳。管理員在「綁定聯絡人」選本人的聯絡人後：
  * 聯絡人只有後台帳號 → 另建 LINE 用帳號 line-後台登入名（只有入口權限、沒有密碼、不寄信）；
  * 自動建的聯絡人和帳號沒有任何資料 → 封存；有資料、或原本接的是真的聯絡人 → 不動；
  * 停用過 LINE 用帳號的人 → 不准，什麼都不做；
  * 每次都留紀錄，可以「還原上一次綁定」。
"""
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from odoo.addons.woow_line_base.models.line_bind_log import line_reference_counts

LINE_UID = 'U' + '1' * 32
OTHER_UID = 'U' + '2' * 32


@tagged('post_install', '-at_install', 'line_ci', 'line_one_click_bind')
class TestOneClickBind(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 這裡檢查的是 zh_TW 站的管理員看到的文字（原文是英文，中文在 i18n/zh_TW.po）
        cls.env['res.lang']._activate_lang('zh_TW')
        cls.env = cls.env(context=dict(cls.env.context, lang='zh_TW'))
        cls.portal_group = cls.env.ref('base.group_portal')
        cls.admin = new_test_user(
            cls.env, login='bind-admin', name='Bind Admin',
            groups='base.group_user,base.group_partner_manager,base.group_erp_manager,'
                   'woow_line_base.group_line_manager')
        cls.line_manager = new_test_user(
            cls.env, login='bind-line-manager', name='Bind Line Manager',
            groups='base.group_user,woow_line_base.group_line_manager')
        cls.clerk = new_test_user(cls.env, login='bind-clerk', groups='base.group_user')
        cls.staff = new_test_user(
            cls.env, login='bind-staff', groups='base.group_user',
            name='Bind Staff', email='bind.staff@example.com')
        cls.staff_partner = cls.staff.partner_id
        cls.public = cls.env.ref('base.public_user')
        cls.LineUser = cls.env['line.user']
        cls.Users = cls.env['res.users'].with_context(active_test=False)

    # ------------------------------------------------------------------
    # 工具
    # ------------------------------------------------------------------

    def _first_menu_tap(self, uid=LINE_UID, name='Lin'):
        """員工第一次點選單：LINE 流程（匿名身分）自動建 LINE 用戶與聯絡人，再建入口帳號。"""
        line_user = self.LineUser.with_user(self.public).create_or_update_from_liff(
            {'sub': uid, 'name': name})
        stray = line_user.partner_id
        self.assertTrue(stray, 'LINE 流程應自動建聯絡人')
        stray_user = self.env['res.users'].with_context(no_reset_password=True).create({
            'login': 'line_%s@line.placeholder' % uid,
            'partner_id': stray.id,
            'groups_id': [Command.set([self.portal_group.id])],
        })
        return line_user, stray, stray_user

    def _real_contact(self, name='Real Contact'):
        """後台人員建的聯絡人（不是自動建的）。"""
        return self.env['res.partner'].with_user(self.admin).create({'name': name})

    def _persona(self, partner, login):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'login': login, 'partner_id': partner.id,
            'groups_id': [Command.set([self.portal_group.id])],
        })

    def _wizard(self, line_user, partner, user=None, **values):
        model = self.env['line.bind.partner.wizard'].with_user(user or self.admin).with_context(
            default_line_user_id=line_user.id)
        form = Form(model)
        form.partner_id = partner
        for name, value in values.items():
            setattr(form, name, value)
        return form

    def _mail_count(self):
        return self.env['mail.mail'].sudo().search_count([]) if 'mail.mail' in self.env else 0

    # ------------------------------------------------------------------
    # 各種情況
    # ------------------------------------------------------------------

    def test_staff_contact_gets_line_account_and_stray_is_archived(self):
        line_user, stray, stray_user = self._first_menu_tap()
        self.assertEqual(self.staff_partner._line_liff_login_state()[0], 'internal', '只有後台帳號：LINE 登入被擋')
        mails = self._mail_count()
        form = self._wizard(line_user, self.staff_partner)
        self.assertFalse(form.blocked_reason)
        self.assertIn('line-bind-staff', form.preview_html)
        self.assertIn('收掉', form.preview_html)
        form.save().action_bind()

        self.assertEqual(line_user.partner_id, self.staff_partner)
        persona = self.Users.search([('login', '=', 'line-bind-staff')])
        self.assertEqual(len(persona), 1)
        self.assertTrue(persona.share)
        self.assertFalse(persona.has_group('base.group_user'), '不可以是後台帳號')
        self.assertTrue(persona.has_group('base.group_portal'))
        self.assertEqual(persona.partner_id, self.staff_partner)
        self.assertEqual(persona.company_id, self.staff.company_id)
        self.assertEqual(self.staff_partner._line_liff_login_state(), ('portal', persona),
                         'LINE 登入改用新的 LINE 用帳號')
        self.assertEqual((self.staff_partner.name, self.staff_partner.email),
                         ('Bind Staff', 'bind.staff@example.com'), '員工聯絡人的名字和 Email 不變')
        self.assertFalse(stray.active, '自動建的聯絡人封存')
        self.assertFalse(stray_user.active, '自動建的帳號封存')
        self.assertEqual(self._mail_count(), mails, '不寄任何信')
        log = line_user.bind_log_ids
        self.assertEqual(len(log), 1)
        self.assertEqual((log.partner_id, log.previous_partner_id, log.created_user_id, log.archived_partner_id),
                         (self.staff_partner, stray, persona, stray))
        self.assertEqual(log.archived_user_ids, stray_user)
        self.assertEqual(log.create_uid, self.admin, '記下是誰做的')
        self.assertTrue(line_user.bind_revertible)

    def test_contact_with_line_account_binds_without_new_account(self):
        persona = self._persona(self.staff_partner, 'line-bind-staff')
        line_user, stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner)
        self.assertIn('直接接上，不重建', form.preview_html)
        users_before = self.Users.search_count([])
        form.save().action_bind()
        self.assertEqual(line_user.partner_id, self.staff_partner)
        self.assertEqual(self.Users.search_count([]), users_before, '不另建帳號')
        self.assertEqual(self.staff_partner._line_liff_login_state(), ('portal', persona))
        self.assertFalse(stray.active)

    def test_contact_without_account_binds_only(self):
        contact = self._real_contact('No Account Yet')
        line_user, _stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, contact)
        self.assertIn('還沒有任何帳號', form.preview_html)
        form.save().action_bind()
        self.assertEqual(line_user.partner_id, contact)
        self.assertEqual(contact._line_liff_login_state()[0], 'none', '第一次從 LINE 進來時才由 LIFF 建入口帳號')

    def test_disabled_line_account_blocks_everything(self):
        persona = self._persona(self.staff_partner, 'line-bind-staff')
        persona.active = False
        line_user, stray, stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner)
        self.assertIn('不能用 LINE 登入', form.blocked_reason)
        wizard = form.save()
        with self.assertRaises(UserError):
            wizard.action_bind()
        self.assertEqual(line_user.partner_id, stray, '什麼都不動')
        self.assertTrue(stray.active and stray_user.active)
        self.assertFalse(line_user.bind_log_ids)

    def test_inactive_staff_account_blocks(self):
        self.staff.active = False
        line_user, stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner)
        self.assertIn('後台帳號都已停用', form.blocked_reason)
        with self.assertRaises(UserError):
            form.save().action_bind()
        self.assertEqual(line_user.partner_id, stray)
        self.assertFalse(self.Users.search([('login', '=', 'line-bind-staff')]))

    def test_real_previous_contact_needs_confirmation_and_is_kept(self):
        real = self._real_contact('Real Customer')
        line_user = self.LineUser.create({'line_user_id': LINE_UID, 'display_name': 'Lin'})
        line_user.bind_partner(real.id)
        self.assertFalse(line_user.partner_auto_created)
        form = self._wizard(line_user, self.staff_partner)
        self.assertTrue(form.needs_confirm)
        self.assertIn('不是第一次點選單時自動建的', form.preview_html)
        wizard = form.save()
        with self.assertRaises(UserError):
            wizard.action_bind()
        self.assertEqual(line_user.partner_id, real)
        wizard.confirm_rebind = True
        wizard.action_bind()
        self.assertEqual(line_user.partner_id, self.staff_partner)
        self.assertTrue(real.active, '真的聯絡人不收掉')
        self.assertFalse(line_user.bind_log_ids.archived_partner_id)

    def test_stray_with_data_is_kept(self):
        line_user, stray, stray_user = self._first_menu_tap()
        self.env['res.partner'].create({'name': 'Delivery address', 'parent_id': stray.id})
        form = self._wizard(line_user, self.staff_partner)
        self.assertIn('已經有資料', form.preview_html)
        form.save().action_bind()
        self.assertEqual(line_user.partner_id, self.staff_partner)
        self.assertTrue(stray.active and stray_user.active, '有資料就不收掉')
        self.assertIn('沒有收掉', line_user.bind_log_ids.summary)

    def test_other_line_keep_both(self):
        persona = self._persona(self.staff_partner, 'line-bind-staff')
        old_line = self.LineUser.create({'line_user_id': OTHER_UID, 'display_name': 'Old phone'})
        old_line.bind_partner(self.staff_partner.id)
        line_user, _stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner)
        self.assertTrue(form.has_other_lines)
        self.assertIn('Old phone', form.preview_html)
        form.save().action_bind()
        self.assertEqual(old_line.partner_id, self.staff_partner, '兩個都留')
        self.assertEqual(line_user.partner_id, self.staff_partner)
        self.assertEqual(self.staff_partner._line_liff_login_state(), ('portal', persona))

    def test_other_line_replace_old(self):
        self._persona(self.staff_partner, 'line-bind-staff')
        old_line = self.LineUser.create({'line_user_id': OTHER_UID, 'display_name': 'Old phone'})
        old_line.bind_partner(self.staff_partner.id)
        line_user, _stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner, other_line_action='replace')
        self.assertIn('解除綁定', form.preview_html)
        form.save().action_bind()
        self.assertFalse(old_line.partner_id, '換掉舊的')
        self.assertEqual(line_user.bind_log_ids.released_line_user_ids, old_line)

    def test_line_manager_without_user_rights_cannot_create_account(self):
        line_user, stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner, user=self.line_manager)
        self.assertIn('存取權限', form.blocked_reason)
        with self.assertRaises(UserError):
            form.save().action_bind()
        self.assertEqual(line_user.partner_id, stray)
        self.assertFalse(self.Users.search([('login', '=', 'line-bind-staff')]))
        # 不用建帳號的綁定，LINE 管理者照常可以做
        contact = self._real_contact('Member')
        self._wizard(line_user, contact, user=self.line_manager).save().action_bind()
        self.assertEqual(line_user.partner_id, contact)

    def test_login_name_taken_blocks(self):
        self._persona(self._real_contact('Someone else'), 'line-bind-staff')
        line_user, stray, _stray_user = self._first_menu_tap()
        form = self._wizard(line_user, self.staff_partner)
        self.assertIn('已經被其他帳號使用', form.blocked_reason)
        with self.assertRaises(UserError):
            form.save().action_bind()
        self.assertEqual(line_user.partner_id, stray)

    def test_same_contact_rerun_creates_line_account(self):
        """信箱確認後已經接到員工聯絡人、但 LINE 登入被擋：同一個聯絡人再按一次就補建 LINE 用帳號。"""
        line_user = self.LineUser.create({'line_user_id': LINE_UID, 'display_name': 'Lin'})
        line_user.bind_partner(self.staff_partner.id)
        form = self._wizard(line_user, self.staff_partner)
        self.assertIn('已經接在', form.preview_html)
        self.assertFalse(form.nothing_to_do)
        form.save().action_bind()
        self.assertEqual(self.staff_partner._line_liff_login_state()[0], 'portal')
        self.assertFalse(line_user.bind_log_ids.archived_partner_id)

    def test_nothing_to_do(self):
        self._persona(self.staff_partner, 'line-bind-staff')
        line_user = self.LineUser.create({'line_user_id': LINE_UID, 'display_name': 'Lin'})
        line_user.bind_partner(self.staff_partner.id)
        form = self._wizard(line_user, self.staff_partner)
        self.assertTrue(form.nothing_to_do)
        form.save().action_bind()
        self.assertFalse(line_user.bind_log_ids)

    # ------------------------------------------------------------------
    # 還原
    # ------------------------------------------------------------------

    def _bind_staff(self):
        line_user, stray, stray_user = self._first_menu_tap()
        self._wizard(line_user, self.staff_partner).save().action_bind()
        persona = self.Users.search([('login', '=', 'line-bind-staff')])
        return line_user, stray, stray_user, persona

    def test_revert_restores_previous_state(self):
        line_user, stray, stray_user, persona = self._bind_staff()
        line_user.with_user(self.admin).action_revert_last_bind()
        self.assertEqual(line_user.partner_id, stray)
        self.assertTrue(stray.active and stray_user.active, '取消封存')
        self.assertFalse(persona.exists(), '還沒有資料的 LINE 用帳號刪掉（停用會擋住 LINE 登入）')
        self.assertEqual(self.staff_partner._line_liff_login_state()[0], 'internal')
        self.assertEqual(line_user.bind_log_ids.state, 'reverted')
        self.assertFalse(line_user.bind_revertible)
        with self.assertRaises(UserError):
            line_user.with_user(self.admin).action_revert_last_bind()

    def test_revert_keeps_line_account_that_has_data(self):
        line_user, _stray, _stray_user, persona = self._bind_staff()
        # LINE 用帳號自己留下的紀錄（例如入口頁面新增的地址）
        self.env['res.partner'].with_user(persona).sudo().create(
            {'name': 'Added from portal', 'parent_id': self.staff_partner.id})
        line_user.with_user(self.admin).action_revert_last_bind()
        self.assertTrue(persona.exists() and persona.active, '有資料就不刪')
        self.assertIn('沒有刪除', line_user.bind_log_ids.revert_summary)

    def test_revert_refused_after_rebind(self):
        line_user, _stray, _stray_user, _persona = self._bind_staff()
        line_user.bind_partner(self._real_contact('Elsewhere').id)
        self.assertFalse(line_user.bind_revertible)
        with self.assertRaises(UserError):
            line_user.with_user(self.admin).action_revert_last_bind()

    # ------------------------------------------------------------------
    # 權限、篩選、資料掃描
    # ------------------------------------------------------------------

    def test_only_line_managers_can_bind_or_revert(self):
        line_user, _stray, _stray_user, _persona = self._bind_staff()
        with self.assertRaises(AccessError):
            self.env['line.bind.partner.wizard'].with_user(self.clerk).create(
                {'line_user_id': line_user.id, 'partner_id': self.staff_partner.id})
        with self.assertRaises(AccessError):
            line_user.with_user(self.clerk).action_revert_last_bind()
        self.assertEqual(line_user.bind_log_ids.state, 'done')

    def test_still_not_linked_filter(self):
        stray_line, _stray, _stray_user = self._first_menu_tap()
        real_line = self.LineUser.create({'line_user_id': OTHER_UID, 'display_name': 'Customer'})
        real_line.bind_partner(self._real_contact('Customer').id)
        staff_line = self.LineUser.create({'line_user_id': 'U' + '3' * 32, 'display_name': 'Staff'})
        staff_line.bind_partner(self.staff_partner.id)
        found = self.LineUser.search([('partner_auto_created', '=', True)])
        self.assertIn(stray_line, found)
        self.assertNotIn(real_line, found, '後台建的聯絡人不算')
        self.assertNotIn(staff_line, found, '連著後台帳號的聯絡人不算')
        self.assertIn(real_line, self.LineUser.search([('partner_auto_created', '!=', True)]))

    def test_reference_scan_ignores_login_bookkeeping(self):
        line_user, stray, stray_user = self._first_menu_tap()
        stray_user.with_user(stray_user)._update_last_login()
        self.env['res.users.settings']._find_or_create_for_user(stray_user)
        expected = {}
        if 'discuss.channel' in self.env:
            # 第一次點選單建帳號時，帳號先以內部身分建立，會被自動加進依群組訂閱的頻道（#general）：不算資料
            Channel = self.env['discuss.channel'].sudo()
            Member = self.env['discuss.channel.member'].sudo()
            auto = Channel.create({'name': 'Auto', 'group_ids': [Command.link(self.env.ref('base.group_user').id)]})
            Member.create({'channel_id': auto.id, 'partner_id': stray.id})
            self.assertEqual(line_reference_counts(self.env, stray, stray_user, line_user), {},
                             '依群組自動加入的頻道不算資料')
            # 自己加入的頻道（沒有自動訂閱群組）算
            plain = Channel.create({'name': 'Plain'})
            Member.create({'channel_id': plain.id, 'partner_id': stray.id})
            expected['discuss.channel.member'] = 1
        self.assertEqual(line_reference_counts(self.env, stray, stray_user, line_user), expected,
                         '登入紀錄、群組、偏好設定不算資料')
        self.env['res.partner'].create({'name': 'Child', 'parent_id': stray.id})
        self.assertEqual(line_reference_counts(self.env, stray, stray_user, line_user),
                         dict(expected, **{'res.partner': 1}))
