# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
"""Daily device occupancy, in the fixed UTC+8 reporting timezone."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json

ZONE = timezone(timedelta(hours=8))


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS device_spans (
        host TEXT, machine TEXT, env TEXT, device TEXT, uuid TEXT, state TEXT,
        start REAL, end REAL, PRIMARY KEY(host,uuid,start))""")
    conn.execute('CREATE INDEX IF NOT EXISTS device_spans_end ON device_spans(end)')
    conn.execute('CREATE INDEX IF NOT EXISTS device_spans_extend ON device_spans(host,uuid,end)')


def record(conn, host, prev, cards, now):
    prior = {d['uuid']:d for d in prev['cards']}
    for card in cards:
        old = prior.get(card['uuid'])
        state = card['state']
        if not old or old['state'] != state or state not in ('占用','空闲'):
            continue
        start = prev['time']
        device = str(card.get('display_id',card['id']))
        name = host.get('name') or host['id']
        args = (host['id'],name,host['environment'],device,card['uuid'],state)
        changed = conn.execute("""UPDATE device_spans SET end=?
            WHERE host=? AND machine=? AND env=? AND device=? AND uuid=? AND state=? AND end=?""",
            (now,*args,start)).rowcount
        if not changed:
            conn.execute('INSERT INTO device_spans VALUES(?,?,?,?,?,?,?,?)',(*args,start,now))


def daily(conn, day, environment, current):
    day_start = datetime.combine(date.fromisoformat(day),datetime.min.time(),tzinfo=ZONE).timestamp()
    day_end = day_start+86400
    lanes = defaultdict(lambda:defaultdict(list))
    for h in current:
        if not environment or h['environment']==environment:
            devices=lanes[(h['environment'],h['id'],h['name'])]
            for device in h['cards']:
                devices[str(device.get('display_id',device['id']))]
    def collect(table,cols,a,b,envcol):
        sql=f'SELECT {cols} FROM {table} WHERE {b}>? AND {a}<?'
        sql+=' AND host IN (SELECT value FROM json_each(?))'
        args=[day_start,day_end,json.dumps([h['id'] for h in current])]
        if environment:
            sql+=' AND '+envcol+'=?'
            args.append(environment)
        return conn.execute(sql,args)
    def add(env,host,name,device,state,a,b):
        start,end=max(day_start,a),min(day_end,b)
        if start<end:
            lanes[(env,host,name)][device].append((start,end,state))
    for host,name,env,device,state,a,b in collect('device_spans','host,machine,env,device,state,start,end','start','end','env'):
        add(env,host,name,device,state,a,b)
    # Existing job records establish occupancy before device-state history was introduced.
    task_events = defaultdict(lambda:defaultdict(Counter))
    for host,name,env,devices,a,b,owner,title,cwd in collect('task_usage','host,machine,environment,devices,start,last,owner,title,cwd','start','last','environment'):
        for device in json.loads(devices):
            add(env,host,name,device,'占用',a,b)
            lo,hi=max(day_start,a),min(day_end,b)
            if lo<hi:
                events=task_events[(env,host,name,device)]
                task=(owner or '未识别',title or '未知任务')
                if cwd:
                    task += (cwd,)
                events[lo][task]+=1
                events[hi][task]-=1
    items=[]
    for (env,host,name),devices in sorted(lanes.items()):
        rows=[]
        for device,spans in sorted(devices.items(),key=lambda item:(not item[0].isdigit(),int(item[0]) if item[0].isdigit() else item[0])):
            merged=[]
            for a,b,state in sorted(spans):
                if merged and merged[-1][2]==state and a<=merged[-1][1]:
                    merged[-1][1]=max(merged[-1][1],b)
                else:
                    merged.append([a,b,state])
            events=task_events.get((env,host,name,device),{})
            changes=iter(sorted(events))
            boundary=next(changes,None)
            active=Counter()
            display=[]
            for a,b,state in merged:
                cursor=a
                while boundary is not None and boundary<b:
                    if cursor<boundary:
                        display.append([cursor,boundary,state,sorted(active)])
                    active.update(events[boundary])
                    active=+active
                    cursor=max(cursor,boundary)
                    boundary=next(changes,None)
                display.append([cursor,b,state,sorted(active)])
            rows.append(dict(device=device,spans=display))
        items.append(dict(host=host,name=name,environment=env,devices=rows))
    return dict(start=day_start,end=day_end,hosts=items)
