"""FastAPI, MQTT transport and monitoring endpoint."""
import csv
import io
import json
import logging
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Query, Security
from fastapi.security import APIKeyHeader
from fastapi.responses import PlainTextResponse, Response
from .store import Store, SHELVES

log=logging.getLogger('warehouse')

class Transport:
    def __init__(self, store):
        self.store=store; self.connected=False; self.client=None
        self.stop=threading.Event(); self.worker=None

    def start(self):
        if os.getenv('MQTT_ENABLED','1')=='1':
            import paho.mqtt.client as mqtt
            self.client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='warehouse-backend')
            self.client.username_pw_set('backend',os.getenv('MQTT_BACKEND_PASSWORD','warehouse-backend-local'))
            self.client.on_connect=self.on_connect
            self.client.on_disconnect=lambda *_: setattr(self,'connected',False)
            self.client.on_message=self.on_message
            self.client.reconnect_delay_set(1,15)
            self.client.connect_async(os.getenv('MQTT_HOST','mosquitto'),1883,30)
            self.client.loop_start()
        self.worker=threading.Thread(target=self.run,daemon=True); self.worker.start()

    def on_connect(self, client, userdata, flags, reason, properties):
        self.connected=not reason.is_failure
        if self.connected:
            for suffix in ('telemetry','availability','ack'):
                client.subscribe('warehouse/+/'+suffix, qos=1)
            log.info('MQTT connected')

    def on_message(self, client, userdata, message):
        try:
            parts=message.topic.split('/')
            if len(parts)!=3 or parts[0]!='warehouse' or parts[1] not in SHELVES: raise ValueError('topic')
            _,d,kind=parts
            if kind=='availability':
                if message.payload not in (b'online',b'offline'): raise ValueError('availability')
                self.store.availability(d,message.payload==b'online'); return
            if len(message.payload)>4096: raise ValueError('payload too large')
            obj=json.loads(message.payload)
            if not isinstance(obj,dict): raise ValueError('payload')
            if kind=='telemetry':
                status=self.store.ingest(d,obj)
                if status in ('accepted','duplicate'):
                    client.publish(f'warehouse/{d}/receipt',json.dumps({'boot_id':obj['boot_id'],'seq':obj['seq']}),qos=1)
            elif kind=='ack':
                if not isinstance(obj.get('alarm'),bool) or not isinstance(obj.get('command_id'),str): raise ValueError('ack')
                self.store.ack(d,obj['command_id'],obj['alarm'])
        except (ValueError, TypeError, KeyError):
            self.store.error(); log.warning('Invalid MQTT message: %s',message.topic)
        except Exception:
            log.exception('Message processing failed; no receipt sent')

    def run(self):
        while not self.stop.wait(1):
            try:
                self.store.tick()
                if self.connected:
                    for row in self.store.due():
                        info=self.client.publish(f"warehouse/{row['device_id']}/command",json.dumps({'command_id':row['command_id'],'alarm':bool(row['alarm'])}),qos=1)
                        if info.rc==0: self.store.sent(row['command_id'])
            except Exception: log.exception('Background tick failed')

    def close(self):
        self.stop.set()
        if self.worker: self.worker.join()
        if self.client: self.client.disconnect(); self.client.loop_stop()


def create_app(path=None, transport_enabled=True):
    store=Store(path or os.getenv('DB_PATH','/data/warehouse.sqlite3'))
    transport=Transport(store)
    @asynccontextmanager
    async def lifespan(app):
        if transport_enabled: transport.start()
        yield
        transport.close(); store.close()
    app=FastAPI(title='Smart Warehouse',version='1.0',lifespan=lifespan)
    app.state.store=store
    app.state.transport=transport
    key_header=APIKeyHeader(name='X-API-Key',auto_error=False)
    def auth(key=Security(key_header)):
        if not secrets.compare_digest(key or '',os.getenv('API_KEY','warehouse-api-local')): raise HTTPException(401,'Invalid API key')
    protected=[Depends(auth)]
    @app.get('/')
    def index(): return {'service':'Smart Warehouse','docs':'/docs','health':'/health'}
    @app.get('/health')
    def health(): return {'status':'ok','mqtt_connected':transport.connected,'database':'ok','diagnostics':store.rows('diagnostics')}
    @app.get('/ready')
    def ready():
        if not transport.connected: raise HTTPException(503,'MQTT not connected')
        return {'ready':True}
    @app.get('/devices',dependencies=protected)
    def devices(): return store.devices()
    @app.get('/devices/{device_id}',dependencies=protected)
    def device(device_id:str):
        for d in store.devices():
            if d['device_id']==device_id: return d
        raise HTTPException(404,'Unknown device')
    @app.get('/alerts',dependencies=protected)
    def alerts(): return [{'device_id':d['device_id'],'kind':k} for d in store.devices() for k in d['alerts']]
    @app.get('/events',dependencies=protected)
    def events(limit:int=Query(100,ge=1,le=100000)): return store.rows('events',limit)
    @app.get('/commands',dependencies=protected)
    def commands(limit:int=Query(100,ge=1,le=100000)): return store.rows('commands',limit)
    @app.post('/devices/{device_id}/alarm/resync',dependencies=protected,status_code=202)
    def resync(device_id:str):
        try: return {'command_id':store.resync(device_id)}
        except KeyError: raise HTTPException(404,'Unknown device')
    @app.get('/turnover',dependencies=protected)
    def turnover(hours:float=Query(24,gt=0,le=8760)): return store.turnover(time.time()-hours*3600)
    @app.get('/export/{table}',dependencies=protected)
    def export(table:str,limit:int=Query(100000,ge=1,le=100000)):
        if table not in ('telemetry','movements','events','commands'): raise HTTPException(404,'Unknown table')
        rows=store.rows(table,limit)
        out=io.StringIO()
        with store.lock:
            fields=[r[1] for r in store.db.execute(f'PRAGMA table_info({table})')]
        writer=csv.DictWriter(out,fieldnames=fields); writer.writeheader(); writer.writerows(reversed(rows))
        return Response(out.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename={table}.csv'})
    @app.get('/metrics',response_class=PlainTextResponse)
    def metrics():
        lines=['# TYPE warehouse_online gauge','# TYPE warehouse_alert gauge']
        for d in store.devices():
            label='{device="'+d['device_id']+'"}'
            for metric,field in [('online','online'),('units','units'),('fill_percent','fill_pct'),('weight_kg','weight_kg'),('temperature_c','temperature_c'),('humidity_percent','humidity_pct'),('alarm','alarm'),('dropped','dropped')]:
                val=d.get(field)
                if val is not None and (d['online'] or field in ('online','dropped')): lines.append(f'warehouse_{metric}{label} {float(val)}')
            for kind in ('low_stock','overcapacity','storage','sensor_mismatch','sensor_error','offline'):
                lines.append('warehouse_alert{device="'+d['device_id']+'",kind="'+kind+'"} '+str(int(kind in d['alerts'])))
        for r in store.rows('diagnostics'): lines.append('warehouse_diagnostic_total{kind="'+r['name']+'"} '+str(r['value']))
        for r in store.event_counts():
            lines.append('warehouse_event_total{device="'+r['device_id']+'",kind="'+r['kind']+'",status="'+r['status']+'"} '+str(r['count']))
        for r in store.turnover(time.time()-86400):
            for k in ('incoming','outgoing'): lines.append('warehouse_'+k+'_24h{device="'+r['device_id']+'"} '+str(r[k]))
        return '\n'.join(lines)+'\n'
    return app

# фабрика вызывается uvicorn --factory; тесты используют временную БД
