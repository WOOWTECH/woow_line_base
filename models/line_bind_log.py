# -*- coding: utf-8 -*-
# woow_line_base/models/line_bind_log.py
# 「綁定聯絡人」視窗每次做了什麼（接了哪個 LINE、建了哪個帳號、收掉了哪個），以及還原。
import logging
from collections import defaultdict

from markupsafe import Markup

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

_logger = logging.getLogger(__name__)

# 掃「有沒有資料」時不算資料的參照：帳號本身的群組、公司、偏好設定、登入裝置紀錄、
# 摘要信訂閱、上線狀態、網站訪客追蹤，以及 LINE 客服訪客自己的對應。
BOOKKEEPING_FIELDS = frozenset({
    ('res.groups', 'users'),
    ('res.company', 'user_ids'),
    ('res.users.settings', 'user_id'),
    ('res.device.log', 'user_id'),
    ('res.device', 'user_id'),
    ('digest.digest', 'user_ids'),
    ('digest.tip', 'user_ids'),
    ('bus.presence', 'user_id'),
    ('mail.presence', 'user_id'),
    ('website.visitor', 'partner_id'),
    ('mail.guest', 'line_partner_id'),
})
# 綁定紀錄本身會記下建立、封存了哪些帳號與聯絡人，不能把它當成那些帳號的資料
BOOKKEEPING_MODELS = frozenset({'line.bind.log'})
# 這些表的「建立者」是登入、上線狀態等自動產生的紀錄，不算帳號自己留下的資料；
# 附件另外判斷（網頁資源檔、頭像等欄位圖片不算）。
BOOKKEEPING_CREATORS = frozenset({
    'res.users.log', 'res.device.log', 'res.users.settings', 'res.users.settings.volumes',
    'bus.bus', 'bus.presence', 'mail.presence', 'website.visitor', 'website.track',
    'line.user', 'mail.guest', 'ir.logging', 'ir.attachment',
})


def line_reference_counts(env, partners, users, skip_line_users=None):
    """有哪些紀錄指向這些聯絡人或帳號：{模型: 筆數}，一筆都沒有就是空 dict。

    掃整個資料庫所有存起來的「聯絡人／使用者」欄位（多對一、多對多），加上這些帳號建立的紀錄、
    上傳的附件，以及聯絡人自己頁面上的留言、待辦、附件。不同站裝的模組不同，所以不列清單、全部掃。
    計算欄位（例如 commercial_partner_id）不掃：它的來源欄位已經會被掃到。
    """
    pids = list(partners.ids)
    uids = list(users.ids)
    skip_lines = list(skip_line_users.ids) if skip_line_users else []
    counts = defaultdict(int)
    cr = env.cr

    def add(model_name, query):
        cr.execute(query)
        found = cr.fetchone()[0]
        if found:
            counts[model_name] += found

    relations = [name for name, ids in (('res.partner', pids), ('res.users', uids)) if ids]
    if relations:
        model_fields = env['ir.model.fields'].sudo().search([
            ('relation', 'in', relations), ('store', '=', True),
            ('ttype', 'in', ('many2one', 'many2many')),
        ])
        for model_field in model_fields:
            model_name, field_name = model_field.model, model_field.name
            if (field_name in ('create_uid', 'write_uid')
                    or (model_name, field_name) in BOOKKEEPING_FIELDS
                    or model_name in BOOKKEEPING_MODELS
                    or model_name not in env):
                continue
            model = env[model_name]
            field = model._fields.get(field_name)
            if (model._transient or model._abstract or not model._auto
                    or not field or not field.store or field.compute):
                continue
            ids = pids if field.comodel_name == 'res.partner' else uids
            if field.type == 'many2many':
                add(model_name, SQL('SELECT count(*) FROM %s WHERE %s = ANY(%s)',
                                    SQL.identifier(field.relation), SQL.identifier(field.column2), ids))
                continue
            conditions = [SQL('%s = ANY(%s)', SQL.identifier(field_name), ids)]
            if model_name == 'res.partner' and pids:
                conditions.append(SQL('id != ALL(%s)', pids))
            if model_name == 'res.users' and uids:
                conditions.append(SQL('id != ALL(%s)', uids))
            if model_name == 'line.user' and skip_lines:
                conditions.append(SQL('id != ALL(%s)', skip_lines))
            if model_name == 'mail.followers' and pids:
                # 聯絡人追蹤自己的頁面不算
                conditions.append(SQL("NOT (res_model = 'res.partner' AND res_id = ANY(%s))", pids))
            if model_name == 'discuss.channel.member':
                # 依群組自動加入的頻道（例如所有內部使用者的 #general）不算；在裡面發過的訊息另外算
                group_field = env['discuss.channel']._fields.get('group_ids')
                if group_field and group_field.store:
                    conditions.append(SQL(
                        'NOT EXISTS (SELECT 1 FROM %s WHERE %s = %s.channel_id)',
                        SQL.identifier(group_field.relation), SQL.identifier(group_field.column1),
                        SQL.identifier(model._table)))
            add(model_name, SQL('SELECT count(*) FROM %s WHERE %s',
                                SQL.identifier(model._table), SQL(' AND ').join(conditions)))

    if uids:
        for model_name in env.registry:
            model = env[model_name]
            if (model._transient or model._abstract or not model._auto or not model._log_access
                    or model_name in BOOKKEEPING_CREATORS or model_name in BOOKKEEPING_MODELS):
                continue
            conditions = [SQL('create_uid = ANY(%s)', uids)]
            if model_name == 'res.users':
                conditions.append(SQL('id != ALL(%s)', uids))
            add(model_name, SQL('SELECT count(*) FROM %s WHERE %s',
                                SQL.identifier(model._table), SQL(' AND ').join(conditions)))
        # 上傳的附件（網頁資源檔、欄位圖片不算）
        add('ir.attachment', SQL("""
            SELECT count(*) FROM ir_attachment
             WHERE create_uid = ANY(%s) AND res_field IS NULL
               AND coalesce(res_model, '') != 'ir.ui.view'
               AND coalesce(url, '') NOT LIKE %s""", uids, '/web/assets/%'))

    if pids:
        add('ir.attachment', SQL("""
            SELECT count(*) FROM ir_attachment
             WHERE res_model = 'res.partner' AND res_id = ANY(%s) AND res_field IS NULL
               AND coalesce(create_uid, 0) != ALL(%s)""", pids, uids or [0]))
        if 'mail.message' in env:
            # 聯絡人頁面上的留言和寄出的信（系統自動記的建立／變更紀錄不算）
            add('mail.message', SQL("""
                SELECT count(*) FROM mail_message
                 WHERE model = 'res.partner' AND res_id = ANY(%s)
                   AND message_type IN ('comment', 'email', 'email_outgoing')""", pids))
        if 'mail.activity' in env:
            add('mail.activity', SQL(
                "SELECT count(*) FROM mail_activity WHERE res_model = 'res.partner' AND res_id = ANY(%s)", pids))
    return dict(counts)


