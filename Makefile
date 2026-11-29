.PHONY: dev up up-full down test lint typecheck migrate import-fixture build audit clean

dev:
	./scripts/task.sh dev

up:
	./scripts/task.sh up

up-full:
	./scripts/task.sh up-full

down:
	./scripts/task.sh down

test:
	./scripts/task.sh test

lint:
	./scripts/task.sh lint

typecheck:
	./scripts/task.sh typecheck

migrate:
	./scripts/task.sh migrate

import-fixture:
	./scripts/task.sh import-fixture

build:
	./scripts/task.sh build

audit:
	./scripts/task.sh audit

clean:
	./scripts/task.sh clean
