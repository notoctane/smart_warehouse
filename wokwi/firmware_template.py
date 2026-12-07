# общая программа трёх ESP32, идентификатор задаётся при подготовке
import network, time, json, os, ubinascii, machine, dht
from machine import Pin
from umqtt.simple import MQTTClient

DEVICE = '__DEVICE__'
PASSWORD = '__PASSWORD__'
BROKER = 'host.wokwi.internal'
PERIOD_MS = 5000
MAX_QUEUE = 60
BOOT = ubinascii.hexlify(os.urandom(8)).decode()
base = 'warehouse/' + DEVICE + '/'
telemetry = (base + 'telemetry').encode()
availability = (base + 'availability').encode()
receipt = (base + 'receipt').encode()
command = (base + 'command').encode()
ack = (base + 'ack').encode()

dt = Pin(19, Pin.IN)
sck = Pin(18, Pin.OUT, value=0)
trig = Pin(5, Pin.OUT, value=0)
echo = Pin(17, Pin.IN)
climate = dht.DHT22(Pin(15))
led = Pin(23, Pin.OUT, value=0)

# HX711 Wokwi 50 kg: 0..21000 отсчётов, 420 отсчётов на кг
# на реальном датчике необходима индивидуальная калибровка

def weight():
    start = time.ticks_ms()
    while dt.value():
        if time.ticks_diff(time.ticks_ms(), start) > 250:
            raise OSError('HX711 timeout')
        time.sleep_ms(1)
    raw = 0
    irq = machine.disable_irq()
    try:
        for _ in range(24):
            sck.value(1)
            time.sleep_us(1)
            raw = (raw << 1) | dt.value()
            sck.value(0)
            time.sleep_us(1)
        sck.value(1)
        time.sleep_us(1)
        sck.value(0)
    finally:
        machine.enable_irq(irq)
    if raw & 0x800000:
        raw -= 1 << 24
    if not 0 <= raw <= 21000:
        raise ValueError('HX711 range')
    return round(raw / 420, 3)


def distance():
    trig.value(0)
    time.sleep_us(2)
    trig.value(1)
    time.sleep_us(10)
    trig.value(0)
    pulse = machine.time_pulse_us(echo, 1, 30000)
    cm = pulse * 0.0343 / 2
    if pulse < 0 or not 1.8 <= cm <= 405:
        raise OSError('HC-SR04 timeout/range')
    return round(max(2, min(400, cm)), 2)


def safe_read(fn):
    try:
        return fn()
    except Exception as exc:
        print('sensor_error', exc)
        return None


queue = []
seq = 0
dropped = 0
client = None
last_send = None
last_sample = None
last_retry = None
started = time.ticks_ms()
alarm = False
wlan = network.WLAN(network.STA_IF)
wlan.active(True)


def on_message(topic, payload):
    global alarm, last_send
    try:
        msg = json.loads(payload)
        if topic == receipt:
            # удаляем только после подтверждения транзакции сервером
            if queue and msg['boot_id'] == BOOT and msg['seq'] == queue[0]['seq']:
                queue.pop(0)
                last_send = None
        elif topic == command and isinstance(msg.get('alarm'), bool):
            # команда задаёт состояние, повтор не переключает светодиод обратно
            alarm = msg['alarm']
            led.value(int(alarm))
            client.publish(ack, json.dumps({'command_id':msg['command_id'], 'alarm':alarm}).encode())
            print('alarm', alarm, msg['command_id'])
    except (ValueError, KeyError, TypeError) as exc:
        print('bad message', exc)


def sample(now):
    global seq, dropped
    w = safe_read(weight)
    dist = safe_read(distance)
    temp = hum = None
    try:
        climate.measure()
        temp, hum = climate.temperature(), climate.humidity()
    except Exception as exc:
        print('dht_error', exc)
    if len(queue) >= MAX_QUEUE:
        queue.pop(0)
        dropped += 1
    msg = {'device_id':DEVICE, 'boot_id':BOOT, 'seq':seq,
           'uptime_ms':max(0,time.ticks_diff(now,started)), '_tick':now,
           'weight_kg':w, 'distance_cm':dist, 'temperature_c':temp,
           'humidity_pct':hum, 'alarm':alarm, 'dropped':dropped,
           'mode':'normal' if client and not queue else 'buffering'}
    queue.append(msg)
    seq += 1
    print('sample', msg)


def connect():
    global client, last_send
    if not wlan.isconnected():
        try:
            wlan.connect('Wokwi-GUEST', '')
        except OSError:
            pass
        return
    candidate = MQTTClient(DEVICE.encode(), BROKER, user=DEVICE.encode(), password=PASSWORD.encode(), keepalive=30)
    candidate.set_callback(on_message)
    candidate.set_last_will(availability, b'offline', retain=True, qos=1)
    try:
        candidate.connect()
        candidate.subscribe(receipt, qos=1)
        candidate.subscribe(command, qos=1)
        candidate.publish(availability, b'online', retain=True)
        client = candidate
        last_send = None
        print('MQTT connected')
    except Exception:
        try: candidate.disconnect()
        except Exception: pass
        raise


while True:
    now = time.ticks_ms()
    if last_sample is None or time.ticks_diff(now,last_sample) >= PERIOD_MS:
        sample(now)
        last_sample = now
    try:
        if client is None:
            if last_retry is None or time.ticks_diff(now,last_retry) >= 3000:
                last_retry = now
                connect()
        else:
            if not wlan.isconnected():
                raise OSError('Wi-Fi lost')
            client.check_msg()
            # QoS0 + прикладное подтверждение; повтор через 2 секунды, пока не сохранено
            if queue and (last_send is None or time.ticks_diff(now,last_send) >= 2000):
                packet = dict(queue[0])
                packet['age_ms'] = max(0,time.ticks_diff(now,packet.pop('_tick')))
                client.publish(telemetry, json.dumps(packet).encode())
                last_send = now
            # поток телеметрии обычно поддерживает keepalive; ping также выявляет разрыв
            if time.ticks_diff(now,last_sample) < 150:
                client.ping()
    except Exception as exc:
        print('connection_error', exc)
        if client:
            try: client.disconnect()
            except Exception: pass
        client = None
        last_send = None
    time.sleep_ms(100)
