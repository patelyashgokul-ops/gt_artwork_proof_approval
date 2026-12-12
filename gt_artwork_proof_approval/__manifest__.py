{
    'name': 'Artwork Proof Approval',
    'version': '20.0.1.0.0',
    'summary': 'Secure artwork approval, production controls, notifications and approval certificates',
    'description': (
        'Track artwork versions from sales order to production. Invite named portal reviewers, '
        'record corrections and approvals, and release verified files for manufacturing. '
        'Monitor deadlines, production holds and notification failures from the dashboard.'
    ),
    'author': 'Golok Technology',
    'maintainer': 'Golok Technology',
    'website': 'mailto:patelyash.gokul@gmail.com',
    'live_test_url': 'mailto:patelyash.gokul@gmail.com?subject=Schedule%20Demo%20-%20Artwork%20Proof%20Approval',
    'category': 'Sales',
    'license': 'OPL-1',
    'price': 149.0,
    'currency': 'USD',
    'depends': ['mail', 'sale_management', 'portal', 'sale_mrp'],
    'external_dependencies': {'python': ['Pillow', 'pypdf']},
    'data': [
        'security/groups.xml', 'security/ir.access.csv',
        'security/rules.xml', 'data/sequence.xml',
        'views/artwork_views.xml', 'views/configuration_views.xml',
        'wizard/upload_views.xml', 'views/menus.xml',
        'views/review_views.xml', 'views/portal_templates.xml',
        'security/production_rules.xml', 'views/integration_views.xml',
        'security/notification_rules.xml', 'data/notifications.xml',
        'reports/artwork_reports.xml', 'views/notification_views.xml', 'views/report_views.xml',
    ],
    'assets': {'web.assets_backend': ['gt_artwork_proof_approval/static/src/dashboard/*']},
    'application': True,
    'installable': True,
}


