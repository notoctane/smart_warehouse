"""Проверка структуры, синтаксиса Python, JSON схем и портов без Docker/Wokwi."""
from pathlib import Path
import ast,json,tomllib,csv
ROOT=Path(__file__).resolve().parents[1]
for path in (p for folder in ('backend','scripts','wokwi') for p in (ROOT/folder).rglob('*.py') if '__pycache__' not in p.parts):
    ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
for path in (p for folder in ('grafana','wokwi') for p in (ROOT/folder).rglob('*.json')):
    json.loads(path.read_text(encoding='utf-8'))
ports=[]
for i in range(1,4):
    d=ROOT/'wokwi'/f'shelf-{i:02}'
    conf=tomllib.loads((d/'wokwi.toml').read_text())['wokwi']
    ports.append(conf['rfc2217ServerPort']); assert (d/conf['firmware']).stat().st_size>100000
    dia=json.loads((d/'diagram.json').read_text(encoding='utf-8'))
    types={p['type'] for p in dia['parts']}
    assert {'wokwi-esp32-devkit-v1','wokwi-hx711','wokwi-hc-sr04','wokwi-dht22','wokwi-led'}<=types
    ids={p['id'] for p in dia['parts']}
    for wire in dia['connections']:
        assert all(pin.split(':')[0] in ids for pin in wire[:2])
        for pin in wire[:2]:
            if pin.startswith('esp:'):
                assert pin.split(':',1)[1] in {'VIN','3V3','GND.1','GND.2','D19','D18','D5','TX2','D15','D23'}, pin
assert ports==[4000,4001,4002]
with (ROOT/'data/demo_telemetry.csv').open() as f:
    reader=csv.DictReader(f); rows=list(reader)
    assert len(rows)==30240 and len({(r['device_id'],r['boot_id'],r['seq']) for r in rows})==30240
assert (ROOT/'docker-compose.yml').exists()
print('PASS: Python syntax, JSON, 3 Wokwi projects, 3 unique ports, firmware files, 30240 unique demo samples')
