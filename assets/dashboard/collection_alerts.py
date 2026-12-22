# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
"""Persistent collection incidents. Times are observed sample times, in seconds."""
import json
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from training_window import training_window

THRESHOLD = 180
IDLE_SECONDS = 15 * 60
REPEAT_SECONDS = 10 * 60


def idle_threshold(host, repeat=False):
    return REPEAT_SECONDS if repeat else IDLE_SECONDS


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS soak_repeat (host TEXT PRIMARY KEY, run TEXT NOT NULL, identity TEXT NOT NULL, last_busy REAL, baseline REAL)''')
    db.execute('CREATE TABLE IF NOT EXISTS idle_notified (host TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS idle_wait (host TEXT PRIMARY KEY, identity TEXT, first REAL, last REAL)')
    if 'seconds' not in {r[1] for r in db.execute('PRAGMA table_info(idle_wait)')}:
        db.execute('ALTER TABLE idle_wait ADD COLUMN seconds REAL NOT NULL DEFAULT 0')
        db.execute('DELETE FROM idle_wait')
        db.execute('DELETE FROM idle_notified')
    db.execute("""CREATE TABLE IF NOT EXISTS collection_incidents (
        id INTEGER PRIMARY KEY, host TEXT NOT NULL, name TEXT NOT NULL,
        first REAL NOT NULL, batch REAL NOT NULL, reason TEXT NOT NULL,
        announced INTEGER DEFAULT 0, recovered REAL, recovery_batch REAL)""")
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS one_collection_failure ON collection_incidents(host) WHERE recovered IS NULL')
    db.execute("""CREATE TABLE IF NOT EXISTS collection_alerts (
        id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, items TEXT NOT NULL,
        delivered INTEGER DEFAULT 0, retry_after REAL DEFAULT 0)""")


def observe_idle(db, host, cards, now, boot, error, continuous):
    key = host['id']
    devices = {card['uuid'] for card in cards}
    window = training_window(now, key)
    occupied = {card['uuid'] for card in cards if card['state'] == '占用'}
    if not window:
        db.execute('DELETE FROM soak_repeat WHERE host=?',(key,))
    elif occupied and not error:
        db.execute('DELETE FROM soak_repeat WHERE host=? AND baseline IS NOT NULL',(key,))
        db.execute('UPDATE soak_repeat SET last_busy=? WHERE host=?',(now,key))
    if not window or (not error and len(occupied) >= 2):
        db.execute('DELETE FROM idle_wait WHERE host=?', (key,))
        db.execute('DELETE FROM idle_notified WHERE host=?', (key,))
        return
    if error or not boot or len(devices) != 8 or any(card['state'] != '空闲' for card in cards):
        db.execute('UPDATE idle_wait SET last=NULL WHERE host=?', (key,))
        return
    identity = json.dumps([host.get('address'),boot,sorted(devices),window[0]])
    db.execute('DELETE FROM soak_repeat WHERE host=? AND identity<>?',(key,identity))
    row = db.execute('SELECT identity,first,last,seconds FROM idle_wait WHERE host=?',(key,)).fetchone()
    if row and row[0] == identity:
        first = row[1]
        seconds = row[3]
        if continuous and row[2] is not None and now > row[2]:
            seconds += now-row[2]
        db.execute('UPDATE idle_wait SET last=?,seconds=? WHERE host=?',(now,seconds,key))
    else:
        first = now
        seconds = 0
        db.execute('INSERT OR REPLACE INTO idle_wait(host,identity,first,last,seconds) VALUES(?,?,?,?,0)',(key,identity,first,now))
        db.execute('DELETE FROM idle_notified WHERE host=?',(key,))
    threshold = idle_threshold(key)
    if seconds < threshold:
        return
    if db.execute('INSERT OR IGNORE INTO idle_notified VALUES(?)',(key,)).rowcount:
        item = dict(host=key,name=host.get('name') or key,first=first,end=now,
                    reason=f'八卡实测空闲累计已满 {threshold // 60} 分钟，采集中断期间已暂停计时')
        db.execute('INSERT INTO collection_alerts(at,kind,items) VALUES(?,?,?)',
                   (now,'整机空闲',json.dumps([item],ensure_ascii=False)))


def observe(db, host, error, now, batch):
    key = host['id']
    if error:
        db.execute("""INSERT INTO collection_incidents(host,name,first,batch,reason)
            VALUES(?,?,?,?,?) ON CONFLICT(host) WHERE recovered IS NULL
            DO UPDATE SET reason=excluded.reason""",(key,host.get('name') or key,now,batch,error))
    else:
        db.execute("""DELETE FROM collection_incidents WHERE host=? AND recovered IS NULL
            AND announced=0 AND ?-first<?""",(key,now,THRESHOLD))
        db.execute("""UPDATE collection_incidents SET recovered=?,recovery_batch=?
            WHERE host=? AND recovered IS NULL""",(now,batch,key))


def flush(db, now, monitored):
    """Emit each failing collection cohort once, after all members qualify."""
    db.execute('BEGIN IMMEDIATE')
    groups = defaultdict(list)
    recovered = defaultdict(list)
    for ident,host,name,first,batch,reason,announced,end,end_batch in db.execute(
            'SELECT id,host,name,first,batch,reason,announced,recovered,recovery_batch FROM collection_incidents'):
        item = dict(host=host,name=name,first=first,end=end,reason=reason)
        if end is not None:
            recovered[end_batch].append((ident,item))
        elif host in monitored and not announced:
            groups[batch].append((ident,item))

    def save(kind, entries):
        db.execute('INSERT INTO collection_alerts(at,kind,items) VALUES(?,?,?)',
                   (now,kind,json.dumps([item for _,item in entries],ensure_ascii=False)))

    for entries in groups.values():
        if all(now-item['first']>=THRESHOLD for _,item in entries):
            save('故障',entries)
            db.executemany('UPDATE collection_incidents SET announced=1 WHERE id=?',[(i,) for i,_ in entries])
    for entries in recovered.values():
        save('恢复',entries)
        db.executemany('DELETE FROM collection_incidents WHERE id=?',[(i,) for i,_ in entries])
    db.commit()


def view(db):
    active = [dict(host=h,name=n,first=t,reason=r) for h,n,t,r in db.execute(
        'SELECT host,name,first,reason FROM collection_incidents WHERE announced=1 AND recovered IS NULL ORDER BY first,host')]
    recent = [dict(id=i,at=t,kind=k,items=json.loads(items)) for i,t,k,items in db.execute(
        'SELECT id,at,kind,items FROM collection_alerts ORDER BY id DESC LIMIT 30')]
    return dict(active=active,recent=recent)


def notify(ident,kind,items):
    title = f'{kind} · {len(items)} 台' if kind=='整机空闲' else f'设备采集{kind} · {len(items)} 台'
    lines = []
    for item in items:
        if kind=='恢复':
            minutes,seconds = divmod(int(item['end']-item['first']),60)
            detail = f'中断 {minutes} 分 {seconds} 秒'
        else:
            detail = item['reason']
        lines.append(f"{item['host']}：{detail}")
    result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
        Path(__file__).with_name('collection-toast.ps1').read_text(encoding='utf-8-sig')],
        input=json.dumps(dict(id=ident,title=title,body='；'.join(lines)),ensure_ascii=True).encode('ascii'),
        capture_output=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
    return result.returncode==0


def deliver(db_path):
    while True:
        try:
            with closing(sqlite3.connect(db_path)) as db:
                row = db.execute('SELECT id,kind,items FROM collection_alerts WHERE delivered=0 AND retry_after<=? ORDER BY id LIMIT 1',(time.time(),)).fetchone()
                if row:
                    ident,kind,items=row
                    db.execute('UPDATE collection_alerts SET retry_after=? WHERE id=?',(time.time()+60,ident))
                    db.commit()
                    if notify(ident,kind,json.loads(items)):
                        db.execute('UPDATE collection_alerts SET delivered=1 WHERE id=?',(ident,))
                        db.commit()
        except Exception as exc:
            print('桌面通知投递失败',type(exc).__name__,file=sys.stderr,flush=True)
        time.sleep(3)
