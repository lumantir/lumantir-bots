IMAGE ?= ghcr.io/lumantir/lumantir-bots

.PHONY: test build discord slack telegram stop

test:
	python -m pytest

build:
	docker build -t $(IMAGE) .

discord slack telegram:
	docker compose --profile $@ up -d

stop:
	docker compose --profile discord --profile slack --profile telegram down
