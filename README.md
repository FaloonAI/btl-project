# BTL Project

Локальный анализатор личных переписок Telegram. Загружает `result.json`, считает статистику без интернета, хранит данные в SQLite и запускает LLM-анализ только по кнопке.

## Запуск

```bash
docker compose up --build
```

Откройте `http://localhost:8000`.

Для запуска без Docker:

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Что уже работает

- Импорт личного Telegram JSON-экспорта.
- Проверка, что чат не групповой.
- Повторная загрузка: объединить без дублей или сохранить отдельной версией.
- Подробные метрики: активность, heatmap, баланс, ответы, паузы, медиа, реакции, стрики, первая/последняя треть.
- Упрощённая сводка без LLM.
- Ручные аннотации периодов.
- LLM-анализ по кнопке, с анонимизацией и кэшем.
- Preview LLM payload с текстом сообщений, скрытым по умолчанию.
- Опциональное включение аннотаций в LLM.
- Редактирование LLM provider/base URL/model/API key из UI без раскрытия ключа.
- Выбор `self_identifier`.
- Базовый цифровой портрет по сообщениям пользователя во всех чатах.
- LLM-интерпретация цифрового портрета.
- Экспорт локального Markdown/HTML-отчёта без нового LLM-вызова.
- Удаление чата каскадом.
- Полная очистка всех локальных данных.
- Просмотр и очистка локального кэша без удаления чатов.
- Настройка TTL кэша из UI.
- Одноразовое предупреждение перед первым импортом в браузере.

## LLM

Скопируйте `.env.example` в `.env` и заполните ключ. Базовые метрики работают без `.env` и без интернета.

OpenAI:

```env
LLM_API_KEY=...
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
```

Gemini:

```env
LLM_API_KEY=...
LLM_PROVIDER=gemini
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta
LLM_MODEL=gemini-2.5-flash
```

Groq или другой OpenAI-compatible endpoint:

```env
LLM_API_KEY=...
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=llama-3.1-70b-versatile
```

Модель должна быть указана в `config.json` в `allowed_llm_models`. Provider, base URL, model и API key можно изменить во вкладке `Настройки`; существующий API key в UI не показывается.

LLM-кэш учитывает сообщения, модель, provider, prompt, лимит контекста и флаг аннотаций. Для принудительного обновления используется кнопка `Обновить аналитику` или API:

```text
POST /api/chats/{chat_id}/llm?refresh=true
```

Preview payload доступен без запуска LLM:

```text
GET /api/chats/{chat_id}/llm/payload
```

По умолчанию текст сообщений в preview скрыт. Для явной проверки полного payload используйте чекбокс `Текст в preview` или API:

```text
GET /api/chats/{chat_id}/llm/payload?include_text=true
```

## Troubleshooting LLM

`429 Too Many Requests` у OpenAI обычно означает лимиты или billing OpenAI API. ChatGPT Pro не равен API-биллингу.

Проверьте:
- `https://platform.openai.com/settings/organization/billing/overview`
- `https://platform.openai.com/settings/organization/limits`

`404 Not Found` у Gemini обычно означает неверное имя модели для выбранного endpoint. Попробуйте `gemini-2.5-flash` и проверьте список моделей в Google AI Studio.

После изменения `.env` перезапустите контейнер:

```bash
docker compose up --build -d
```

Если API-ключ попал в ошибку, лог или чат, перевыпустите ключ у провайдера.

## Данные и приватность

- SQLite хранится в `data/btl.sqlite`.
- `.env` не коммитится.
- Базовая статистика и цифровой портрет считаются локально.
- В LLM отправляется только анонимизированная облегчённая версия сообщений и компактные метрики.
- Preview LLM payload по умолчанию скрывает текст сообщений на экране.
- Аннотации отправляются в LLM только если включён чекбокс `Включить аннотации`.
- Удаление чата из UI удаляет сообщения, метрики, LLM-сводки, аннотации и связанный кэш.
- Полная очистка данных из UI удаляет все чаты, сообщения, метрики, LLM-сводки, аннотации, кэш и `self_identifier`.
- Тексты ошибок LLM очищаются от API-ключа перед возвратом в API/UI.

Полная очистка через API:

```text
DELETE /api/data
```

Экспорт отчёта по чату:

```text
GET /api/chats/{chat_id}/export.md
GET /api/chats/{chat_id}/export.html
```

Отчёт включает основные метрики, активные дни/недели/месяцы, heatmap summary, медиа/реакции по участникам, аннотации, цифровой портрет при выбранном `self_identifier` и уже сохранённую LLM-сводку, если она есть в локальной SQLite. Новый LLM-запрос при экспорте не выполняется.

Управление кэшем:

```text
GET /api/cache
DELETE /api/cache
PUT /api/cache/settings
```

Редактирование LLM-настроек:

```text
PUT /api/llm/settings
```

## Структура

- `app/telegram_parser.py` — парсер Telegram JSON.
- `app/preprocess.py` — нормализация, облегчённая версия для LLM и анонимизация.
- `app/metrics.py` — статистика, упрощённая сводка и компактные метрики для LLM.
- `app/profile.py` — цифровой портрет пользователя.
- `app/annotations.py` — аннотации периодов.
- `app/cache.py` — TTL-логика кэша.
- `app/db.py` — SQLite-схема и настройки.
- `app/main.py` — FastAPI API и отдача frontend.
- `frontend/` — статический интерфейс.
- `config.json` — пороги, TTL, лимиты и список моделей.

## Проверки

```bash
ruff check .
pytest
```

Smoke-тест против запущенного приложения:

```bash
python scripts/http_smoke.py --base-url http://localhost:8000
```

## Возможные следующие шаги

- Улучшить визуализацию портрета и сравнение периодов.
- Добавить экспорт отчёта в PDF.
- Добавить browser-level e2e smoke-тест основного сценария.
- Добавить расширенное управление списком allowed models из UI.
