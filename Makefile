PYTHON ?= python3

.PHONY: proto test test-py test-go

proto:
	$(PYTHON) -m grpc_tools.protoc -I proto --python_out=pkg/codec --pyi_out=pkg/codec proto/messages.proto

test: test-py test-go

test-py: proto
	$(PYTHON) -m pytest -q

test-go:
	PYTHON=$(PYTHON) go test -race ./...
