# -*- coding: utf-8 -*-
# woow_line_base/models/res_partner.py
# 擴充 res.partner：LINE 弱關聯 + email 雙向同步 + 員工聯絡人保護
import logging

from odoo import Command, _, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize, escape_psql

_logger = logging.getLogger(__name__)

# 員工聯絡人上「同時是後台帳號身分」的欄位：res.users 以 _inherits 共用聯絡人，
# 後台帳號的名字和 Email 就存在這裡，「忘記密碼」也用 Email 找帳號、寄重設信。
STAFF_IDENTITY_FIELDS = ('name', 'email')


class ResPartner(models.Model):
    _inherit = 'res.partner'
    line_user_ids = fields.One2many('line.user', 'partner_id', string='LINE Accounts')

    # ------------------------------------------------------------------
    # 員工聯絡人
    # ------------------------------------------------------------------

    def _line_is_staff_partner(self):
        """聯絡人連著內部（非 share）使用者，已封存的帳號也算。

        同一位員工可以同時有後台帳號和 LINE 用的入口帳號，兩個帳號掛在這個聯絡人上。
        """
        self.ensure_one()
        return bool(self.sudo().with_context(active_test=False).user_ids.filtered(
            lambda user: not user.share))

    @staticmethod
    def _line_identity_value(field_name, value):
        value = value.strip() if isinstance(value, str) else (value or '')
        if field_name == 'email' and value:
            return email_normalize(value) or value.lower()
        return value

    def _line_staff_identity_changes(self, vals):
        """vals 會改到這位聯絡人的哪些身分欄位（名字、Email）。

        前後空白、Email 大小寫不同不算改：入口頁面的表單每次都會把名字和 Email 一起送出。
        """
        self.ensure_one()
        return [
            name for name in STAFF_IDENTITY_FIELDS
            if name in vals
            and self._line_identity_value(name, vals[name]) != self._line_identity_value(name, self[name])
        ]

    def _line_check_staff_identity_write(self, vals):
        """入口帳號、匿名身分不能改員工聯絡人的名字和 Email。

        入口頁面、LIFF、webhook 都用 sudo() 寫聯絡人，但 env.uid 仍是入口或匿名帳號，
        所以看 env.user.share，不看 env.su。內部使用者、排程、沒有 uid 的環境不受限；
        電話、地址等其他欄位照常可以改。
        """
        if not any(name in vals for name in STAFF_IDENTITY_FIELDS):
            return
        if not self.env.uid or not self.env.user.share:
            return
        for partner in self:
            changes = partner._line_staff_identity_changes(vals)
            if changes and partner._line_is_staff_partner():
                _logger.warning('LINE: blocked portal account uid=%s from changing staff contact id=%s fields %s',
                                self.env.uid, partner.id, ','.join(changes))
                env = self.env
                if not env.lang or env.user._is_public():
                    # LIFF／webhook 的匿名流程沒有登入者的語言可用
                    env = self.with_context(lang=self.env['line.api.service']._line_message_lang()).env
                raise UserError(env._('This contact is also a back-office account. '
                                      'Please log in to the back office to change its name or email.'))

    # ------------------------------------------------------------------
    # LINE 登入用的入口帳號（「綁定聯絡人」視窗用；判斷規則與 woow_odoo_line_liff 登入時相同）
    # ------------------------------------------------------------------

    def _line_liff_login_state(self):
        """這個聯絡人從 LINE 登入時會怎樣：(狀態, 帳號)。

        * 'denied'：聯絡人上有停用的入口帳號（停用＝明確不准 LINE 登入）
        * 'portal'：有啟用中的入口帳號 → 用它登入
        * 'internal'：只有後台帳號 → LINE 登入會被擋（不准 LINE 免密碼變成後台身分）
        * 'internal_inactive'：只有已停用的後台帳號 → 一樣被擋
        * 'none'：沒有任何帳號 → 第一次從 LINE 進來時自動建入口帳號
        """
        self.ensure_one()
        users = self.env['res.users'].sudo().with_context(active_test=False).search(
            [('partner_id', '=', self.id)], order='id')
        disabled = users.filtered(lambda user: user.share and not user.active)
        if disabled:
            return 'denied', disabled
        portal = users.filtered('share')[:1]
        if portal:
            return 'portal', portal
        if users:
            active = users.filtered('active')
            return ('internal', active) if active else ('internal_inactive', users)
        return 'none', users

    def _line_portal_login_for(self, staff_user):
        return 'line-%s' % staff_user.login

    def _line_portal_login_taken(self, login):
        return bool(self.env['res.users'].sudo().with_context(active_test=False).search_count(
            [('login', '=ilike', escape_psql(login))], limit=1))

    def _line_create_portal_account(self, staff_user):
        """替只有後台帳號的員工聯絡人建 LINE 用的入口帳號（和 evergreen 一樣叫 line-後台登入名）。

        只有入口權限、公司和後台帳號相同、沒有密碼（只能從 LINE 進來）、不寄邀請信。
        不帶 name／email：建帳號時不能改到員工聯絡人。
        """
        self.ensure_one()
        login = self._line_portal_login_for(staff_user)
        if self._line_portal_login_taken(login):
            raise UserError(_('The login "%s" is already used by another account. Please deal with that account first.', login))
        company = staff_user.company_id
        user = self.env['res.users'].sudo().with_context(
            no_reset_password=True, mail_create_nolog=True,
            mail_create_nosubscribe=True, tracking_disable=True,
        ).create({
            'login': login,
            'partner_id': self.id,
            'company_id': company.id,
            'company_ids': [Command.set(company.ids)],
            'groups_id': [Command.set([self.env.ref('base.group_portal').id])],
        })
        if not user.share or user.has_group('base.group_user') or user.partner_id != self:
            raise UserError(_('The created account is not a plain portal account, so the operation was cancelled.'))
        _logger.info('LINE: for contact id=%s created LINE portal account uid=%s (back-office account uid=%s)',
                     self.id, user.id, staff_user.id)
        return user

    def _line_log_note(self, body):
        """在聯絡人頁面記一筆（有裝 mail 才有聯絡人紀錄；不通知任何人）。"""
        for partner in self:
            if hasattr(partner, '_message_log'):
                partner.sudo()._message_log(body=body)

    def write(self, vals):
        self._line_check_staff_identity_write(vals)
        res = super().write(vals)
        # email 反向同步：partner → line.user
        if 'email' in vals:
            for partner in self:
                for lu in partner.sudo().line_user_ids:
                    if lu.email != partner.email:
                        lu.sudo().with_context(skip_email_sync=True).write({'email': partner.email or False})
        return res
