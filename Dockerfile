# Go control plane: generated stubs are git-ignored, so the build generates them.
FROM golang:1.26-bookworm AS go-build
RUN apt-get update && apt-get install -y --no-install-recommends protobuf-compiler \
    && rm -rf /var/lib/apt/lists/*
RUN go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.12 \
    && go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.6.2
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY Makefile ./
COPY proto proto
COPY cloud_service cloud_service
RUN CGO_ENABLED=0 make cloud

# Data plane: Robot and User run this image; iproute2 provides tc for network fault injection.
FROM python:3.11-slim AS python
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 make \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN make proto-py PYTHON=python

# Cloud: the Go service plus Python, because Players run as its subprocesses.
FROM python AS cloud
COPY --from=go-build /src/bin/cloud /usr/local/bin/cloud
ENTRYPOINT ["cloud", "--python", "python", "--player-dir", "/app"]
