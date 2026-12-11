{
    'name': 'Artwork Proof Approval',
    'version': '20.0.2.0.0',
    'summary': 'Private artwork files, immutable submissions and version history',
    'author': 'Golok Technology',
    'maintainer': 'Golok Technology',
    'website': 'mailto:patelyash.gokul@gmail.com',
    'category': 'Sales',
    'license': 'OPL-1',
    'price': 149.0,
    'currency': 'USD',
    'depends': ['mail', 'sale_management', 'portal'],
    'external_dependencies': {'python': ['Pillow', 'pypdf']},
    'data': [
        'security/groups.xml', 'security/ir.access.csv',
        'security/rules.xml', 'data/sequence.xml',
        'views/artwork_views.xml', 'views/configuration_views.xml',
        'wizard/upload_views.xml', 'views/menus.xml',
        'views/review_views.xml', 'views/portal_templates.xml',
    ],
    'application': True,
    'installable': True,
}


