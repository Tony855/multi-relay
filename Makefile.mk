.PHONY: help install dev test lint fmt clean build

help:
	@echo "install  安装到系统"
	@echo "dev      开发环境"
	@echo "test     跑测试"
	@echo "lint     静态检查"
	@echo "fmt      格式化"
	@echo "build    构建 wheel"

install:
	./install.sh

dev:
	python3 -m venv .venv
	.venv/bin/pip install -e ".[dev]"

test:
	.venv/bin/pytest

lint:
	.venv/bin/ruff check src tests
	.venv/bin/mypy src

fmt:
	.venv/bin/ruff check --fix src tests
	.venv/bin/ruff format src tests

build:
	.venv/bin/python -m build

clean:
	rm -rf build dist *.egg-info .pytest_cache .ruff_cache .mypy_cache .coverage
	find . -type d -name __pycache__ -exec rm -rf {} +