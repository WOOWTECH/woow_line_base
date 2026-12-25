# -*- coding: utf-8 -*-
# woow_line_base/wizard/line_bind_partner_wizard.py
# 「綁定聯絡人」：把 LINE 用戶接到本人的聯絡人。先列出按下確認後會做的事，管理員看過再確認：
#   * 聯絡人只有後台帳號 → 另建 LINE 用帳號「line-後台登入名」（只有入口權限、沒有密碼、不寄信）
#   * 第一次點選單時自動建的聯絡人和帳號，沒有任何資料 → 收掉（封存，可還原）
#   * 每次都在聯絡人頁面和 LINE 用戶的「綁定紀錄」記下：誰、什麼時候、做了什麼
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.line_bind_log import line_reference_counts, line_reference_text


class LineBindPartnerWizard(models.TransientModel):
    """綁定 LINE 用戶到聯絡人的向導"""
    _name = 'line.bind.partner.wizard'
    _description = '綁定 LINE 用戶到聯絡人'

    line_user_id = fields.Many2one(
        'line.user', string='LINE 用戶',
        required=True, readonly=True,
    )
    partner_id = fields.Many2one(
        'res.partner', string='聯絡人',
        required=True,
    )
    current_partner_id = fields.Many2one(related='line_user_id.partner_id', string='目前接的聯絡人')
    other_line_action = fields.Selection(
        [('keep', '兩個都留'), ('replace', '換掉舊的（舊的 LINE 解除綁定）')],
        string='這個聯絡人已經接了別的 LINE', default='keep', required=True)
    confirm_rebind = fields.Boolean('我確認要改接')
    preview_html = fields.Html('按下確認後會做的事', compute='_compute_preview', sanitize=False)
    blocked_reason = fields.Char(compute='_compute_preview')
    needs_confirm = fields.Boolean(compute='_compute_preview')
    has_other_lines = fields.Boolean(compute='_compute_preview')
    nothing_to_do = fields.Boolean(compute='_compute_preview')

    # ------------------------------------------------------------------
    # 會做什麼（預覽與執行共用同一份判斷）
    # ------------------------------------------------------------------

    def _line_bind_plan(self):
        self.ensure_one()
        LineUser = self.env['line.user'].sudo()
        line_user = self.line_user_id.sudo()
        target = self.partner_id.sudo()
        previous = line_user.partner_id
        plan = {
            'line_user': line_user, 'target': target, 'previous': previous,
            'blocked': False, 'state': False, 'accounts': self.env['res.users'],
            'create_login': False, 'create_from': self.env['res.users'],
            'other_lines': LineUser.browse(), 'needs_confirm': False,
            'previous_auto': False, 'previous_shared': False, 'previous_refs': {},
            'archive_partner': self.env['res.partner'], 'archive_users': self.env['res.users'],
        }
        if not target or not line_user:
            return plan
        state, accounts = target._line_liff_login_state()
        plan.update(state=state, accounts=accounts)
        if state == 'denied':
            plan['blocked'] = _('「%s」被設定成不能用 LINE 登入（他的 LINE 用帳號已停用），所以不會做任何變更。',
                                target.display_name)
        elif state == 'internal_inactive':
            plan['blocked'] = _('「%s」的後台帳號都已停用，不會替他建 LINE 用帳號，所以不會做任何變更。',
                                target.display_name)
        elif state == 'internal':
            staff_user = accounts[:1]
            login = target._line_portal_login_for(staff_user)
            if target._line_portal_login_taken(login):
                plan['blocked'] = _('登入名稱「%s」已經被其他帳號使用，請先處理那個帳號。', login)
            elif not self.env.user.has_group('base.group_erp_manager'):
                plan['blocked'] = _('「%s」只有後台帳號，要另建 LINE 用帳號；這需要「存取權限」管理權限，'
                                    '請有這個權限的管理員來綁定。', target.display_name)
            else:
                plan.update(create_login=login, create_from=staff_user)
        plan['other_lines'] = LineUser.search([('partner_id', '=', target.id), ('id', '!=', line_user.id)])
        if previous and previous != target:
            auto = bool(line_user._line_auto_created_query([line_user.id]))
            plan['previous_auto'] = auto
            if not auto:
                plan['needs_confirm'] = True
            else:
                plan['previous_shared'] = bool(LineUser.search_count(
                    [('partner_id', '=', previous.id), ('id', '!=', line_user.id)]))
                users = self.env['res.users'].sudo().with_context(active_test=False).search(
                    [('partner_id', '=', previous.id)])
                if not plan['previous_shared']:
                    plan['previous_refs'] = line_reference_counts(self.env, previous, users, line_user)
                    if not plan['previous_refs']:
                        plan['archive_partner'] = previous
                        plan['archive_users'] = users.filtered('active')
        return plan

    def _line_plan_is_noop(self, plan):
        return (plan['previous'] == plan['target'] and not plan['create_login']
                and not (plan['other_lines'] and self.other_line_action == 'replace'))

    @api.depends('line_user_id', 'partner_id', 'other_line_action', 'confirm_rebind')
    def _compute_preview(self):
        for wizard in self:
            plan = wizard._line_bind_plan()
            wizard.blocked_reason = plan['blocked']
            wizard.needs_confirm = plan['needs_confirm']
            wizard.has_other_lines = bool(plan['other_lines'])
            wizard.nothing_to_do = bool(plan['target']) and wizard._line_plan_is_noop(plan)
            wizard.preview_html = wizard._line_preview_html(plan) if plan['target'] else False

    def _line_preview_html(self, plan):
        line_name = plan['line_user'].display_name or plan['line_user'].line_user_id
        target, previous = plan['target'], plan['previous']
        if plan['blocked']:
            return Markup('<div class="alert alert-warning" role="alert">%s</div>') % plan['blocked']
        if self._line_plan_is_noop(plan):
            return Markup('<div class="alert alert-info" role="status">%s</div>') % _(
                'LINE「%(line)s」已經接在「%(partner)s」，沒有要做的事。', line=line_name, partner=target.display_name)
        items = []
        if previous == target:
            items.append(_('LINE「%(line)s」已經接在「%(partner)s」。', line=line_name, partner=target.display_name))
        else:
            items.append(_('把 LINE「%(line)s」接到「%(partner)s」。', line=line_name, partner=target.display_name))
        state = plan['state']
        if state == 'portal':
            items.append(_('這位聯絡人已經有 LINE 用帳號（%s）→ 直接接上，不重建。', plan['accounts'].login))
        elif state == 'internal':
            items.append(_('這位聯絡人只有後台帳號 → 另建 LINE 用帳號「%s」：只有入口權限，公司和後台帳號相同，'
                           '沒有密碼、只能從 LINE 進來，不寄邀請信。', plan['create_login']))
        elif state == 'none':
            items.append(_('這位聯絡人還沒有任何帳號 → 直接接上；他第一次從 LINE 進來時，系統會自己建入口帳號。'))
        if previous and previous != target:
            if not plan['previous_auto']:
                items.append(_('這個 LINE 現在接的是「%s」，不是第一次點選單時自動建的 → 請勾選「我確認要改接」；'
                               '改接後不會收掉「%s」。', previous.display_name, previous.display_name))
            elif plan['previous_shared']:
                items.append(_('第一次點選單時自動建的「%s」還接著別的 LINE → 不收掉。', previous.display_name))
            elif plan['previous_refs']:
                items.append(_('第一次點選單時自動建的「%(partner)s」已經有資料（%(refs)s）→ 不收掉，請你決定要怎麼處理。',
                               partner=previous.display_name,
                               refs=line_reference_text(self.env, plan['previous_refs'])))
            else:
                logins = '、'.join(plan['archive_users'].mapped('login')) or _('沒有帳號')
                items.append(_('第一次點選單時自動建的「%(partner)s」和它的帳號（%(logins)s）沒有任何資料 → 收掉'
                               '（封存，可以還原）。', partner=previous.display_name, logins=logins))
        if plan['other_lines']:
            names = '、'.join(line.display_name or line.line_user_id for line in plan['other_lines'])
            if self.other_line_action == 'replace':
                items.append(_('「%(partner)s」原本接的 LINE（%(names)s）會解除綁定。',
                               partner=target.display_name, names=names))
            else:
                items.append(_('「%(partner)s」原本接的 LINE（%(names)s）也留著，兩個都能用。',
                               partner=target.display_name, names=names))
        items.append(_('在「%s」的聯絡人紀錄和這個 LINE 用戶的「綁定紀錄」寫下：誰、什麼時候、做了什麼；'
                       '之後可以按「還原上一次綁定」退回。', target.display_name))
        return Markup('<ul class="mb-0">%s</ul>') % Markup('').join(
            Markup('<li>%s</li>') % item for item in items)

    # ------------------------------------------------------------------
    # 執行
    # ------------------------------------------------------------------

    def action_bind(self):
        """執行綁定"""
        self.ensure_one()
        plan = self._line_bind_plan()
        if not plan['target']:
            raise UserError(_('請先選聯絡人。'))
        if plan['blocked']:
            raise UserError(plan['blocked'])
        if plan['needs_confirm'] and not self.confirm_rebind:
            raise UserError(_('這個 LINE 現在接的是「%s」，不是第一次點選單時自動建的聯絡人。'
                              '請勾選「我確認要改接」再按確認。', plan['previous'].display_name))
        if self._line_plan_is_noop(plan):
            return {'type': 'ir.actions.act_window_close'}
        line_user, target, previous = plan['line_user'], plan['target'], plan['previous']
        line_name = line_user.display_name or line_user.line_user_id
        log_vals = {
            'line_user_id': line_user.id,
            'partner_id': target.id,
            'previous_partner_id': previous.id,
            'previous_bound_at': line_user.bound_at,
            'previous_email': line_user.email,
        }
        notes = []
        if plan['other_lines'] and self.other_line_action == 'replace':
            for other in plan['other_lines']:
                other.unbind()
            log_vals['released_line_user_ids'] = [(6, 0, plan['other_lines'].ids)]
            notes.append(_('舊的 LINE（%s）解除綁定',
                           '、'.join(line.display_name or line.line_user_id for line in plan['other_lines'])))
        if previous != target:
            line_user.bind_partner(target.id)
            notes.append(_('LINE「%(line)s」接到「%(partner)s」', line=line_name, partner=target.display_name))
        if plan['create_login']:
            created = target._line_create_portal_account(plan['create_from'])
            log_vals['created_user_id'] = created.id
            notes.append(_('建立 LINE 用帳號 %s（只有入口權限，不寄信）', created.login))
        if plan['archive_partner']:
            stray = plan['archive_partner']
            if plan['archive_users']:
                plan['archive_users'].write({'active': False})
            stray.write({'active': False})
            log_vals.update(archived_partner_id=stray.id,
                            archived_user_ids=[(6, 0, plan['archive_users'].ids)])
            notes.append(_('收掉第一次點選單時自動建的「%(partner)s」%(logins)s（封存）',
                           partner=stray.display_name,
                           logins=('與帳號 ' + '、'.join(plan['archive_users'].mapped('login')))
                           if plan['archive_users'] else ''))
            stray._line_log_note(Markup('<p>%s</p>') % _(
                '這個聯絡人是 LINE「%(line)s」第一次點選單時自動建的；LINE 改接到「%(partner)s」後封存。',
                line=line_name, partner=target.display_name))
        elif previous and previous != target and plan['previous_auto'] and plan['previous_refs']:
            notes.append(_('自動建的「%(partner)s」有資料（%(refs)s），沒有收掉',
                           partner=previous.display_name,
                           refs=line_reference_text(self.env, plan['previous_refs'])))
        log_vals['summary'] = '\n'.join(notes)
        log = self.env['line.bind.log'].sudo().create(log_vals)
        target._line_log_note(Markup('<p>%s</p><ul>%s</ul>') % (
            _('LINE 綁定（綁定紀錄 #%s）：', log.id),
            Markup('').join(Markup('<li>%s</li>') % note for note in notes)))
        return {'type': 'ir.actions.act_window_close'}
