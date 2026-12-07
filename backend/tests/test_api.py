from fastapi.testclient import TestClient
from app.main import create_app, Transport
from test_store import packet
import json
from types import SimpleNamespace

def test_api(tmp_path,monkeypatch):
    monkeypatch.setenv('API_KEY','test-key')
    app=create_app(tmp_path/'api.sqlite3',transport_enabled=False)
    with TestClient(app) as c:
        h={'X-API-Key':'test-key'}
        assert c.get('/devices').status_code==401
        assert c.get('/health').json()['status']=='ok'
        assert c.get('/ready').status_code==503
        app.state.store.ingest('shelf-01',packet())
        assert len(c.get('/devices',headers=h).json())==3
        assert c.get('/devices/bad',headers=h).status_code==404
        assert c.get('/export/telemetry',headers=h).text.count('\n')==2
        assert 'warehouse_units{device="shelf-01"} 20.0' in c.get('/metrics').text
        assert c.post('/devices/shelf-01/alarm/resync',headers=h).status_code==202
        assert c.get('/commands',headers=h).json()[0]['status']=='pending'

def test_transport_receipt_only_after_valid_commit(tmp_path):
    from app.store import Store
    s=Store(tmp_path/'mqtt.sqlite3'); t=Transport(s)
    sent=[]
    fake=SimpleNamespace(publish=lambda *args,**kwargs: sent.append((args,kwargs)))
    def msg(obj): return SimpleNamespace(topic='warehouse/shelf-01/telemetry',payload=json.dumps(obj).encode())
    t.on_message(fake,None,msg(packet())); t.on_message(fake,None,msg(packet()))
    t.on_message(fake,None,msg(packet(1,weight_kg=-5)))
    assert len(sent)==2
    assert all(x[0][0]=='warehouse/shelf-01/receipt' for x in sent)
    assert len(s.rows('telemetry'))==1
    s.close()
