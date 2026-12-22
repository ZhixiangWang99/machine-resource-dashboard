# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
"""Durable per-host task observations. Only adjacent successful observations accrue time."""
from collections import defaultdict
import hashlib
import json
from pathlib import PurePosixPath
import shlex

UNKNOWN = '未识别'


def task_name(command, fallback):
    try:
        args = shlex.split(command or '')[:128]
    except ValueError:
        args = []
    if args:
        for i, token in enumerate(args):
            if token == '-m' and i+1 < len(args):
                return args[i+1][:180]
            if token.endswith(('.py','.sh')):
                return PurePosixPath(token).name[:180]
        return PurePosixPath(args[0]).name[:180] or fallback
    return fallback or '未知任务'


def jobs(cards):
    result = {}
    for card in cards:
        if card['state'] != '占用':
            continue
        processes = card['processes'] or [dict(employee=UNKNOWN,task='',name='未报告进程',cwd=None,pid=None)]
        for p in processes:
            title = task_name(p.get('task'), p.get('name'))
            owner = p.get('employee') or UNKNOWN
            # Group workers of the same named workload within a working directory.
            signature = json.dumps([owner,title,p.get('cwd')],ensure_ascii=False)
            key = hashlib.sha256(signature.encode()).hexdigest()
            j = result.setdefault(key,dict(owner=owner,title=title,cwd=p.get('cwd'),devices=set(),pids=set()))
            j['devices'].add(str(card['display_id'] if 'display_id' in card else card['id']))
            if p.get('pid') is not None:
                j['pids'].add(p['pid'])
    return result


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS task_usage (
        id INTEGER PRIMARY KEY, host TEXT, machine TEXT, environment TEXT, signature TEXT,
        owner TEXT, title TEXT, devices TEXT, pids TEXT, start REAL, last REAL,
        seconds REAL DEFAULT 0, active INTEGER DEFAULT 1)""")
    if 'cwd' not in {row[1] for row in conn.execute('PRAGMA table_info(task_usage)')}:
        conn.execute('ALTER TABLE task_usage ADD COLUMN cwd TEXT')
        # Only restore values that exactly reproduce the original task signature.
        for title,signature in conn.execute('SELECT DISTINCT title,signature FROM task_usage WHERE owner=?',(UNKNOWN,)).fetchall():
            for candidate in ('/root',None):
                encoded=json.dumps([UNKNOWN,title,candidate],ensure_ascii=False).encode()
                if hashlib.sha256(encoded).hexdigest()==signature:
                    conn.execute('UPDATE task_usage SET cwd=? WHERE owner=? AND signature=?',
                                 (candidate or '',UNKNOWN,signature))
    conn.execute('CREATE INDEX IF NOT EXISTS missing_task_path ON task_usage(signature) WHERE cwd IS NULL')
    conn.execute('CREATE INDEX IF NOT EXISTS task_usage_time ON task_usage(last)')
    conn.execute('CREATE INDEX IF NOT EXISTS task_usage_host ON task_usage(host,active)')
    conn.execute('UPDATE task_usage SET active=0 WHERE active=1')


def record(conn, host, cards, now, continuous):
    current = jobs(cards)
    old = {key:(row_id,dev,pids,last) for row_id,key,dev,pids,last in conn.execute(
        'SELECT id,signature,devices,pids,last FROM task_usage WHERE host=? AND active=1',(host['id'],))}
    conn.execute('UPDATE task_usage SET active=0 WHERE host=? AND active=1',(host['id'],))
    for key,j in current.items():
        dev = json.dumps(sorted(j['devices']))
        pids = json.dumps(sorted(j['pids']))
        # The signature includes the exact original cwd, owner and task name.
        if j['cwd']:
            conn.execute('UPDATE task_usage SET cwd=? WHERE signature=? AND cwd IS NULL',(j['cwd'],key))
        previous = old.get(key)
        if continuous and previous and previous[1] == dev and previous[2] == pids:
            conn.execute('UPDATE task_usage SET active=1,last=?,seconds=seconds+? WHERE id=?',
                         (now,now-previous[3],previous[0]))
        else:
            conn.execute("""INSERT INTO task_usage(host,machine,environment,signature,owner,title,devices,pids,start,last,cwd)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(host['id'],host.get('name') or host['id'],host['environment'],
                key,j['owner'],j['title'],dev,pids,now,now,j['cwd'] or ''))

def leaderboard(conn, start, end, environment='', host_ids=None):
    """Rank identified owners and unassigned task names by observed wall time."""
    sql = 'SELECT owner,title,host,devices,start,last FROM task_usage WHERE last>? AND start<? AND last>start'
    args = [start,end]
    if host_ids is not None:
        sql += ' AND host IN (SELECT value FROM json_each(?))'
        args.append(json.dumps(host_ids))
    if environment:
        sql += ' AND environment=?'
        args.append(environment)
    last_group = {}
    last_device = {}
    seconds = defaultdict(float)
    card_seconds = defaultdict(float)
    for owner,title,host,devices,a,b in conn.execute(sql+' ORDER BY start',args):
        a,b = max(a,start),min(b,end)
        owner = owner or UNKNOWN
        group = (owner, (title or '未知任务') if owner == UNKNOWN else '')
        seconds[group] += max(0,b-max(a,last_group.get(group,a)))
        last_group[group] = max(b,last_group.get(group,b))
        for device in json.loads(devices):
            key = (group,host,device)
            card_seconds[group] += max(0,b-max(a,last_device.get(key,a)))
            last_device[key] = max(b,last_device.get(key,b))
    rows = [dict(owner=k[0],task=k[1],seconds=v,card_hours=card_seconds[k]/3600) for k,v in seconds.items()]
    return sorted(rows,key=lambda r:(-r['seconds'],r['owner']==UNKNOWN,r['owner'],r['task']))
