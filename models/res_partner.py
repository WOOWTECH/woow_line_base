# -*- coding: utf-8 -*-
# woow_line_base/models/res_partner.py
# 擴充 res.partner：LINE 弱關聯 + email 雙向同步 + 員工聯絡人保護
import logging

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

# 員工聯絡人上「同時是後台帳號身分」的欄位：res.users 以 _inherits 共用聯絡人，
# 後台帳號的名字和 Email 就存在這裡，「忘記密碼」也用 Email 找帳號、寄重設信。
STAFF_IDENTITY_FIELDS = ('name', 'email')


class ResPartner(models.Model):
    _inherit = 'res.partner'
    line_user_ids = fields.One2many('line.user', 'partner_id', string='LINE 帳號')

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
                _logger.warning('LINE：擋下入口帳號 uid=%s 修改員工聯絡人 id=%s 的 %s',
                                self.env.uid, partner.id, ','.join(changes))
                raise UserError(_('這個聯絡人也是後台帳號，名字和 Email 請登入後台修改。'))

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
