.PHONY: check fix test

venv: pyproject.toml
	uv venv venv
	uv pip install -e .[dev] --python venv/bin/python
	touch venv

check: venv
	./venv/bin/ruff format --check --line-length 120 unsible tests
	./venv/bin/ruff check --select I,F401 unsible tests
	./venv/bin/pytest tests
	./venv/bin/ty check --python ./venv/bin/python unsible

fix: venv
	./venv/bin/ruff format --line-length 120 unsible tests
	./venv/bin/ruff check --select I,F401 --fix unsible tests
