# -*- coding: utf-8 -*-
# woow_line_base/wizard/line_bind_partner_wizard.py
# 「綁定聯絡人」：把 LINE 用戶接到本人的聯絡人。先列出按下確認後會做的事，管理員看過再確認：
#   * 聯絡人只有後台帳號 → 另建 LINE 用帳號「line-後台登入名」（只有入口權限、沒有密碼、不寄信）
#   * 第一次點選單時自動建的聯絡人和帳號，沒有任何資料 → 收掉（封存，可還原）
#   * 每次都在聯絡人頁面和 LINE 用戶的「綁定紀錄」記下：誰、什麼時候、做了什麼
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.line_bind_log import line_join, line_reference_counts, line_reference_text


class LineBindPartnerWizard(models.TransientModel):
    """綁定 LINE 用戶到聯絡人的向導"""
    _name = 'line.bind.partner.wizard'
    _description = 'Bind LINE User to Contact'

    line_user_id = fields.Many2one(
        'line.user', string='LINE User',
        required=True, readonly=True,
    )
    partner_id = fields.Many2one(
        'res.partner', string='Contact',
        required=True,
    )
    current_partner_id = fields.Many2one(related='line_user_id.partner_id', string='Current Contact')
    other_line_action = fields.Selection(
        [('keep', 'Keep both'), ('replace', 'Replace the old one (unbind the old LINE user)')],
        string='This contact is already bound to another LINE user', default='keep', required=True)
    confirm_rebind = fields.Boolean('I confirm the rebinding')
    preview_html = fields.Html('What will happen when you confirm', compute='_compute_preview', sanitize=False)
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
            plan['blocked'] = _('"%s" is not allowed to log in with LINE (the LINE account has been deactivated), so '
                                'nothing will be changed.',
                                target.display_name)
        elif state == 'internal_inactive':
            plan['blocked'] = _('All back-office accounts of "%s" are deactivated. No LINE account will be created, '
                                'so nothing will be changed.',
                                target.display_name)
        elif state == 'internal':
            staff_user = accounts[:1]
            login = target._line_portal_login_for(staff_user)
            if target._line_portal_login_taken(login):
                plan['blocked'] = _('The login "%s" is already used by another account. Please deal with that '
                                    'account first.', login)
            elif not self.env.user.has_group('base.group_erp_manager'):
                plan['blocked'] = _('"%s" only has a back-office account, so a separate LINE account must be created. '
                                    'This needs the "Access Rights" administration permission: please ask an '
                                    'administrator who has it to do the binding.', target.display_name)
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

    def _line_names(self, line_users):
        return line_join(self.env, [line.display_name or line.line_user_id for line in line_users])

    def _line_preview_html(self, plan):
        line_name = plan['line_user'].display_name or plan['line_user'].line_user_id
        target, previous = plan['target'], plan['previous']
        if plan['blocked']:
            return Markup('<div class="alert alert-warning" role="alert">%s</div>') % plan['blocked']
        if self._line_plan_is_noop(plan):
            return Markup('<div class="alert alert-info" role="status">%s</div>') % _(
                'LINE user "%(line)s" is already bound to "%(partner)s". There is nothing to do.',
                line=line_name, partner=target.display_name)
        items = []
        if previous == target:
            items.append(_('LINE user "%(line)s" is already bound to "%(partner)s".',
                           line=line_name, partner=target.display_name))
        else:
            items.append(_('Bind LINE user "%(line)s" to "%(partner)s".', line=line_name, partner=target.display_name))
        state = plan['state']
        if state == 'portal':
            items.append(_('This contact already has a LINE account (%s): bind directly, no new account is created.',
                           plan['accounts'].login))
        elif state == 'internal':
            items.append(_('This contact only has a back-office account: a separate LINE account "%s" is created with '
                           'portal access only, in the same company as the back-office account, without a password '
                           '(it can only be used from LINE), and no invitation email is sent.', plan['create_login']))
        elif state == 'none':
            items.append(_('This contact has no account yet: bind directly. The system creates a portal account the '
                           'first time this person comes in from LINE.'))
        if previous and previous != target:
            if not plan['previous_auto']:
                items.append(_('This LINE user is currently bound to "%(partner)s", which was not created '
                               'automatically on '
                               'the first menu tap: please tick "I confirm the rebinding". "%(partner)s" is not '
                               'archived afterwards.', partner=previous.display_name))
            elif plan['previous_shared']:
                items.append(_('"%s", which was created automatically on the first menu tap, is still bound to '
                               'another LINE user: it is not archived.', previous.display_name))
            elif plan['previous_refs']:
                items.append(_('"%(partner)s", which was created automatically on the first menu tap, already has '
                               'data (%(refs)s): it is not archived, please decide what to do with it.',
                               partner=previous.display_name,
                               refs=line_reference_text(self.env, plan['previous_refs'])))
            else:
                logins = line_join(self.env, plan['archive_users'].mapped('login')) or _('no accounts')
                items.append(_('"%(partner)s", which was created automatically on the first menu tap, and its accounts '
                               '(%(logins)s) have no data: they are archived (this can be reverted).',
                               partner=previous.display_name, logins=logins))
        if plan['other_lines']:
            names = self._line_names(plan['other_lines'])
            if self.other_line_action == 'replace':
                items.append(_('The LINE users previously bound to "%(partner)s" (%(names)s) will be unbound.',
                               partner=target.display_name, names=names))
            else:
                items.append(_('The LINE users previously bound to "%(partner)s" (%(names)s) are kept as well; all '
                               'of them keep working.',
                               partner=target.display_name, names=names))
        items.append(_('Who did what and when is recorded on the contact "%s" and in the "Binding History" of this '
                       'LINE user. You can undo it later with "Revert Last Binding".', target.display_name))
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
            raise UserError(_('Please select a contact first.'))
        if plan['blocked']:
            raise UserError(plan['blocked'])
        if plan['needs_confirm'] and not self.confirm_rebind:
            raise UserError(_('This LINE user is currently bound to "%s", which is not a contact created '
                              'automatically on '
                              'the first menu tap. Please tick "I confirm the rebinding" and confirm again.',
                              plan['previous'].display_name))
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
            notes.append(_('Previous LINE users (%s) unbound',
                           self._line_names(plan['other_lines'])))
        if previous != target:
            line_user.bind_partner(target.id)
            notes.append(_('LINE user "%(line)s" bound to "%(partner)s"', line=line_name, partner=target.display_name))
        if plan['create_login']:
            created = target._line_create_portal_account(plan['create_from'])
            log_vals['created_user_id'] = created.id
            notes.append(_('Created LINE account %s (portal access only, no email sent)', created.login))
        if plan['archive_partner']:
            stray = plan['archive_partner']
            if plan['archive_users']:
                plan['archive_users'].write({'active': False})
            stray.write({'active': False})
            log_vals.update(archived_partner_id=stray.id,
                            archived_user_ids=[(6, 0, plan['archive_users'].ids)])
            if plan['archive_users']:
                notes.append(_('Archived "%(partner)s", created automatically on the first menu tap, and its accounts '
                               '%(logins)s', partner=stray.display_name,
                               logins=line_join(self.env, plan['archive_users'].mapped('login'))))
            else:
                notes.append(_('Archived "%s", created automatically on the first menu tap', stray.display_name))
            stray._line_log_note(Markup('<p>%s</p>') % _(
                'This contact was created automatically when LINE user "%(line)s" tapped the menu for the first '
                'time. It was archived after that LINE user was bound to "%(partner)s".',
                line=line_name, partner=target.display_name))
        elif previous and previous != target and plan['previous_auto'] and plan['previous_refs']:
            notes.append(_('The automatically created "%(partner)s" has data (%(refs)s) and was not archived',
                           partner=previous.display_name,
                           refs=line_reference_text(self.env, plan['previous_refs'])))
        log_vals['summary'] = '\n'.join(notes)
        log = self.env['line.bind.log'].sudo().create(log_vals)
        target._line_log_note(Markup('<p>%s</p><ul>%s</ul>') % (
            _('LINE binding (binding log #%s):', log.id),
            Markup('').join(Markup('<li>%s</li>') % note for note in notes)))
        return {'type': 'ir.actions.act_window_close'}
