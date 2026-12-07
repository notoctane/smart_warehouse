"""Детерминированные синтетические данные через тот же обработчик, не записи Wokwi."""
from pathlib import Path
import sys, csv, random, tempfile, datetime, math
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from app.store import Store,SHELVES

def generate():
    rng=random.Random(23)
    # фиксированная дата для воспроизводимости, 7 суток, 1 запись/мин на стеллаж
    start=datetime.datetime(2026,11,23,tzinfo=datetime.timezone.utc).timestamp()
    with tempfile.TemporaryDirectory() as temp:
        s=Store(Path(temp)/'demo.sqlite3')
        for d,c in SHELVES.items():
            units=int(c['capacity']*.85)
            alarm=False
            for i in range(7*24*60):
                now=start+i*60
                if i and i%180==0:
                    units=max(0,units-rng.randint(1,max(2,c['capacity']//8)))
                if i and i%1440==540 and i<6*1440:
                    units=min(c['capacity'],units+int(c['capacity']*.55))
                # последние сутки намеренно без пополнения
                if i>=6*1440 and i%120==0: units=max(0,units-1)
                if i in (400,401): temp_c=31
                else: temp_c=round(21+1.5*math.sin(i/1440*2*math.pi)+rng.uniform(-.3,.3),2)
                dist=max(2,min(100,100-98*units/c['capacity']+rng.uniform(-1,1)))
                if i==650: dist=99
                p=dict(device_id=d,boot_id='synthetic-'+d,seq=i,uptime_ms=i*60000,age_ms=0,
                       weight_kg=round(units*c['unit_kg'],3),distance_cm=round(dist,2),temperature_c=temp_c,
                       humidity_pct=round(50+rng.uniform(-3,3),2),alarm=alarm,dropped=0,mode='normal')
                s.ingest(d,p,now)
                for cmd in s.due(now):
                    if cmd['device_id']==d:
                        alarm=bool(cmd['alarm']); s.sent(cmd['command_id'],now); s.ack(d,cmd['command_id'],alarm,now)
        for table in ('telemetry','movements','events','commands'):
            rows=s.rows(table,100000)
            with (ROOT/'data'/f'demo_{table}.csv').open('w',newline='',encoding='utf-8') as f:
                fields=[r[1] for r in s.db.execute(f'PRAGMA table_info({table})')]
                w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(reversed(rows))
            print(table,len(rows))
        s.close()

if __name__=='__main__': generate()
