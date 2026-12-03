# ML-сервис

Прогноз даты готовности партии и оценка риска брака по трём уровням с объяснением факторов.

## Стек

- Python 3.12, FastAPI
- pandas, numpy, scikit-learn, LightGBM
- SHAP, joblib
- pytest

## Функции

| Модель | Тип | Метрика приёмки |
|--------|-----|-----------------|
| Прогноз даты готовности | регрессия (LightGBM) | MAE ≤ 3 суток на 20 % отложенных партий |
| Риск брака | классификация 3 класса | macro-F1 + матрица ошибок; топ-3 фактора через SHAP для карточки |

## Взаимодействие

- **SQL (read-only роль `ml_readonly`) → ML:** суточные признаки партий из таблицы `batch_daily_features`.
- **Backend → ML:** `POST /predict` — `{batch_ids: [...]}`.
- **ML → Backend:** `{batch_id, ready_date, days_left, risk_level, probabilities, top_factors[]}`; backend сохраняет результат в `predictions`.
- **Генератор (офлайн) → ML:** CSV с ~200 завершёнными партиями для обучения.

## Важно

Модель восстанавливает правило синтетического генератора, а не физику созревания. Ограничение обязательно фиксируется в отчёте.

Структура: `train.py`, `serve/`, `artifacts/{version}/` (артефакты в git не коммитятся).

## Структура

```
ml/
├─ train.py        # офлайн-обучение, split 80/20 по партиям
├─ serve/          # FastAPI: POST /predict, GET /model/info
└─ artifacts/      # версии моделей (в git не коммитятся)
```

В git попадает только `artifacts/{version}/model_info.json` — версия и метрики
на отложенной выборке.
