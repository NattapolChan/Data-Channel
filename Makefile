PYTHON ?= python3
export PATH := $(shell go env GOPATH 2>/dev/null)/bin:$(PATH)
MODULE := github.com/NattapolChan/GeneralRobotics-TakeHome

.PHONY: proto proto-py proto-go test test-py test-go cloud bench

proto: proto-py proto-go

proto-py:
	$(PYTHON) -m grpc_tools.protoc -Ipkg/codec=proto --python_out=. --pyi_out=. proto/messages.proto
	$(PYTHON) -m grpc_tools.protoc -Ipkg/codec=proto --python_out=. --pyi_out=. --grpc_python_out=. proto/control.proto

proto-go:
	protoc -I proto --go_out=. --go_opt=module=$(MODULE) --go-grpc_out=. --go-grpc_opt=module=$(MODULE) proto/control.proto

test: test-py test-go

test-py: proto-py
	$(PYTHON) -m pytest -q

test-go: proto-go
	PYTHON=$(PYTHON) go test -race -count=1 ./...

cloud: proto-go
	go build -o bin/cloud ./cloud_service/cmd/cloud

# using tc netem to emulate network across machine
LINK ?= delay 25ms 5ms rate 20mbit
BENCH := docker compose run --rm --no-deps -T --entrypoint sh robot -c

bench:
	docker compose build robot
	$(BENCH) "exec python -m bench.latency"
	$(BENCH) "ip link set lo mtu 1500 && tc qdisc add dev lo root netem $(LINK) && \
		exec python -m bench.latency --label 'emulated link, each way $(LINK)'"
