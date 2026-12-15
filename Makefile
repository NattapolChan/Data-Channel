PYTHON ?= python3

.PHONY: proto test

proto:
	$(PYTHON) -m grpc_tools.protoc -I proto --python_out=pkg/codec --pyi_out=pkg/codec proto/messages.proto

test: proto
	$(PYTHON) -m pytest -q
