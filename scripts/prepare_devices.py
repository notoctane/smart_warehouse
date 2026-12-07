from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]

def env():
    path=ROOT/'.env'
    if not path.exists(): raise SystemExit('Create .env from .env.example first')
    return dict(line.split('=',1) for line in path.read_text().splitlines() if line and not line.startswith('#'))

if __name__=='__main__':
    settings=env(); template=(ROOT/'wokwi/firmware_template.py').read_text(encoding='utf-8')
    for i in range(1,4):
        name=f'shelf-{i:02}'
        # repr защищает строковый литерал от специальных символов пароля
        text=template.replace("'__DEVICE__'",repr(name)).replace("'__PASSWORD__'",repr(settings[f'MQTT_SHELF{i:02}_PASSWORD']))
        (ROOT/'wokwi'/name/'main.py').write_text(text,encoding='utf-8')
        print(name,'ready')
