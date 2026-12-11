{
    'name': 'Artwork Proof Approval',
    'version': '20.0.1.0.0',
    'summary': 'Private artwork files, immutable submissions and version history',
    'author': 'Golok Technology',
    'maintainer': 'Golok Technology',
    'website': 'mailto:patelyash.gokul@gmail.com',
    'category': 'Sales',
    'license': 'OPL-1',
    'price': 149.0,
    'currency': 'USD',
    'depends': ['mail', 'sale_management'],
    'external_dependencies': {'python': ['PIL', 'pypdf']},
    'data': [
        'security/groups.xml', 'security/ir.model.access.csv',
        'security/rules.xml', 'data/sequence.xml',
        'views/artwork_views.xml', 'views/configuration_views.xml',
        'wizard/upload_views.xml', 'views/menus.xml',
    ],
    'application': True,
    'installable': True,
}

