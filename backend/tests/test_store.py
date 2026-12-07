import pytest
from app.store import Store

@pytest.fixture
def store(tmp_path):
    s=Store(tmp_path/'test.sqlite3'); yield s; s.close()

def packet(seq=0, **changes):
    return dict(device_id='shelf-01',boot_id='boot1',seq=seq,uptime_ms=seq*5000,age_ms=0,
                weight_kg=20,distance_cm=51,temperature_c=21,humidity_pct=50,alarm=False,dropped=0,mode='normal') | changes

def test_baseline_and_stock(store):
    assert store.ingest('shelf-01',packet(),1000)=='accepted'
    assert not store.rows('movements')
    assert store.devices(1000)[0]['units']==20
    assert store.devices(1000)[0]['fill_pct']==50
    store.ingest('shelf-01',packet(1,weight_kg=4,distance_cm=90),1005)
    assert store.rows('movements')[0]['delta']==-16
    assert store.turnover(0)[0]['outgoing']==16
    assert 'low_stock' in store.devices(1005)[0]['alerts']
    store.ingest('shelf-01',packet(2),1010)
    assert store.turnover(0)[0]['incoming']==16
    assert 'low_stock' not in store.devices(1010)[0]['alerts']
    assert [r['status'] for r in store.rows('events') if r['kind']=='low_stock']==['CLOSED','OPEN']

def test_duplicate_persists(tmp_path):
    p=tmp_path/'db'; s=Store(p)
    s.ingest('shelf-01',packet(),1000); s.ingest('shelf-01',packet(1,weight_kg=10),1005); s.close()
    s=Store(p)
    assert s.ingest('shelf-01',packet(1,weight_kg=10),1010)=='duplicate'
    assert len(s.rows('telemetry'))==2
    assert len(s.rows('movements'))==1
    assert s.devices(1010)[0]['units']==10
    s.close()

def test_invalid_and_sensor_error(store):
    assert store.ingest('shelf-02',packet(),1000)=='invalid'
    assert store.ingest('shelf-01',packet(weight_kg=-1),1000)=='invalid'
    store.ingest('shelf-01',packet(),1000)
    store.ingest('shelf-01',packet(1,weight_kg=None),1005)
    assert 'sensor_error' in store.devices(1005)[0]['alerts']
    assert store.devices(1005)[0]['units'] is None
    assert not store.rows('movements')
    store.ingest('shelf-01',packet(2,weight_kg=18),1010)
    assert store.rows('movements')[0]['delta']==-2
    assert 'sensor_error' not in store.devices(1010)[0]['alerts']

def test_storage_and_mismatch(store):
    store.ingest('shelf-01',packet(temperature_c=35,distance_cm=98),1000)
    assert {'storage','sensor_mismatch'} <= set(store.devices(1000)[0]['alerts'])
    store.ingest('shelf-01',packet(1),1005)
    assert not store.devices(1005)[0]['alerts']

def test_offline_and_buffered_recovery(store):
    store.ingest('shelf-01',packet(),1000); store.tick(1021)
    assert not store.devices(1021)[0]['online']
    store.ingest('shelf-01',packet(1,age_ms=25000,weight_kg=18,mode='buffering'),1030)
    assert not store.devices(1030)[0]['online']
    store.ingest('shelf-01',packet(2,weight_kg=17),1031)
    assert store.devices(1031)[0]['online']
    assert 'offline' not in store.devices(1031)[0]['alerts']
    assert store.rows('telemetry')[1]['measured_at']==1005
    store.availability('shelf-01',False,1032)
    assert not store.devices(1032)[0]['online']

def test_late_and_reboot(store):
    store.ingest('shelf-01',packet(2,weight_kg=20),1010)
    store.ingest('shelf-01',packet(1,weight_kg=4,age_ms=10000),1012)
    assert store.devices(1012)[0]['units']==20
    assert len(store.rows('telemetry'))==2
    assert not store.rows('movements')
    store.ingest('shelf-01',packet(0,boot_id='boot2',weight_kg=19),1015)
    assert store.devices(1015)[0]['units']==19

def test_command_ack_and_retry(store):
    store.ingest('shelf-01',packet(weight_kg=2,distance_cm=95),1000)
    cmd=store.due(1000)[0]['command_id']; store.sent(cmd,1000)
    assert not store.due(1004)
    assert store.due(1005)[0]['command_id']==cmd
    assert not store.ack('shelf-02',cmd,True,1005)
    assert not store.ack('shelf-01',cmd,False,1005)
    assert store.ack('shelf-01',cmd,True,1005)
    assert store.rows('commands')[0]['status']=='acked'
    store.ingest('shelf-01',packet(1,alarm=True),1010)
    assert store.due(1010)[0]['alarm']==0

def test_timeout_and_requeue(store):
    store.ingest('shelf-01',packet(weight_kg=2),1000)
    cmd=store.due(1000)[0]['command_id']
    for t in range(1000,1025,5): store.sent(cmd,t)
    store.tick(1025)
    assert store.rows('commands')[0]['status']=='timeout'
    store.ingest('shelf-01',packet(1,weight_kg=2),1030)
    assert store.due(1030)[0]['command_id']!=cmd

def test_gap_and_overflow(store):
    store.ingest('shelf-01',packet(),1000)
    store.ingest('shelf-01',packet(4,dropped=3),1020)
    assert {'sequence_gap','buffer_overflow'} <= {r['kind'] for r in store.rows('events')}
