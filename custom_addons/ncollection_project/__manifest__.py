# pylint: disable=manifest-required-author
{
    'name': 'NCollection Project',
    'version': '19.0.1.0.0',
    'category': 'Services/Project',
    'summary': 'Schedule (Gantt) by person, timesheet validation and project margins on Odoo\'s own Project',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # A companion of Project (ncollection_subscription/models/companions.py): every tenant that has Project gets it, and
    # with it Odoo's own Timesheets. In no plan, and never auto_install: it would pull Timesheets in on its own.
    'depends': ['project', 'project_account', 'hr_timesheet'],
    'data': [
        'views/project_task_views.xml',
        'views/hr_timesheet_views.xml',
        'views/project_margin_views.xml',
    ],
    'assets': {
        'web.assets_backend': ['ncollection_project/static/src/gantt/*'],
    },
}
