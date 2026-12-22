# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import argparse
import base64
import shlex
import zlib
import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
import collection_alerts
import usage_records
import timeline

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'infra-workbench'))
from backend.core import parse_npu

PROBE = (ROOT / 'infra-workbench/backend/remote_probe.py').read_bytes()
PROBE_WIRE = base64.b64encode(zlib.compress(PROBE))
# Wait for each short line to reach the host before sending the next one.
PROBE_RECEIVER = """import base64,sys,zlib
parts=[]
for line in sys.stdin.buffer:
    parts.append(line.strip())
    print('OK',flush=True)
exec(compile(zlib.decompress(base64.b64decode(b''.join(parts))),'<device-probe>','exec'))
"""
INTERVAL = 30
MAX_GAP = 90
UNASSIGNED = '未识别'
SHARED = '共享或部分未识别'


def inventory(path):
    rows = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(rows, list):
        raise ValueError('机器清单应为数组')
    hosts = {}
    for row in rows:
        for key in ('id', 'environment', 'address', 'user'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError('缺少字段 ' + key)
        if not re.fullmatch(r'[A-Za-z0-9_-]+', row['id']) or row['id'] in hosts:
            raise ValueError('机器 ID 无效或重复')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:%_-]*', row['address']):
            raise ValueError('主机地址无效')
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', row['user']):
            raise ValueError('登录账号无效')
        if not 1 <= int(row.get('port', 22)) <= 65535:
            raise ValueError('SSH 端口无效')
        if row.get('auth', 'key') not in ('key', 'password'):
            raise ValueError('auth 仅支持 key 或 password')
        if row.get('enabled', True):
            hosts[row['id']] = row
    return hosts


def normalize(raw):
    if raw['metrics']['code'] != 0:
        raise ValueError('设备查询失败或缺少驱动工具')
    if raw['kind'] == 'NPU':
        cards = parse_npu(raw['metrics']['out'])
    else:
        raise ValueError('仅支持昇腾 NPU')
    for card in cards:
        owners = set()
        for proc in card['processes']:
            detail = raw['process_details'].get(str(proc['pid']), {})
            cwd = detail.get('cwd') if detail.get('identity_verified') else None
            found = set(re.findall(r'(?:^|/)([A-Za-z][0-9]{8})(?=/|$)', cwd or ''))
            employee = found.pop().lower() if len(found) == 1 else UNASSIGNED
            owners.add(employee)
            proc.update(employee=employee, cwd=cwd, task=(detail.get('command') if detail.get('identity_verified') else None) or proc['name'])
        if owners and not card['processes_known']:
            owners.add(UNASSIGNED)
        util = card['utilization']
        if owners or (util is not None and 0 < util <= 100):
            state = '占用'
        elif card['processes_known'] and util == 0 and str(card['health']).lower() != 'alarm':
            state = '空闲'
        else:
            state = '未知'
        card.update(state=state, owner=next(iter(owners)) if len(owners) == 1 else SHARED if owners else UNASSIGNED)
    return cards


class ProbeTransferError(ValueError):
    """The SSH session authenticated but the probe or its reply was interrupted."""


def probe(host):
    port = int(host.get('port', 22))
    probe_flags = ' --skip-cmdline' if host.get('skip_cmdline', True) else ''
    if host.get('auth') == 'password':
        import paramiko
        import keyring
        password = keyring.get_password('MachineBoardShare', host['id'])
        if not password:
            raise ValueError('请先设置本机凭据')
        with paramiko.SSHClient() as client:
            client.load_system_host_keys(str(Path.home() / '.ssh/known_hosts'))
            client.connect(host['address'], port, host['user'], password=password,
                           allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=10, auth_timeout=10)
            try:
                if host.get('probe_transfer') == 'paced':
                    stdin, stdout, stderr = client.exec_command('python3 -c '+shlex.quote(PROBE_RECEIVER)+probe_flags, timeout=20)
                    for offset in range(0,len(PROBE_WIRE),512):
                        stdin.write(PROBE_WIRE[offset:offset+512]+b'\n')
                        if stdout.readline().strip() != 'OK':
                            raise ValueError('采集探针分段传输未确认')
                    stdout.channel.settimeout(60)
                else:
                    stdin, stdout, stderr = client.exec_command('python3 -'+probe_flags, timeout=60)
                    stdin.write(PROBE)
                stdin.channel.shutdown_write()
                output = stdout.read().decode('utf-8', 'replace')
                if stdout.channel.recv_exit_status():
                    raise ProbeTransferError('远端 Python 采集失败')
            except (OSError, EOFError, paramiko.SSHException) as exc:
                raise ProbeTransferError('采集探针传输中断：'+type(exc).__name__) from exc
    else:
        args = ['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=10', '-p', str(port)]
        if host.get('key_file'):
            args.extend(['-i', str(Path(host['key_file']).expanduser())])
        result = subprocess.run([*args, host['user']+'@'+host['address'], 'python3 -'+probe_flags], input=PROBE,
                                capture_output=True, timeout=75)
        if result.returncode:
            raise ValueError('SSH 或远端 Python 失败，请检查 VPN、主机指纹及凭据')
        output = result.stdout.decode('utf-8', 'replace')
    payload = next((line[9:] for line in reversed(output.splitlines()) if line.startswith('IWB_JSON:')), None)
    if payload is None:
        raise ProbeTransferError('采集器未返回设备数据')
    try:
        raw = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ProbeTransferError('采集结果传输不完整') from exc
    return raw.get('boot_id'), normalize(raw)


