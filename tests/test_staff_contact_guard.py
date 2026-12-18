# -*- coding: utf-8 -*-
"""員工聯絡人（連著後台帳號的聯絡人）不能被入口帳號或 LINE 改掉名字和 Email。

一位員工可以同時有後台帳號和 LINE 用的入口帳號，兩個帳號掛在同一個聯絡人上。
後台帳號的名字和 Email 存在聯絡人上，所以：
  * 入口帳號（或 LIFF／webhook 流程）改聯絡人的 Email，等於改掉後台帳號的 Email，
    之後「忘記密碼」的重設信就會寄到新信箱；
  * LINE 每次登入帶來的 Email 也不能覆蓋這種聯絡人。
電話、地址等其他欄位照常可以改；只有入口帳號／匿名身分受限，內部使用者不受影響。
"""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import email_normalize


@tagged('post_install', '-at_install', 'line_ci', 'line_staff_guard')
class TestStaffContactGuard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff = new_test_user(
            cls.env, login='guard-staff', groups='base.group_user',
            name='Guard Staff', email='staff.real@example.com')
        cls.staff_partner = cls.staff.partner_id
        # LINE 用的入口帳號，掛在同一個聯絡人上（不帶 name／email，免得建立時改到聯絡人）
        cls.persona = cls.env['res.users'].with_context(no_reset_password=True).create({
            'login': 'line-guard-staff',
            'partner_id': cls.staff_partner.id,
            'groups_id': [Command.set([cls.env.ref('base.group_portal').id])],
        })
        cls.member = new_test_user(
            cls.env, login='guard-member', groups='base.group_portal',
            name='Guard Member', email='member@example.com')
        cls.public = cls.env.ref('base.public_user')
        cls.LineUser = cls.env['line.user'].sudo()

    def _as(self, user, record):
        # 入口頁面與 LIFF 程式都是 sudo() 寫入，但 env.uid 仍是入口／匿名帳號
        return record.with_user(user).sudo()

    # ── 入口帳號不能改員工聯絡人的名字和 Email ──────────────────────

    def test_persona_cannot_change_staff_contact_email(self):
        with self.assertRaises(UserError):
            self._as(self.persona, self.staff_partner).write({'email': 'attacker@example.com'})
        self.assertEqual(self.staff_partner.email, 'staff.real@example.com')
        self.assertEqual(self.staff.email, 'staff.real@example.com')

    def test_persona_cannot_change_staff_contact_name(self):
        with self.assertRaises(UserError):
            self._as(self.persona, self.staff_partner).write({'name': 'Someone Else'})
        self.assertEqual(self.staff.name, 'Guard Staff')

    def test_persona_self_write_on_user_is_blocked(self):
        # res.users 的 email/name 屬於「自己可改」欄位，入口帳號能經 RPC 改自己；
        # 它們存在共用聯絡人上，同樣要擋
        with self.assertRaises(UserError):
            self.persona.with_user(self.persona).write({'email': 'attacker@example.com'})
        self.assertEqual(self.staff.email, 'staff.real@example.com')

    def test_public_user_cannot_change_staff_contact_email(self):
        with self.assertRaises(UserError):
            self._as(self.public, self.staff_partner).write({'email': 'attacker@example.com'})
        self.assertEqual(self.staff.email, 'staff.real@example.com')

    def test_persona_can_change_staff_contact_phone(self):
        self._as(self.persona, self.staff_partner).write({'phone': '0912-345-678', 'city': 'Taipei'})
        self.assertEqual(self.staff_partner.phone, '0912-345-678')
        self.assertEqual(self.staff_partner.city, 'Taipei')

    def test_resubmitting_same_name_and_email_is_allowed(self):
        # 入口頁面的表單每次都會送出名字和 Email；沒改就要能存
        self._as(self.persona, self.staff_partner).write({
            'name': ' Guard Staff ', 'email': 'Staff.Real@Example.com ', 'phone': '02-1234'})
        self.assertEqual(self.staff_partner.phone, '02-1234')
        self.assertEqual(email_normalize(self.staff.email), 'staff.real@example.com')
        self.assertEqual(self.staff.name.strip(), 'Guard Staff')

    def test_member_can_change_own_contact(self):
        self._as(self.member, self.member.partner_id).write({
            'name': 'Renamed Member', 'email': 'member.new@example.com'})
        self.assertEqual(self.member.partner_id.email, 'member.new@example.com')
        self.assertEqual(self.member.name, 'Renamed Member')

    def test_internal_user_can_change_staff_contact(self):
        self.staff_partner.with_user(self.staff).sudo().write({'email': 'staff.new@example.com'})
        self.assertEqual(self.staff.email, 'staff.new@example.com')

    def test_archived_staff_account_still_protects_contact(self):
        self.staff.active = False
        with self.assertRaises(UserError):
            self._as(self.persona, self.staff_partner).write({'email': 'attacker@example.com'})

    # ── LINE 的 Email 不能覆蓋員工聯絡人 ────────────────────────────

    def _bound_line_user(self, partner, uid_char):
        line_user = self.LineUser.create({'line_user_id': 'U' + uid_char * 32})
        line_user.bind_partner(partner.id)
        return line_user

    def test_liff_login_email_not_copied_into_staff_contact(self):
        line_user = self._bound_line_user(self.staff_partner, 'a')
        self.LineUser.with_user(self.public).sudo().create_or_update_from_liff({
            'sub': line_user.line_user_id, 'name': 'Staff on LINE', 'email': 'line.box@example.com'})
        self.assertEqual(line_user.email, 'line.box@example.com')
        self.assertEqual(self.staff_partner.email, 'staff.real@example.com')
        self.assertEqual(self.staff.email, 'staff.real@example.com')

    def test_webhook_profile_email_not_copied_into_staff_contact(self):
        line_user = self._bound_line_user(self.staff_partner, 'b')
        self.LineUser.with_user(self.public).sudo().create_or_update_from_webhook(
            line_user.line_user_id, {'displayName': 'Staff', 'email': 'line.box@example.com'})
        self.assertEqual(self.staff.email, 'staff.real@example.com')

    def test_bind_does_not_fill_staff_contact_email(self):
        self.staff_partner.email = False
        line_user = self.LineUser.create({
            'line_user_id': 'U' + 'c' * 32, 'email': 'line.box@example.com'})
        line_user.bind_partner(self.staff_partner.id)
        self.assertEqual(line_user.partner_id, self.staff_partner)
        self.assertFalse(self.staff_partner.email)
        self.assertFalse(self.staff.email)

    def test_liff_login_email_still_syncs_member_contact(self):
        line_user = self._bound_line_user(self.member.partner_id, 'd')
        self.LineUser.with_user(self.public).sudo().create_or_update_from_liff({
            'sub': line_user.line_user_id, 'email': 'member.line@example.com'})
        self.assertEqual(self.member.partner_id.email, 'member.line@example.com')

    def test_bind_still_fills_member_contact_email(self):
        self.member.partner_id.email = False
        line_user = self.LineUser.create({
            'line_user_id': 'U' + 'e' * 32, 'email': 'member.line@example.com'})
        line_user.bind_partner(self.member.partner_id.id)
        self.assertEqual(self.member.partner_id.email, 'member.line@example.com')
