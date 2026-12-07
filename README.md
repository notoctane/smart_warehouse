# Smart Warehouse — распределённый мониторинг складских запасов

**Дисциплина:** Анализ больших данных при моделировании сложноструктурированных систем  
**Группа:** НФИбд-01-23  
**Участники:** Пестова Ева Константиновна, Осина Виктория Александровна, Наговицын Арсений Владимирович.

Цель: автоматически учитывать количество товара и заполненность полок, обнаруживать дефицит и нарушения условий хранения, показывать состояние устройств и анализировать оборот.

## Архитектура

```text
ESP32 shelf-01 ─┐  HX711, HC-SR04, DHT22, LED на каждом
ESP32 shelf-02 ─┼─ MQTT/Wi-Fi ── Mosquitto ── FastAPI ── SQLite (volume)
ESP32 shelf-03 ─┘       ▲              │        │            │
                        └─ command/ACK ┘        ├─ /metrics ─ VictoriaMetrics ─ Grafana
                        └─ receipt ─────────────┘            └─ CSV ─ Jupyter
```

Каждое устройство — одна полка с одним типом товара. Модель учебная, не промышленная. Сервер хранит полные сообщения и события в SQLite; VictoriaMetrics хранит временные ряды метрик, а не заменяет БД.

| Полка | SKU | Масса единицы | Вместимость | Критический остаток |
|---|---|---:|---:|---:|
| shelf-01 | BOX-A | 1 кг | 40 шт. | ≤5 шт. |
| shelf-02 | BOX-B | 2 кг | 20 шт. | ≤3 шт. |
| shelf-03 | BOX-C | 0,5 кг | 80 шт. | ≤10 шт. |

Пороги температуры 15–25 °C и влажности 30–65% — учебные допущения для условных товаров. Высота свободной полки 100 см, минимальное измеряемое расстояние 2 см. Алгоритмы и ограничения: [docs/architecture.md](docs/architecture.md). API и сообщения: [docs/protocol.md](docs/protocol.md).

## 1. Запуск на Windows (как семинар 5)

Нужны Docker Desktop (Linux containers), Python **3.11**, VS Code, расширения Python, Jupyter и Wokwi. Для локального MQTT требуется работающий Private IoT Gateway в Wokwi for VS Code. Не используйте публичный брокер и не открывайте порт 1883 в Интернет.

Распакуйте архив, в VS Code откройте папку `smart_warehouse`. В PowerShell из этой папки выполните:

```powershell
Copy-Item .env.example .env
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tools.txt
.\.venv\Scripts\python.exe scripts/prepare_devices.py
.\.venv\Scripts\python.exe scripts/validate_project.py
docker compose config -q
docker compose up -d --build
docker compose ps
```

Если Python 3.11 доступен как `python`, используйте `python -m venv .venv`. При повторном запуске не перезаписывайте изменённый `.env`. В Linux/macOS вместо Copy-Item используйте `cp`, а вместо `.venv\Scripts\python.exe` — `.venv/bin/python`.

Откройте http://localhost:8000/health (MQTT должен быть true), http://localhost:8000/ready (200), http://localhost:8000/docs. Нажмите **Authorize**, вставьте `warehouse-api-local` (или значение `API_KEY` из `.env`). Grafana: http://localhost:3000, логин `admin`, пароль `warehouse-grafana-local` (или из `.env` при первом запуске). Дашборд `Smart Warehouse — складские запасы` находится в папке Smart Warehouse.

## 2. Проверки перед Wokwi

```powershell
docker compose exec backend python -m pytest -q
```

Отдельный интеграционный тест (действительно публикует MQTT-пакеты, добавляет тестовые строки в рабочую БД). Запускать **до Wokwi** на отдельном чистом compose-проекте либо удалить тестовые данные до сбора фактической телеметрии. Например, после проверки на пустом тестовом стенде:

```powershell
.\.venv\Scripts\python.exe scripts/smoke_mqtt.py
```

Если после теста требуется чистая база и никаких нужных данных нет, `docker compose down -v` удалит все тома этого проекта, затем `docker compose up -d --build`. Не выполняйте `down -v` после сбора данных. Обычный `docker compose down` сохраняет тома.

## 3. Три симуляции Wokwi

Схемы и MicroPython .bin уже присутствуют (образ прошивки из архива семинара 5). При необходимости замените его официальным ESP32_GENERIC с https://micropython.org/download/ESP32_GENERIC/ и проверьте наличие `umqtt.simple`. Не используйте ESP32-S3/C3.

