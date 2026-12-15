package pubsub

import "context"

type Message struct {
	Topic       string
	Payload     []byte
	TimestampNs int64
}

type Handler func(msg Message)

type NodeConfig struct {
	ListenEndpoint string   //  "tcp/0.0.0.0:7447"
	ConnectPeers   []string // ["tcp/robot-1:7447", "tcp/user-1:7448"]
}

type PubSub interface {
	Start(ctx context.Context, cfg NodeConfig) (boundEndpoint string, err error)
	AddPeer(endpoint string) error
	Publish(ctx context.Context, topic string, payload []byte) error
	Subscribe(ctx context.Context, topic string, handler Handler) (unsubscribe func() error, err error)
	Close() error
}
