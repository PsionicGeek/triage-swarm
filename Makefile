.PHONY: test eval backend frontend

test:
	cd backend && .venv/bin/pytest -v

eval:
	cd backend && .venv/bin/python -m evals.run_evals

backend:
	cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

frontend:
	cd frontend && npm run dev