1. Откройте `wokwi/shelf-01/diagram.json`, запустите **Wokwi: Start Simulator**. Дождитесь `>>>`. Аналогично запустите остальные схемы; при необходимости откройте три отдельных окна VS Code с папками shelf-01, shelf-02, shelf-03, чтобы каждая симуляция работала независимо.
2. В каждой схеме **до загрузки программы** выставьте HX711 20 кг, HC-SR04 51 см, DHT22 21 °C и 50%. HX711 меняется через интерактивный элемент нагрузки, ультразвуковой датчик — через ползунок расстояния. По умолчанию вес может быть 0, это не сбой.
3. Из терминала корневой папки загрузите программы, как на семинаре 5:

```powershell
.\.venv\Scripts\python.exe scripts/upload_serial.py shelf-01
.\.venv\Scripts\python.exe scripts/upload_serial.py shelf-02
.\.venv\Scripts\python.exe scripts/upload_serial.py shelf-03
```

| Папка | RFC2217 | MQTT user |
|---|---:|---|
| shelf-01 | 4000 | shelf-01 |
| shelf-02 | 4001 | shelf-02 |
| shelf-03 | 4002 | shelf-03 |

В консоли ожидаются `sample` и `MQTT connected`. В `/devices` — три `online: true`, остатки 20/10/40 шт., заполненность около 50%. Для настройки паролей измените `.env`, снова выполните `prepare_devices.py`, пересоздайте Mosquitto/Backend, загрузите программы. Не выгружайте изменённые `main.py` с секретами в публичный Git. Шаблон `firmware_template.py` содержит все исходники, подготовленные `main.py` в архиве — только локальные демонстрационные значения.

## 4. Демонстрация и сбор материала

Сценарии, ожидаемые результаты и скриншоты: [docs/demo.md](docs/demo.md). На защите необходимо показывать реальное выполнение, а не только описывать его.

После симуляций выгрузите накопленные данные:

```powershell
.\.venv\Scripts\python.exe scripts/export_data.py
```

Получатся `data/live_telemetry.csv`, `live_movements.csv`, `live_events.csv`, `live_commands.csv`. В `Warehouse_analytics.ipynb` выберите ядро `.venv`, установите `DATASET = 'live'`, выполните Run All. Для короткой записи прогноз может быть недоступен: нужно ≥1 часа наблюдений. Для демонстрации недельного анализа есть отдельно обозначенный `demo_*`, 30 240 записей, сгенерированных скриптом `scripts/make_demo_data.py` через тот же обработчик БД. Генератор не использует Wokwi и не подтверждает работу устройств.

## 5. Диагностика

| Проблема | Что проверить |
|---|---|
| MQTT не подключён | Docker Desktop, `docker compose ps`, `docker compose logs --tail=80 mosquitto backend`, Private Gateway, `.env`, порт 1883 |
| `Connection refused` RFC2217 | Симуляция действительно запущена, открыт нужный проект, порт 4000/4001/4002 свободен, другой REPL-клиент закрыт |
| ImportError umqtt.simple | Использовать исходную прошивку семинара; при замене установить `umqtt.simple` в файловую систему MicroPython |
| HX711 timeout / неверный вес | Проверить провода DT/SCK и выбранный тип 50kg; проверить сырые значения по документации Wokwi, 420 отсчётов/кг — модельная шкала |
| Неверные значения HC-SR04 | Проверить GPIO17 (TX2), GPIO5, расстояние, наличие питания |
| 401 API | Authorize и значение `API_KEY` в `.env` |
| Grafana No data | Сначала проверить `/devices`, `/metrics`, затем http://localhost:8428/targets и datasource |
| Offline при остановке симуляции | Нормально; тайм-аут 20 с или LWT, после перезапуска появится online при свежем пакете |
| Нет графиков ноутбука | Выбрать ядро `.venv`, установить зависимости, выполнить все ячейки из корня проекта |

Локальные автоматизированные тесты: `pip install -r backend/requirements.txt`, затем `cd backend` и `python -m pytest -q`. GitHub Actions запускает эти же тесты при push/PR. `scripts/validate_project.py` проверяет структуру и синтаксис без Docker/Wokwi.

## 6. Состав и готовность

- `wokwi/` — три схемы, MicroPython, порты и программы;
- `backend/` — логика учёта, SQLite, FastAPI, MQTT, проверки;
- `mosquitto/`, `victoriametrics/`, `grafana/`, `docker-compose.yml` — конфигурация инфраструктуры;
- `data/`, `Warehouse_analytics.ipynb` — синтетические данные и аналитика;
- `scripts/` — подготовка, загрузка, проверка, тест MQTT, экспорт;
- `docs/` — протокол, архитектура, сценарии, соответствие критериям.

**Фактически проверено при подготовке:** 11 тестов Backend, структура проекта, генерация 30 240 строк и выполнение аналитического ноутбука. **Не проверено в данной среде:** реальный запуск Docker, Wokwi, MQTT-брокера и Grafana. Нужны сквозная проверка, реальные CSV, скриншоты, отчёт 5–10 страниц, презентация и ссылка на репозиторий. Баллы определяет преподаватель после демонстрации.
