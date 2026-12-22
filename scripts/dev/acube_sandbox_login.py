#!/usr/bin/env python3
"""Type the A-Cube SANDBOX login into the private test container (scripts/dev/acube_sandbox_env.sh).

    docker exec -it nc_acube_odoo python3 /opt/nc-dev/acube_sandbox_login.py          ask, check, keep
    docker exec -it nc_acube_odoo python3 /opt/nc-dev/acube_sandbox_login.py --clear  forget

The password is not echoed. Both values are checked against A-Cube's SANDBOX first and are kept only if it accepts
them, in a file on a memory-only volume (tmpfs, mode 0600): never on disk, in an image, an environment variable, a
command line, a database or a log. They survive a restart of Odoo and are gone when the stack is taken down
or Docker stops. Neither they nor the token is ever printed.
"""
import getpass
import json
import os
import re
import sys

import requests

LOGIN = 'https://common.api.acubeapi.com/login'
API = 'https://ae-sandbox.api.acubeapi.com'
TARGET = os.environ.get('NC_ACUBE_ACCOUNT_FILE_SANDBOX', '/run/nc-acube/sandbox.json')


BINDINGS = os.environ.get('NC_ACUBE_BINDINGS_FILE_SANDBOX', '/run/nc-acube/bindings.json')


def on_tmpfs(path):
    folder = os.path.realpath(os.path.dirname(path))
    with open('/proc/mounts', encoding='utf-8') as mounts:
        return any(line.split()[1] == folder and line.split()[2] == 'tmpfs' for line in mounts)


def entities_of(answer):
    if isinstance(answer, dict):
        answer = answer.get('hydra:member', answer.get('member'))
    return [item for item in answer if isinstance(item, dict)] if isinstance(answer, list) else None


def binding(database, tin, entity):
    """The assignment names THIS database (its uuid, not just its name) and its first company."""
    import psycopg2

    with psycopg2.connect(host=os.environ['HOST'], user=os.environ['USER'], password=os.environ['PASSWORD'],
                          dbname=database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT value FROM ir_config_parameter WHERE key = 'database.uuid'")
        uuid = cursor.fetchone()[0]
        cursor.execute('SELECT min(id) FROM res_company')
        return {'uuid': uuid, 'companies': {str(cursor.fetchone()[0]): {'tin': tin, 'entities': [entity]}}}


def main():
    if '--clear' in sys.argv:
        if os.path.exists(TARGET):
            os.remove(TARGET)
        print('Forgotten.')
        return 0
    if not on_tmpfs(TARGET):
        print('REFUSING: %s is not in memory (tmpfs); nothing was asked.' % os.path.dirname(TARGET))
        return 2
    if not sys.stdin.isatty():
        print('REFUSING: run this in a terminal (docker exec -it); without one the password would be visible.')
        return 2
    tenants = os.environ.get('NC_ACUBE_SANDBOX_TENANTS', '').split(',')
    wanted = [tuple(pair.split('=', 1)) for pair in tenants if '=' in pair]
    print('A-Cube SANDBOX login. The password is not shown while you type.')
    email = input('E-mail: ').strip()
    password = getpass.getpass('Password: ')
    if not email or not password:
        print('Nothing entered; nothing kept.')
        return 1
    try:
        answer = requests.post(LOGIN, json={'email': email, 'password': password, 'environment': 'sandbox'},
                               headers={'Accept': 'application/json'}, timeout=30, allow_redirects=False)
    except requests.RequestException as exc:
        print('A-Cube could not be reached (%s); nothing kept.' % type(exc).__name__)
        return 1
    print('Login: HTTP %s' % answer.status_code)
    try:
        token = answer.json().get('token') if answer.status_code == 200 else None
    except (ValueError, AttributeError):
        token = None
    if not token:
        print('A-Cube did not accept this login; nothing kept. Run the command again to retry.')
        return 1
    try:
        listed = requests.get(API + '/legal-entities', timeout=30, allow_redirects=False,
                              headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
    except requests.RequestException as exc:
        print('The UAE API could not be reached (%s); nothing kept.' % type(exc).__name__)
        return 1
    print('UAE Sandbox API: HTTP %s' % listed.status_code)
    if listed.status_code != 200:
        print('The login works but this account cannot open the UAE API; nothing kept.')
        return 1
    try:
        found = entities_of(listed.json())
    except ValueError:
        found = None
    assigned = {}
    for item in found or []:
        shown = [str(item.get(key) or '') for key in ('tin', 'status', 'uuid')]
        print('  legal entity: TIN %s, %s, %s' % tuple(re.sub(r'[^\w-]', '?', value) for value in shown))
        for database, tin in wanted:
            if tin == str(item.get('tin')) and item.get('uuid'):
                assigned[database] = binding(database, tin, str(item['uuid']))
    missing = [database for database, _tin in wanted if database not in assigned]
    if missing:
        print('WARNING: A-Cube lists no legal entity for: %s' % ', '.join(missing))
    # which company a database is, decided on the server (lib/acube.py): no secret, but only the operator's to say
    with open(BINDINGS, 'w', encoding='utf-8') as out:
        json.dump(assigned, out)
    temporary = TARGET + '.new'
    if os.path.exists(temporary):
        os.remove(temporary)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as out:
        json.dump({'email': email, 'password': password}, out)
    os.replace(temporary, TARGET)
    print('Kept in memory of this container only. You can close this terminal.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print('\nCancelled; nothing kept.')
        sys.exit(1)
