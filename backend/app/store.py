"""Хранение телеметрии, движения товаров, событий и команд в SQLite."""
import json
import math
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

SHELVES = {
    'shelf-01': {'sku': 'BOX-A', 'unit_kg': 1.0, 'capacity': 40, 'critical': 5},
    'shelf-02': {'sku': 'BOX-B', 'unit_kg': 2.0, 'capacity': 20, 'critical': 3},
    'shelf-03': {'sku': 'BOX-C', 'unit_kg': 0.5, 'capacity': 80, 'critical': 10},
}
TIMEOUT = 20

class Telemetry(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    device_id: str
    boot_id: str = Field(min_length=1, max_length=64, pattern=r'^[a-zA-Z0-9_-]+$')
    seq: int = Field(ge=0, le=2**31-1)
    uptime_ms: int = Field(ge=0)
    age_ms: int = Field(ge=0, le=86400000)
    weight_kg: float | None = Field(ge=0, le=50)
    distance_cm: float | None = Field(ge=2, le=400)
    temperature_c: float | None = Field(ge=-40, le=80)
    humidity_pct: float | None = Field(ge=0, le=100)
    alarm: bool
    dropped: int = Field(default=0, ge=0)
    mode: Literal['normal','buffering'] = 'normal'

class Store:
    def __init__(self, path):
        if str(path) != ':memory:':
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS telemetry(
          device_id TEXT, boot_id TEXT, seq INTEGER, uptime_ms INTEGER, age_ms INTEGER,
          measured_at REAL, received_at REAL, weight_kg REAL, distance_cm REAL,
          temperature_c REAL, humidity_pct REAL, alarm INTEGER, dropped INTEGER, mode TEXT,
          units INTEGER, fill_pct REAL, weight_fill_pct REAL,
          PRIMARY KEY(device_id,boot_id,seq));
        CREATE INDEX IF NOT EXISTS telemetry_time ON telemetry(device_id,measured_at);
        CREATE TABLE IF NOT EXISTS state(device_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS alerts(device_id TEXT, kind TEXT, active INTEGER,
          PRIMARY KEY(device_id,kind));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, device_id TEXT,
          kind TEXT, status TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY, ts REAL, device_id TEXT,
          sku TEXT, delta INTEGER, units INTEGER, boot_id TEXT, seq INTEGER,
          UNIQUE(device_id,boot_id,seq));
        CREATE INDEX IF NOT EXISTS movements_time ON movements(ts);
        CREATE TABLE IF NOT EXISTS commands(command_id TEXT PRIMARY KEY, device_id TEXT,
          alarm INTEGER, created_at REAL, sent_at REAL, attempts INTEGER DEFAULT 0,
          status TEXT DEFAULT 'pending', ack_at REAL);
        CREATE INDEX IF NOT EXISTS commands_pending ON commands(status,device_id);
        CREATE TABLE IF NOT EXISTS diagnostics(name TEXT PRIMARY KEY, value INTEGER);
        ''')
        self.db.commit()

    def close(self):
        with self.lock: self.db.close()

    def _count(self, name):
        self.db.execute('INSERT INTO diagnostics VALUES(?,1) ON CONFLICT(name) DO UPDATE SET value=value+1', (name,))

    def error(self, name='invalid'):
        with self.lock, self.db: self._count(name)

    def _state(self, device):
        row = self.db.execute('SELECT payload FROM state WHERE device_id=?',(device,)).fetchone()
        return json.loads(row[0]) if row else {}

    def _save(self, device, state):
        self.db.execute('INSERT INTO state VALUES(?,?) ON CONFLICT(device_id) DO UPDATE SET payload=excluded.payload', (device,json.dumps(state)))

    def _event(self, device, kind, status, detail, now):
        self.db.execute('INSERT INTO events(ts,device_id,kind,status,detail) VALUES(?,?,?,?,?)', (now,device,kind,status,detail))

    def _alert(self, device, kind, active, detail, now):
        old = self.db.execute('SELECT active FROM alerts WHERE device_id=? AND kind=?',(device,kind)).fetchone()
        if bool(old and old[0]) != bool(active):
            self.db.execute('INSERT INTO alerts VALUES(?,?,?) ON CONFLICT(device_id,kind) DO UPDATE SET active=excluded.active',(device,kind,int(active)))
            self._event(device,kind,'OPEN' if active else 'CLOSED',detail,now)

    def _active(self, device):
        return [r[0] for r in self.db.execute('SELECT kind FROM alerts WHERE device_id=? AND active=1 ORDER BY kind',(device,))]

    def _queue_alarm(self, device, desired, reported, now, force=False):
        pending = self.db.execute("SELECT * FROM commands WHERE device_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1",(device,)).fetchone()
        if pending and bool(pending['alarm']) == desired:
            return pending['command_id']
        if pending:
            self.db.execute("UPDATE commands SET status='superseded' WHERE command_id=?",(pending['command_id'],))
        if desired != reported or force or pending:
            cmd = uuid.uuid4().hex
            self.db.execute('INSERT INTO commands(command_id,device_id,alarm,created_at) VALUES(?,?,?,?)',(cmd,device,int(desired),now))
            return cmd
        return None

    def ingest(self, topic_device, raw, now=None):
        now = time.time() if now is None else now
        try:
            t = Telemetry.model_validate(raw)
            if t.device_id != topic_device or t.device_id not in SHELVES:
                raise ValueError('topic/device mismatch')
        except (ValueError, TypeError):
            self.error(); return 'invalid'
        d = t.device_id; c = SHELVES[d]
        units = math.floor(t.weight_kg/c['unit_kg']+0.5) if t.weight_kg is not None else None
        fill = round(max(0,min(100,(100-t.distance_cm)/98*100)),2) if t.distance_cm is not None else None
        wf = round(units/c['capacity']*100,2) if units is not None else None
        measured = now-t.age_ms/1000
        with self.lock, self.db:
            inserted = self.db.execute('''INSERT OR IGNORE INTO telemetry VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (d,t.boot_id,t.seq,t.uptime_ms,t.age_ms,measured,now,t.weight_kg,t.distance_cm,t.temperature_c,t.humidity_pct,int(t.alarm),t.dropped,t.mode,units,fill,wf))
            if not inserted.rowcount:
                self._count('duplicate'); return 'duplicate'
            self._count('accepted')
            s = self._state(d)
            # поздний пакет остаётся в истории, но не переписывает текущие остатки
            if s and (measured < s.get('measured_at',0)-1 or (t.boot_id == s.get('boot_id') and t.seq <= s.get('seq',-1))):
                self._count('late'); return 'accepted'
            old = s.get('last_valid_units')
            if units is not None and old is not None and old != units:
                self.db.execute('INSERT INTO movements(ts,device_id,sku,delta,units,boot_id,seq) VALUES(?,?,?,?,?,?,?)',(measured,d,c['sku'],units-old,units,t.boot_id,t.seq))
            if units is not None: s['last_valid_units'] = units
            if s.get('boot_id') == t.boot_id and t.seq > s.get('seq',-1)+1:
                self._event(d,'sequence_gap','INFO',f"missing {t.seq-s['seq']-1} messages",now)
            if t.dropped > (s.get('dropped',0) if s.get('boot_id')==t.boot_id else 0):
                self._event(d,'buffer_overflow','INFO',str(t.dropped),now)
            if t.age_ms <= TIMEOUT*1000:
                s['last_fresh_at'] = now
                self._alert(d,'offline',False,'fresh telemetry',now)
            s.update(t.model_dump(), measured_at=measured, received_at=now, units=units, fill_pct=fill, weight_fill_pct=wf)
            self._save(d,s)
            # неизвестное значение не закрывает существующее предупреждение
            if units is not None:
                self._alert(d,'low_stock',units<=c['critical'],f'{units} units',now)
                self._alert(d,'overcapacity',units>c['capacity'],f'{units} units',now)
            if t.temperature_c is not None and t.humidity_pct is not None:
                self._alert(d,'storage',not(15<=t.temperature_c<=25 and 30<=t.humidity_pct<=65),'temperature or humidity out of range',now)
            if fill is not None and wf is not None:
                self._alert(d,'sensor_mismatch',abs(fill-wf)>25,'weight and height estimates differ >25 pp',now)
            self._alert(d,'sensor_error',any(v is None for v in (t.weight_kg,t.distance_cm,t.temperature_c,t.humidity_pct)),'missing reading',now)
            if t.age_ms <= TIMEOUT*1000:
                self._queue_alarm(d,bool(set(self._active(d))-{'offline'}),t.alarm,now)
            return 'accepted'

    def availability(self, device, online, now=None):
        if device not in SHELVES: return
        now = time.time() if now is None else now
        with self.lock, self.db:
            if not online:
                self._alert(device,'offline',True,'MQTT LWT offline',now)
                s=self._state(device)
                if s: s['last_fresh_at']=0; self._save(device,s)
            # online подтверждается только свежей телеметрией

    def tick(self, now=None):
        now = time.time() if now is None else now
        with self.lock, self.db:
            for d in SHELVES:
                s=self._state(d)
                if not s or now-s.get('last_fresh_at',0)>TIMEOUT:
                    self._alert(d,'offline',True,'no fresh telemetry',now)
            for row in self.db.execute("SELECT * FROM commands WHERE status='pending' AND attempts>=5 AND sent_at<=?",(now-5,)).fetchall():
                self.db.execute("UPDATE commands SET status='timeout' WHERE command_id=?",(row['command_id'],))
                self._event(row['device_id'],'command_timeout','INFO',row['command_id'],now)
                self._count('command_timeout')

    def due(self, now=None):
        now = time.time() if now is None else now
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM commands WHERE status='pending' AND attempts<5 AND (sent_at IS NULL OR sent_at<=?)",(now-5,))]

    def sent(self, command_id, now=None):
        with self.lock,self.db:
            self.db.execute("UPDATE commands SET sent_at=?, attempts=attempts+1 WHERE command_id=? AND status='pending'",(time.time() if now is None else now,command_id))

    def ack(self, device, command_id, alarm, now=None):
        now=time.time() if now is None else now
        with self.lock,self.db:
            row=self.db.execute('SELECT * FROM commands WHERE command_id=? AND device_id=?',(command_id,device)).fetchone()
            if not row or bool(row['alarm']) != alarm or row['status']!='pending': return False
            self.db.execute("UPDATE commands SET status='acked',ack_at=? WHERE command_id=?",(now,command_id))
            self._count('command_ack'); return True

    def resync(self, device, now=None):
        now=time.time() if now is None else now
        with self.lock,self.db:
            if device not in SHELVES: raise KeyError(device)
            return self._queue_alarm(device,bool(set(self._active(device))-{'offline'}),self._state(device).get('alarm',False),now,True)

    def devices(self, now=None):
        now=time.time() if now is None else now
        with self.lock:
            result=[]
            for d,c in SHELVES.items():
                s=self._state(d); online=bool(s and now-s.get('last_fresh_at',0)<=TIMEOUT and s.get('last_fresh_at',0)>0)
                result.append({**s,**c,'device_id':d,'online':online,'alerts':self._active(d)})
            return result

    def rows(self, table, limit=10000):
        assert table in ('telemetry','events','movements','commands','diagnostics')
        order={'telemetry':'received_at','events':'id','movements':'id','commands':'created_at','diagnostics':'name'}[table]
        with self.lock: return [dict(r) for r in self.db.execute(f'SELECT * FROM {table} ORDER BY {order} DESC LIMIT ?',(limit,))]

    def turnover(self, since):
        with self.lock:
            rows=self.db.execute('''SELECT device_id, SUM(CASE WHEN delta>0 THEN delta ELSE 0 END) AS incoming,
              SUM(CASE WHEN delta<0 THEN -delta ELSE 0 END) AS outgoing FROM movements WHERE ts>=? GROUP BY device_id''',(since,)).fetchall()
            result={d:{'device_id':d,'sku':c['sku'],'incoming':0,'outgoing':0} for d,c in SHELVES.items()}
            for r in rows: result[r['device_id']].update(dict(r))
            return list(result.values())

    def event_counts(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT device_id,kind,status,COUNT(*) AS count FROM events GROUP BY device_id,kind,status")]