class Monitor:
    def __init__(self, config, db):
        self.config, self.db = config, db
        self.lock = threading.RLock()
        self.hosts, self.samples = {}, {}
        self.config_error = ''
        with closing(sqlite3.connect(db)) as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE IF NOT EXISTS intervals (start REAL, end REAL, env TEXT, host TEXT, counts TEXT)')
            conn.execute('CREATE INDEX IF NOT EXISTS intervals_end ON intervals(end)')
            conn.execute('CREATE TABLE IF NOT EXISTS samples (host TEXT, at REAL, status TEXT)')
            if 'note' not in {row[1] for row in conn.execute('PRAGMA table_info(samples)')}:
                conn.execute('ALTER TABLE samples ADD COLUMN note TEXT')
            conn.execute('CREATE INDEX IF NOT EXISTS samples_host_time ON samples(host,at)')
            conn.execute('CREATE INDEX IF NOT EXISTS samples_time ON samples(at)')
            collection_alerts.initialize(conn)
            usage_records.initialize(conn)
            timeline.initialize(conn)
            conn.commit()

    def reload(self):
        try:
            hosts = inventory(self.config)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            with self.lock:
                self.config_error = '机器清单读取失败：' + type(exc).__name__
            return
        with self.lock:
            changed = [key for key in self.hosts if hosts.get(key) != self.hosts[key]]
            if changed:
                with closing(sqlite3.connect(self.db)) as conn:
                    conn.executemany('DELETE FROM soak_repeat WHERE host=?',[(key,) for key in changed])
                    conn.executemany('DELETE FROM idle_wait WHERE host=?',[(key,) for key in changed])
                    conn.executemany('DELETE FROM collection_incidents WHERE host=? AND recovered IS NULL',[(key,) for key in changed])
                    conn.executemany('UPDATE task_usage SET active=0 WHERE host=? AND active=1', [(key,) for key in changed])
                    conn.commit()
            self.samples = {k:v for k,v in self.samples.items() if hosts.get(k) == self.hosts.get(k)}
            self.hosts, self.config_error = hosts, ''

    def collect(self, host, batch=None):
        key = host['id']
        with self.lock:
            previous = self.samples.get(key, {})
            paced = host.get('probe_transfer') == 'paced' or previous.get('paced', False)
        started = time.time()
        retried = False
        try:
            try:
                boot, cards = probe(dict(host, probe_transfer='paced') if paced else host)
            except ProbeTransferError:
                if paced or host.get('auth') != 'password':
                    raise
                retried = True
                started = time.time()
                boot, cards = probe(dict(host, probe_transfer='paced'))
                paced = True
            error = ''
        except Exception as exc:
            boot, cards = None, []
            error = str(exc) if isinstance(exc, ValueError) else '采集失败：' + type(exc).__name__
        with self.lock:
            key = host['id']
            if self.hosts.get(key) != host:
                return
            prev = self.samples.get(key)
            now = time.time()
            if now - started >= MAX_GAP:
                error = '采集超时'
            sample = dict(time=now, boot=boot, cards=cards, error=error, paced=paced)
            self.samples[key] = sample
            continuous = bool(not error and prev and not prev['error'] and boot and boot == prev['boot'] and 0 < now-prev['time'] <= MAX_GAP)
            with closing(sqlite3.connect(self.db)) as conn:
                collection_alerts.observe(conn,host,error,now,now if batch is None else batch)
                usage_records.record(conn,host,[] if error else cards,now,continuous)
                if continuous:
                    timeline.record(conn,host,prev,cards,now)
                collection_alerts.observe_idle(conn,host,cards,now,boot,error,continuous)
                note = ('分段重试失败' if error else '自动切换分段传输成功') if retried else None
                conn.execute('INSERT INTO samples(host,at,status,note) VALUES (?,?,?,?)',
                             (key, now, error or '在线', note))
                conn.execute('DELETE FROM samples WHERE at<?', (now - 7*86400,))
                conn.commit()
            if not continuous:
                return
            # Charge only matching endpoints, once per stable logical device.
            prior = {d['uuid']:d for d in prev['cards']}
            counts = {}
            for d in cards:
                old = prior.get(d['uuid'])
                if old and old['state'] == d['state'] == '占用' and old['owner'] == d['owner']:
                    counts[d['owner']] = counts.get(d['owner'], 0) + 1
            if counts:
                with closing(sqlite3.connect(self.db)) as conn:
                    conn.execute('INSERT INTO intervals VALUES (?,?,?,?,?)',
                                 (prev['time'], now, host['environment'], key, json.dumps(counts)))
                    conn.commit()

    def run(self):
        pending = {}
        if sys.platform == 'win32':
            threading.Thread(target=collection_alerts.deliver,args=(self.db,),daemon=True).start()
        with ThreadPoolExecutor(max_workers=12) as pool:
            while True:
                self.reload()
                with self.lock:
                    hosts = self.hosts.copy()
                for key, job in list(pending.items()):
                    if job.done():
                        try:
                            job.result()
                        except Exception as exc:
                            print('采集记录失败', key, type(exc).__name__, file=sys.stderr, flush=True)
                        del pending[key]
                with closing(sqlite3.connect(self.db)) as alerts_db:
                    collection_alerts.flush(alerts_db,time.time(),hosts)
                batch = time.time()
                for key, host in hosts.items():
                    if key not in pending:
                        pending[key] = pool.submit(self.collect, host, batch)
                time.sleep(INTERVAL)

    def snapshot(self):
        now = time.time()
        with self.lock:
            items = []
            for key, host in self.hosts.items():
                s = self.samples.get(key, {})
                fresh = bool(s and not s['error'] and 0 <= now-s['time'] <= MAX_GAP)
                items.append(dict(id=key, name=host.get('name') or key, environment=host['environment'],
                                  time=s.get('time'), cards=s['cards'] if fresh else [],
                                  status='在线' if fresh else s.get('error') or ('采样过期' if s else '等待采集')))
            return dict(hosts=items, error=self.config_error, now=now)

    def monitored_ids(self):
        with self.lock:
            return tuple(self.hosts)

    def history(self, days):
        scope = json.dumps(self.monitored_ids())
        now = time.time()
        start = now - days * 86400
        totals = defaultdict(float)
        pending = defaultdict(deque)
        active = defaultdict(list)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('BEGIN')
            # Include observations at both original endpoints even for a clipped interval.
            for host,env,a,b,devices,owner,title in conn.execute(
                    'SELECT host,environment,start,last,devices,owner,title FROM task_usage '
                    'WHERE last>=? AND start<=? AND host IN (SELECT value FROM json_each(?)) ORDER BY start',(start-MAX_GAP,now+MAX_GAP,scope)):
                pending[host,env].append((a,b,json.loads(devices),owner,title))
            for a,b,env,host,counts in conn.execute(
                    'SELECT start,end,env,host,counts FROM intervals WHERE end>? AND start<? AND host IN (SELECT value FROM json_each(?)) ORDER BY start',(start,now,scope)):
                duration = (min(b,now)-max(a,start))/3600
                for owner,n in json.loads(counts).items():
                    if owner != UNASSIGNED:
                        totals[env,owner,None] += duration*n
                        continue
                    key = host,env
                    rows,queue = active[key],pending[key]
                    while queue and queue[0][0]<=b:
                        rows.append(queue.popleft())
                    rows[:] = [row for row in rows if row[1]>=a]
                    def device_tasks(stamp):
                        found = defaultdict(set)
                        for first,last,devices,employee,title in rows:
                            if first<=stamp<=last:
                                for device in devices:
                                    found[device].add((employee,title or '未知任务'))
                        return found
                    before,after = device_tasks(a),device_tasks(b)
                    devices = [d for d in before.keys() & after.keys()
                               if all(e==UNASSIGNED for e,_ in before[d] | after[d])]
                    # The legacy counter has no device IDs. Never allocate more than it charged.
                    if len(devices)>n:
                        devices = []
                    for d in devices:
                        names = sorted(t for _,t in before[d] | after[d])
                        label = '、'.join(names)
                        if before[d]!=after[d]:
                            label = '任务切换（'+label+'）'
                        totals[env,owner,label] += duration
                    if n>len(devices):
                        totals[env,owner,'无任务明细 · '+host] += (n-len(devices))*duration
        return [dict(environment=e,owner=o,task=t,hours=h) for (e,o,t),h in totals.items()]

    def records(self, params):
        def arg(key, default=''):
            return params.get(key,[default])[0]
        days = int(arg('days','7'))
        page = int(arg('page','1'))
        if days not in (1,7,30) or page < 1 or page > 1000000:
            raise ValueError('invalid range')
        now = time.time()
        where = 'last>=? AND host IN (SELECT value FROM json_each(?))'
        values = [now-days*86400,json.dumps(self.monitored_ids())]
        if arg('env'):
            where += ' AND environment=?'
            values.append(arg('env'))
        if arg('unknown') == '1':
            where += ' AND owner=?'
            values.append(UNASSIGNED)
        if arg('q'):
            where += " AND instr(lower(owner||' '||title||' '||machine||' '||pids||' '||coalesce(cwd,'')),lower(?))>0"
            values.append(arg('q')[:256])
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN')
            count = conn.execute('SELECT count(*) FROM task_usage WHERE '+where,values).fetchone()[0]
            machines = {(owner,title):n for owner,title,n in conn.execute(
                'SELECT owner,title,count(DISTINCT host) FROM task_usage WHERE '+where+' GROUP BY owner,title',values)}
            records = conn.execute('SELECT host,machine,environment,owner,title,cwd,devices,pids,start,last,seconds,active FROM task_usage WHERE '+where+' ORDER BY last DESC,id DESC LIMIT 50 OFFSET ?', [*values,50*(page-1)])
            items = []
            for row in records:
                item = dict(row)
                item['machine_count'] = machines[(row['owner'],row['title'])]
                item.update(devices=json.loads(row['devices']),pids=json.loads(row['pids']),active=bool(row['active'] and now-row['last']<=MAX_GAP))
                items.append(item)
            return dict(total=count,items=items)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == '/':
            body, mime = (ROOT/'board.html').read_bytes(), 'text/html'
        elif url.path == '/api/timeline':
            params = parse_qs(url.query)
            try:
                with closing(sqlite3.connect(self.server.monitor.db)) as conn:
                    conn.execute('BEGIN')
                    data = timeline.daily(conn,params['day'][0],params.get('env',[''])[0],self.server.monitor.snapshot()['hosts'])
            except (KeyError,ValueError,OverflowError,OSError):
                self.send_error(400)
                return
            body, mime = json.dumps(data,ensure_ascii=False).encode(), 'application/json'
        elif url.path == '/api/leaderboard':
            params = parse_qs(url.query)
            try:
                start = int(params['start'][0])
                end = int(params['end'][0])
                if not 0 <= start < end <= 253402300799:
                    raise ValueError('invalid time window')
            except (KeyError,ValueError):
                self.send_error(400)
                return
            with closing(sqlite3.connect(self.server.monitor.db)) as conn:
                rows = usage_records.leaderboard(conn,start,end,params.get('env',[''])[0],self.server.monitor.monitored_ids())
            body, mime = json.dumps(rows,ensure_ascii=False).encode(), 'application/json'
        elif url.path == '/api/records':
            try:
                records = self.server.monitor.records(parse_qs(url.query))
            except (TypeError,ValueError):
                self.send_error(400)
                return
            body, mime = json.dumps(records,ensure_ascii=False).encode(), 'application/json'
        elif url.path == '/api/samples':
            host = parse_qs(url.query).get('host', [''])[0]
            with closing(sqlite3.connect(self.server.monitor.db)) as conn:
                rows = conn.execute('SELECT at,status,note FROM samples WHERE host=? ORDER BY at DESC LIMIT 120', (host,)).fetchall() if host in self.server.monitor.monitored_ids() else []
            body, mime = json.dumps([dict(time=t,status=s,note=note) for t,s,note in rows], ensure_ascii=False).encode(), 'application/json'
        elif url.path in ('/api/live', '/api/history'):
            days = parse_qs(url.query).get('days', ['1'])[0]
            if days not in ('1','7'):
                self.send_error(400)
                return
            data = self.server.monitor.snapshot() if url.path.endswith('live') else self.server.monitor.history(int(days))
            if url.path.endswith('live'):
                with closing(sqlite3.connect(self.server.monitor.db)) as conn:
                    data['alerts'] = collection_alerts.view(conn)
                    enabled = {h['id'] for h in data['hosts']}
                    alerts = data['alerts']
                    alerts['active'] = [item for item in alerts['active'] if item['host'] in enabled]
                    for event in alerts['recent']:
                        event['items'] = [item for item in event['items'] if item['host'] in enabled]
                    alerts['recent'] = [event for event in alerts['recent'] if event['items']]
            body, mime = json.dumps(data, ensure_ascii=False).encode(), 'application/json'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', mime+'; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8879)
    parser.add_argument('--credential', metavar='HOST_ID')
    args = parser.parse_args()
    if args.credential:
        import getpass
        import keyring
        keyring.set_password('MachineBoardShare', args.credential, getpass.getpass('SSH password: '))
        sys.exit()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.monitor = Monitor(ROOT/'hosts.json', ROOT/'usage.sqlite3')
    server.monitor.reload()
    threading.Thread(target=server.monitor.run, daemon=True).start()
    print('http://127.0.0.1:'+str(args.port), flush=True)
    server.serve_forever()
