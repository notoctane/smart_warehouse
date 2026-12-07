"""Интеграционный тест на запущенном Docker; не запускать вместе с Wokwi.
Добавляет синтетические сообщения shelf-01 в рабочую БД. Лучше отдельный compose project.
"""
import json,time,uuid,threading,urllib.request
import paho.mqtt.client as mqtt
from prepare_devices import env

settings=env(); device='shelf-01'; base='warehouse/'+device+'/'
boot='smoke-'+uuid.uuid4().hex; receipts=set(); alarm=False; commands=[]
connected=threading.Event()

def on_connect(client, userdata, flags, reason, properties):
    if reason.is_failure: print(reason); return
    client.subscribe([(base+'receipt',1),(base+'command',1)])

def on_subscribe(client,userdata,mid,reason_codes,properties):
    if all(not r.is_failure for r in reason_codes): connected.set()

def on_message(client,userdata,message):
    global alarm
    obj=json.loads(message.payload)
    if message.topic.endswith('/receipt') and obj['boot_id']==boot: receipts.add(obj['seq'])
    elif message.topic.endswith('/command'):
        alarm=obj['alarm']; commands.append(obj)
        client.publish(base+'ack',json.dumps(obj),qos=1)

def wait_for(fn, timeout=12):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if fn(): return
        time.sleep(.15)
    raise AssertionError('condition timeout')

def api(path):
    req=urllib.request.Request('http://127.0.0.1:8000'+path,headers={'X-API-Key':settings['API_KEY']})
    with urllib.request.urlopen(req,timeout=5) as r: return json.load(r)

c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id=device)
c.username_pw_set(device,settings['MQTT_SHELF01_PASSWORD']); c.on_connect=on_connect;c.on_subscribe=on_subscribe;c.on_message=on_message
c.set_last_will(base+'availability','offline',qos=1,retain=True)
c.connect('127.0.0.1',1883);c.loop_start()
try:
    assert connected.wait(10),'MQTT subscription failed'
    c.publish(base+'availability','online',qos=1,retain=True)
    def publish(seq,kg,cm,temp=21):
        p=dict(device_id=device,boot_id=boot,seq=seq,uptime_ms=seq*5000,age_ms=0,weight_kg=kg,distance_cm=cm,temperature_c=temp,humidity_pct=50,alarm=alarm,dropped=0,mode='normal')
        receipts.discard(seq); c.publish(base+'telemetry',json.dumps(p),qos=1)
        wait_for(lambda: seq in receipts)
        return p
    publish(0,20,51); publish(1,4,90)
    wait_for(lambda: alarm)
    assert 'low_stock' in api('/devices/'+device)['alerts']
    before=api('/turnover')[0]['outgoing']
    publish(1,4,90)
    assert api('/turnover')[0]['outgoing']==before
    publish(2,20,51); wait_for(lambda: not alarm)
    assert 'low_stock' not in api('/devices/'+device)['alerts']
    publish(3,20,51,35);wait_for(lambda:alarm)
    assert 'storage' in api('/devices/'+device)['alerts']
    publish(4,20,51,21);wait_for(lambda:not alarm)
    c.publish(base+'availability','offline',qos=1,retain=True)
    wait_for(lambda:not api('/devices/'+device)['online'])
    c.publish(base+'availability','online',qos=1,retain=True);publish(5,20,51)
    assert api('/devices/'+device)['online']
    wait_for(lambda:any(x['status']=='acked' and x['command_id'] in {v['command_id'] for v in commands} for x in api('/commands')))
    print('PASS: MQTT -> DB -> API, low stock, alarm ACK, duplicate, climate, offline/recovery')
finally:
    c.publish(base+'availability','offline',qos=1,retain=True).wait_for_publish(3)
    c.disconnect();c.loop_stop()
