"""
Точность роутера. Остальные evals вызывают поиск и синтез напрямую, минуя граф, поэтому
ошибку маршрутизации («вопрос о продукте ушёл в meta») ловит только эта проверка.

  python -m src.evals.routing
"""

import asyncio

from src.agent.graph import router
from src.evals.golden import positives

OTHER = [
    ("Привет!", "meta"),
    ("Кто ты и что умеешь?", "meta"),
    ("Спасибо, всё понятно", "meta"),
    ("Расскажи анекдот", "meta"),
    ("Оцени объём работ по семейной группе", "scope"),
    ("Какие слои затронет доработка автоплатежа и какие риски?", "scope"),
    ("Разбей на задачи историю про доставку SIM", "scope"),
    # контрольные: добавлены после настройки промпта роутера и в ней не использовались
    ("Соседка взяла мой телефон, она увидит мои расходы?", "knowledge"),
    ("Я уже за границей, не поздно оформить?", "knowledge"),
    ("А если карту перевыпустили?", "knowledge"),
    ("Кто платит за всех?", "knowledge"),
    ("Можно оставить записку для курьера?", "knowledge"),
    ("Почему кнопка серая?", "knowledge"),
    ("Добрый вечер, как дела?", "meta"),
    ("Ты человек или робот?", "meta"),
    ("Что придётся доработать на бэкенде для роуминга?", "scope"),
]


async def eval_routing():
    cases = [(x["question"], "knowledge") for x in positives()] + OTHER
    errors = []
    for question, expected in cases:
        got = (await router({"query": question}))["route"]
        if got != expected:
            errors.append((question, expected, got))
    return {"n": len(cases), "accuracy": 1 - len(errors) / len(cases), "errors": errors}


if __name__ == "__main__":
    res = asyncio.run(eval_routing())
    print(f"routing accuracy={res['accuracy']:.3f} n={res['n']}")
    for question, expected, got in res["errors"]:
        print(f"  {expected} -> {got}: {question}")
