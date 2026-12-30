# Only "make lint" needs more than Python and git.
PYTHON ?= python3
PREFIX ?= $(HOME)/.local

.PHONY: help test lint demo picture build install uninstall clean

help:
	@echo "make test       run the tests"
	@echo "make demo       see the report for a made-up home folder"
	@echo "make install    put marooned in $(PREFIX)/bin"
	@echo "make uninstall  remove it again"
	@echo "make build      pack everything into dist/marooned.pyz"
	@echo "make lint       check style and types (needs uv)"
	@echo "make picture    draw docs/demo.svg again"
	@echo "make clean      remove what the other commands left behind"

test:
	$(PYTHON) -m unittest

demo:
	$(PYTHON) scripts/demo.py || true

picture:
	$(PYTHON) scripts/demo.py --svg docs/demo.svg

build:
	$(PYTHON) scripts/build_pyz.py dist/marooned.pyz

install: build
	mkdir -p "$(PREFIX)/bin"
	install -m 755 dist/marooned.pyz "$(PREFIX)/bin/marooned"
	@case ":$$PATH:" in \
		*":$(PREFIX)/bin:"*) echo "Installed. Now run: marooned" ;; \
		*) echo "Installed. Add $(PREFIX)/bin to your PATH, or run: $(PREFIX)/bin/marooned" ;; \
	esac

uninstall:
	rm -f "$(PREFIX)/bin/marooned"

lint:
	uvx ruff@0.16.9 check .
	uvx ruff@0.16.9 format --check .
	uvx mypy@2.5.0

clean:
	rm -rf build dist .mypy_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
