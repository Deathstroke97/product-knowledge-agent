# Product Knowledge Agent

Агент отвечает на вопросы «как работает продукт» по внутренней документации и показывает источник. Он рассчитан на саппорт, Product Owner, аналитиков и QA, которым иначе приходится искать по десяткам страниц или спрашивать разработчиков.

> Все данные в репозитории вымышлены. Оператора «Орбита Мобайл», его страниц, кодов ошибок и цен не существует. Проект сначала работал на закрытой документации, для публикации корпус и вопросы написаны заново.

## Что умеет

- Отвечает по документации со ссылками на страницы.
- Понимает скриншот: читает экран и ищет его описание.
- Разбирает объём работ по user story и ждёт подтверждения или правок от человека.
- Отказывается, если ответа в источниках нет или нужна диагностика живой операции.

## Архитектура

```mermaid
flowchart LR
    UI["Next.js"] -->|SSE| API["Starlette API"]
    API --> I["ingest + vision"]
    I --> R{router}
    R -->|knowledge| S[retrieve] --> G{grade}
    G -->|мало данных| F[refine] --> S
    G -->|достаточно| A[answer]
    R -->|scope| SR[scope_retrieve] --> P[scope_plan] --> H{человек}
    H -->|правки| P
    H -->|approve| E[готово]
    R -->|meta| M[карточка возможностей]
    S -.->|MCP| K["MCP-сервер"]
    SR -.->|MCP| K
    K --> Q[("Qdrant + BM25")]
```

| Часть | Решение |
| --- | --- |
| Агент | LangGraph: ветвление, цикл уточнения запроса, human-in-the-loop |
| Доступ к знаниям | собственный MCP-сервер, три инструмента |
| Поиск | Qdrant + BM25, слияние RRF |
| Скриншоты | Claude |
| Ответ | GPT-4o, модель меняется через env |
| Интерфейс | Next.js 15, стриминг через SSE |
| Качество | 36 вопросов с источником, 5 на честный отказ, LLM-судья |

Почему выбрано именно так, описано в [ARCHITECTURE.md](ARCHITECTURE.md).

## Запуск

Нужны Docker, Python 3.13, Node.js 20 и ключ OpenAI. Для скриншотов нужен ещё ключ Anthropic.

```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                  # вписать ключи

docker compose up -d                  # Qdrant
python src/index.py --all --recreate  # индекс демо-корпуса
python -m web.app                     # API на :8000
```

Во втором терминале:

```bash
cd frontend && npm ci && npm run dev  # http://localhost:3000
```

Или без интерфейса:

```bash
python -m src.agent.run "Что значит ошибка ES410?"
python -m src.agent.run "Что делать?" --image data/demo/orbita-self-service/images/esim-expired.png
python -m src.agent.run "Оцени объём работ по семейной группе"
```

## Проверка

```bash
python src/smoke_test.py          # поиск
python src/mcp_smoke.py           # MCP-сервер, включая протокол
python -m src.evals.run_evals     # dense и hybrid, судья; пишет EVALS.md
```

## Своя документация

Скрипты `list_tree.py`, `probe_pages.py`, `parse_page.py` и `enrich_images.py` выгружают страницы Confluence Data Center в markdown. Адрес, токен и ID страниц задаются в `.env`. Для индексации своей выгрузки укажите `CORPUS_DIR` и `EPIC_SLUG`.

## Ограничения

- Это локальное демо: в API нет авторизации, его нельзя открывать в интернет.
- Состояние диалога хранится в памяти и теряется при перезапуске.
- Запросы идут через одну MCP-сессию по очереди, под нагрузку это не рассчитано.
- Корпус маленький, 5 страниц. На нём виден механизм, а не качество на большой базе.
