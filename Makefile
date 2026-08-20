.PHONY: install bootstrap run test lint clean doctor analytics

install:
	python -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -r requirements.txt

bootstrap:
	FLASK_APP=run.py .venv/bin/flask bootstrap

run:
	.venv/bin/python run.py

doctor:
	FLASK_APP=run.py .venv/bin/flask doctor

analytics:
	FLASK_APP=run.py .venv/bin/flask run-analytics

test:
	.venv/bin/pytest

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .coverage htmlcov
