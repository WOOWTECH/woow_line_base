# -*- coding: utf-8 -*-
# woow_line_base/__manifest__.py
{
    'name': 'WOOW LINE Base',
    'version': '18.0.3.4.1',
    'category': 'Marketing',
    'summary': 'LINE foundation layer: unified API client and user identity',
    'description': """
        WOOW LINE Base
        ===============
        Foundation module for LINE platform integration. It provides:
        - A unified LINE Messaging API client (global and per-channel credentials)
        - A LINE user identity model (line.user), loosely linked to contacts
    """,
    'author': 'WOOWTECH',
    'website': 'https://woowtech.io',
    'license': 'LGPL-3',
    'depends': ['base'],
    'external_dependencies': {
        'python': ['requests'],
    },
    'data': [
        'security/line_security.xml',
        'security/ir.model.access.csv',
        'data/ir_config_parameter.xml',
        'wizard/line_bind_partner_wizard_views.xml',
        'views/line_user_views.xml',
        'views/line_bind_log_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
    ],
    'post_init_hook': '_post_init_hook',
    'application': True,
    'installable': True,
    'auto_install': False,
}
