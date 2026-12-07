"""Выгрузка реальных данных запущенного backend (не меняет demo CSV)."""
from pathlib import Path
import urllib.request
from prepare_devices import env
ROOT=Path(__file__).resolve().parents[1]
for table in ('telemetry','movements','events','commands'):
    req=urllib.request.Request('http://127.0.0.1:8000/export/'+table,headers={'X-API-Key':env()['API_KEY']})
    with urllib.request.urlopen(req,timeout=15) as response:
        data=response.read()
    target=ROOT/'data'/f'live_{table}.csv'; target.write_bytes(data)
    print(target.name, len(data.splitlines())-1, 'rows')
