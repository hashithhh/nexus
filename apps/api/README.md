# research-api

FastAPI backend for the Multi-Agent AI Research Platform.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

API docs: http://localhost:8000/docs

## Migrations
```bash
alembic upgrade head
```

## Tests
```bash
pytest
```