def line_join(env, items):
    """把幾個名稱連成一句：中文用「、」，英文用「, 」（分隔符號跟著譯文走）。"""
    text = ''
    for item in items:
        text = env._('%(list)s, %(item)s', list=text, item=item) if text else item
    return text


def line_reference_text(env, counts):
    """{模型: 筆數} → 「訊息 3 筆、討論頻道成員 1 筆」（英文 'Message (3), Channel Member (1)'）"""
    if not counts:
        return ''
    IrModel = env['ir.model'].sudo()
    parts = []
    for model_name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        label = IrModel._get(model_name).name or model_name
        parts.append(env._('%(label)s (%(count)s)', label=label, count=count))
    return line_join(env, parts)


class LineBindLog(models.Model):
    """「綁定聯絡人」視窗的一次操作。還原時照這筆紀錄逐項退回。"""
    _name = 'line.bind.log'
    _description = 'LINE Binding Log'
    _order = 'id desc'
    _rec_name = 'line_user_id'

    line_user_id = fields.Many2one('line.user', string='LINE User', required=True,
                                   ondelete='cascade', index=True, readonly=True)
    partner_id = fields.Many2one('res.partner', string='Bound Contact', ondelete='set null', readonly=True)
    previous_partner_id = fields.Many2one('res.partner', string='Previous Contact', ondelete='set null',
                                          readonly=True)
    previous_bound_at = fields.Datetime('Previous Binding Time', readonly=True)
    previous_email = fields.Char('Previous LINE Email', readonly=True)
    created_user_id = fields.Many2one('res.users', string='Created LINE Account', ondelete='set null',
                                      readonly=True)
    archived_partner_id = fields.Many2one('res.partner', string='Archived Contact', ondelete='set null',
                                          readonly=True)
    # 收掉的帳號都已封存：讀的時候要包含封存的，否則看起來是空的、還原時也找不到
    archived_user_ids = fields.Many2many('res.users', 'line_bind_log_archived_user_rel', 'log_id', 'user_id',
                                         string='Archived Accounts', readonly=True, context={'active_test': False})
    released_line_user_ids = fields.Many2many('line.user', 'line_bind_log_released_line_rel', 'log_id',
                                              'line_user_id', string='Replaced LINE Users', readonly=True)
    summary = fields.Text('What Was Done', readonly=True)
    state = fields.Selection([('done', 'Done'), ('reverted', 'Reverted')], string='Status',
                             default='done', required=True, readonly=True)
    reverted_at = fields.Datetime('Reverted On', readonly=True)
    reverted_uid = fields.Many2one('res.users', string='Reverted By', readonly=True)
    revert_summary = fields.Text('What Was Reverted', readonly=True)

    def _line_revert(self):
        """「還原上一次綁定」：LINE 接回原本的聯絡人、取消封存、接回換掉的舊 LINE、
        刪掉這次建的 LINE 用帳號（只在它還沒有任何資料時；停用會擋住 LINE 登入，所以用刪除）。"""
        self.ensure_one()
        if self.state != 'done':
            raise UserError(_('This binding has already been reverted.'))
        line_user = self.line_user_id.sudo()
        if line_user.partner_id != self.partner_id:
            raise UserError(_('LINE user "%(line)s" has been bound again since then (now bound to "%(now)s"), so '
                              'this binding cannot be reverted.',
                              line=line_user.display_name or line_user.line_user_id,
                              now=line_user.partner_id.display_name or _('no contact')))
        created = self.created_user_id.sudo().with_context(active_test=False).exists()
        if created and not self.env.user.has_group('base.group_erp_manager'):
            raise UserError(_('This binding created a LINE account, and reverting deletes it. Only a user with the '
                              '"Access Rights" administration permission can revert it.'))
        notes = []
        archived_users = self.sudo().with_context(active_test=False).archived_user_ids
        archived_partner = self.archived_partner_id.sudo().with_context(active_test=False)
        if archived_partner:
            archived_partner.write({'active': True})
            notes.append(_('Contact "%s" unarchived', archived_partner.display_name))
        if archived_users:
            archived_users.write({'active': True})
            notes.append(_('Accounts unarchived: %s', line_join(self.env, archived_users.mapped('login'))))
        previous = self.previous_partner_id.sudo().with_context(active_test=False)
        line_user.with_context(skip_email_sync=True).write({
            'partner_id': previous.id or False,
            'bound_at': self.previous_bound_at if previous else False,
            'email': self.previous_email or False,
        })
        line_user._sync_to_mail_guest(previous.id or False)
        line_name = line_user.display_name or line_user.line_user_id
        notes.append(_('LINE user "%(line)s" bound back to "%(partner)s"',
                       line=line_name, partner=previous.display_name) if previous
                     else _('LINE user "%s" is back to having no contact', line_name))
        for other in self.released_line_user_ids.sudo():
            if not other.partner_id and self.partner_id:
                other.bind_partner(self.partner_id.id)
                notes.append(_('Previous LINE user "%s" bound again', other.display_name or other.line_user_id))
        if created:
            refs = line_reference_counts(self.env, self.env['res.partner'], created)
            if refs:
                notes.append(_('LINE account %(login)s already has data (%(refs)s) and was not deleted',
                               login=created.login, refs=line_reference_text(self.env, refs)))
            else:
                login = created.login
                try:
                    with self.env.cr.savepoint():
                        created.unlink()
                    notes.append(_('Deleted the LINE account %s created by this binding', login))
                except Exception:  # noqa: BLE001 — 刪不掉就留著，寫進紀錄讓管理員處理
                    _logger.exception('LINE bind revert: failed to delete account %s', login)
                    notes.append(_('LINE account %s could not be deleted (other records are linked to it) and was '
                                   'kept', login))
        summary = '\n'.join(notes)
        self.write({'state': 'reverted', 'reverted_at': fields.Datetime.now(),
                    'reverted_uid': self.env.uid, 'revert_summary': summary})
        body = Markup('<p>%s</p><ul>%s</ul>') % (
            _('LINE binding reverted (the binding made on %s):', fields.Datetime.to_string(self.create_date)),
            Markup('').join(Markup('<li>%s</li>') % note for note in notes))
        for partner in (self.partner_id | previous).sudo():
            partner._line_log_note(body)
        _logger.info('LINE bind reverted log=%s line=%s: %s', self.id, line_user.line_user_id,
                     summary.replace('\n', '; '))
        return summary
