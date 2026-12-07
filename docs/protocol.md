# MQTT, API и формат данных

Брокер Mosquitto, порт 1883, MQTT 3.1.1. У каждого ESP32 собственный логин и пароль. ACL разрешает устройству писать только свои `telemetry`, `availability`, `ack`, читать `receipt`, `command`. Backend читает все три полки и пишет команды/подтверждения. Топики `warehouse/<device_id>/...`.

| Топик | Направление | QoS публикации | Retain |
|---|---|---:|---|
| telemetry | ESP32 → Backend | 0 + прикладной receipt | нет |
| availability | ESP32 → Backend | online 0, LWT offline 1 | да |
| receipt | Backend → ESP32 | 1 | нет |
| command | Backend → ESP32 | 1 | нет |
| ack | ESP32 → Backend | 0, команда повторяется при отсутствии ACK | нет |

Пример телеметрии:
```json
{"device_id":"shelf-01","boot_id":"e0a1f2c3","seq":5,"uptime_ms":25000,"age_ms":120,"weight_kg":20.0,"distance_cm":51.0,"temperature_c":21.0,"humidity_pct":50.0,"alarm":false,"dropped":0,"mode":"normal"}
```
`seq` увеличивается на каждом опросе, `boot_id` — случайный идентификатор запуска, `age_ms` — возраст измерения при отправке, `dropped` — накопленный счётчик потерь буфера за текущую загрузку. `mode=normal|buffering`. Измерения могут быть `null` при сбое датчика. Сервер добавляет `measured_at`, `received_at` (UTC Unix seconds), `units`, `fill_pct`, `weight_fill_pct`. `receipt` возвращает уникальную пару пакета для этой полки: `{"boot_id":"e0a1f2c3","seq":5}`. Успешная запись и дубликат подтверждаются, ошибочный пакет не подтверждается (при постоянной ошибке он занимает буфер до вытеснения; диагностика покажет invalid).

Пример `command`: `{"command_id":"bfe1d4","alarm":true}`. ACK: тот же ID и реально установленное логическое состояние. Команда устанавливает LED, а не переключает его; повтор идемпотентен.

## REST API
Swagger: http://localhost:8000/docs. Защищённые операции требуют `X-API-Key`, в Swagger нажать Authorize. Код 401 при неверном ключе, 404 при неизвестной полке/таблице, 422 при некорректном параметре, 503 `/ready` при отсутствии MQTT.

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/health` | Статус и диагностика |
| GET | `/ready` | Готовность MQTT |
| GET | `/devices` | 3 полки, актуальный статус, остаток, тревоги |
| GET | `/devices/{device_id}` | Состояние конкретного устройства |
| GET | `/alerts` | Список активных уведомлений |
| GET | `/events?limit=100` | История событий |
| GET | `/commands?limit=100` | История команд с ACK/timeout |
| POST | `/devices/{device_id}/alarm/resync` | Повторная синхронизация LED с активными тревогами |
| GET | `/turnover?hours=24` | Приход/выбытие за период |
| GET | `/export/{table}?limit=100000` | CSV: telemetry, movements, events или commands |
| GET | `/metrics` | Метрики для VictoriaMetrics |

`/`, `/docs`, `/health`, `/ready`, `/metrics` доступны локально без ключа. Остальные перечисленные операции защищены. Пример PowerShell:
```powershell
Invoke-RestMethod http://localhost:8000/devices -Headers @{'X-API-Key'='warehouse-api-local'}
```

## Таблицы SQLite и CSV
`telemetry`: отдельные измерения; состав полей указан выше, `alarm` 0/1. `movements`: id, ts, device_id, sku, delta (шт., со знаком), units, boot_id, seq. `events`: id, ts, device_id, kind, status (OPEN/CLOSED/INFO), detail. `commands`: command_id, device_id, alarm, created_at, sent_at, attempts, status, ack_at. Остальные таблицы внутренние: state, alerts, diagnostics. Индекс времени ускоряет выборки; уникальные ключи обеспечивают идемпотентность. CSV имеет UTF-8, заголовок, пустые поля означают отсутствующие значения, время — UTC Unix seconds. `demo_*` — синтетические данные, `live_*` — экспорт запущенной системы (может содержать тестовые пакеты, если тест проводился на этой же БД).
