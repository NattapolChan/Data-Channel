package main

import (
	"context"
	"flag"
	"log"
	"net"
	"os/signal"
	"syscall"
	"time"

	cs "github.com/NattapolChan/GeneralRobotics-TakeHome/cloud_service"
	controlv1 "github.com/NattapolChan/GeneralRobotics-TakeHome/gen/go/control/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/keepalive"
)

func main() {
	// NOTE: to protect the port in docker
	listen := flag.String("listen", ":50051", "gRPC listen address")
	python := flag.String("python", "python3", "Python interpreter for Players")
	playerDir := flag.String("player-dir", ".", "repo root, where `python -m cloud_service.player` runs")
	advertiseHost := flag.String("advertise-host", "127.0.0.1", "host robots and users dial to reach Players")
	flag.Parse()

	registry := cs.NewRegistry(cs.HeartbeatTTL, time.Now)
	var srv *cs.Server
	players := cs.NewPlayerManager(cs.PlayerManagerConfig{
		Command:       []string{*python, "-m", "cloud_service.player"},
		Dir:           *playerDir,
		AdvertiseHost: *advertiseHost,
		ReadyTimeout:  cs.PlayerReadyTimeout,
		StopTimeout:   cs.PlayerStopTimeout,
		OnExit: func(robotID, sessionID string, err error) {
			srv.HandlePlayerExit(robotID, sessionID, err)
		},
	})
	srv = cs.NewServer(registry, players, cs.ServerConfig{
		HeartbeatInterval: cs.HeartbeatInterval,
		HeartbeatTTL:      cs.HeartbeatTTL,
		MeshReadyTimeout:  cs.MeshReadyTimeout,
	})

	lis, err := net.Listen("tcp", *listen)
	if err != nil {
		log.Fatalf("listen: %v", err)
	}
	gs := grpc.NewServer(
		grpc.KeepaliveParams(keepalive.ServerParameters{Time: cs.KeepaliveTime, Timeout: cs.KeepaliveTimeout}),
		grpc.KeepaliveEnforcementPolicy(keepalive.EnforcementPolicy{MinTime: cs.KeepaliveMinTime, PermitWithoutStream: true}),
	)
	controlv1.RegisterControlServiceServer(gs, srv)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	go registry.RunSweeper(ctx, cs.SweepInterval, srv.HandleExpired)

	stopped := make(chan struct{})
	go func() {
		<-ctx.Done()
		shutdown(gs)
		close(stopped)
	}()

	log.Printf("cloud service listening on %s", lis.Addr())
	if err := gs.Serve(lis); err != nil {
		log.Fatalf("serve: %v", err)
	}
	<-stopped
	players.StopAll()
	log.Print("cloud service stopped")
}

// shutdown (after draining in-flight calls), and forced finish after a timeout.
func shutdown(gs *grpc.Server) {
	done := make(chan struct{})
	go func() {
		gs.GracefulStop()
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(cs.ShutdownTimeout):
		gs.Stop()
	}
}
