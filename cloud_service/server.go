package cloudservice

import (
	"context"
	"crypto/subtle"
	"errors"
	"io"
	"log"
	"sync"
	"time"

	controlv1 "github.com/NattapolChan/GeneralRobotics-TakeHome/gen/go/control/v1"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

type Players interface {
	Start(robotID, sessionID, spawnToken string) (exited <-chan struct{}, err error)
	Stop(sessionID string)
}

type ServerConfig struct {
	HeartbeatInterval  time.Duration
	RegisterTimeout    time.Duration // for the first message on RobotStream and PlayerStream
	PlayerReadyTimeout time.Duration
	MeshReadyTimeout   time.Duration
}

type Server struct {
	controlv1.UnimplementedControlServiceServer
	registry *Registry
	players  Players
	auth     Authenticator
	cfg      ServerConfig

	mu         sync.Mutex
	streams    map[string]*robotStream // robotID -> its open RobotStream
	connecting map[string]*connecting  // sessionID -> ConnectToRobot waiting for its Player and robot
}

type connecting struct {
	robotID     string
	spawnToken  string
	playerReady chan string // Player's endpoint
	meshReady   chan *controlv1.MeshReadyAck
}

type robotStream struct {
	mu     sync.Mutex
	stream controlv1.ControlService_RobotStreamServer
}

func (rs *robotStream) send(d *controlv1.CloudDirective) error {
	rs.mu.Lock()
	defer rs.mu.Unlock()
	return rs.stream.Send(d)
}

func NewServer(registry *Registry, players Players, auth Authenticator, cfg ServerConfig) *Server {
	return &Server{
		registry:   registry,
		players:    players,
		auth:       auth,
		cfg:        cfg,
		streams:    map[string]*robotStream{},
		connecting: map[string]*connecting{},
	}
}

func (s *Server) RobotStream(stream controlv1.ControlService_RobotStreamServer) error {
	caller, err := identity(stream.Context(), s.auth)
	if err != nil {
		return err
	}
	first, err := recvWithin(s.cfg.RegisterTimeout, stream.Recv)
	if err != nil {
		return err
	}
	reg := first.GetRegister()
	if reg == nil || reg.RobotId == "" || reg.InstanceId == "" {
		return status.Error(codes.InvalidArgument, "first message must be register with robot_id and instance_id")
	}
	robotID, instanceID := reg.RobotId, reg.InstanceId
	if caller != robotID {
		return status.Errorf(codes.PermissionDenied, "%q may not register as robot %q", caller, robotID)
	}

	dropped, err := s.registry.Register(robotID, instanceID)
	if err != nil {
		return status.Error(codes.AlreadyExists, err.Error())
	}
	s.players.Stop(dropped)
	log.Printf("robot %s registered (instance %s)", robotID, instanceID)

	rs := &robotStream{stream: stream}
	if err := rs.send(s.registerAck(s.registry.SessionID(robotID))); err != nil {
		return err
	}
	s.mu.Lock()
	s.streams[robotID] = rs
	s.mu.Unlock()
	defer func() {
		s.mu.Lock()
		if s.streams[robotID] == rs {
			delete(s.streams, robotID)
		}
		s.mu.Unlock()
		log.Printf("robot %s stream closed", robotID)
	}()

	for {
		ev, err := stream.Recv()
		if errors.Is(err, io.EOF) { // clean shutdown
			s.players.Stop(s.registry.MarkOffline(robotID, instanceID))
			return nil
		}
		if err != nil {
			return err
		}
		switch e := ev.Event.(type) {
		case *controlv1.RobotEvent_Heartbeat:
			if err := s.registry.Heartbeat(robotID, instanceID); err != nil {
				return status.Error(codes.NotFound, err.Error()) // robot must register again
			}
		case *controlv1.RobotEvent_MeshReady:
			s.deliverMeshReady(e.MeshReady)
		default:
			return status.Error(codes.InvalidArgument, "unexpected event")
		}
	}
}

func (s *Server) ListRobots(ctx context.Context, _ *controlv1.ListRobotsRequest) (*controlv1.ListRobotsResponse, error) {
	if _, err := identity(ctx, s.auth); err != nil {
		return nil, err
	}
	resp := &controlv1.ListRobotsResponse{}
	for _, info := range s.registry.List() {
		resp.Robots = append(resp.Robots, &controlv1.RobotInfo{
			RobotId:         info.ID,
			Status:          toProtoStatus(info.Status),
			LastHeartbeatNs: info.LastHeartbeat.UnixNano(),
		})
	}
	return resp, nil
}

func (s *Server) ConnectToRobot(ctx context.Context, req *controlv1.ConnectToRobotRequest) (*controlv1.ConnectToRobotResponse, error) {
	user, err := identity(ctx, s.auth)
	if err != nil {
		return nil, err
	}
	robotID := req.RobotId
	sess, err := s.registry.BeginConnect(robotID)
	if err != nil {
		return nil, toStatus(err)
	}
	connected := false
	defer func() {
		if !connected {
			s.endSession(robotID, sess.ID, "connect failed")
		}
	}()

	c := &connecting{robotID: robotID, spawnToken: randomHex(),
		playerReady: make(chan string, 1), meshReady: make(chan *controlv1.MeshReadyAck, 1)}
	s.mu.Lock()
	s.connecting[sess.ID] = c
	rs := s.streams[robotID]
	s.mu.Unlock()
	defer func() {
		s.mu.Lock()
		delete(s.connecting, sess.ID)
		s.mu.Unlock()
	}()
	if rs == nil {
		return nil, status.Error(codes.Unavailable, "robot has no control stream")
	}

	playerEP, err := s.startPlayer(ctx, sess.ID, c)
	if err != nil {
		return nil, err
	}

	start := &controlv1.StartMeshDirective{
		SessionId: sess.ID, SessionToken: sess.Token, PlayerEndpoint: playerEP}
	if err := rs.send(&controlv1.CloudDirective{Directive: &controlv1.CloudDirective_StartMesh{StartMesh: start}}); err != nil {
		return nil, status.Errorf(codes.Unavailable, "send start mesh: %v", err)
	}

	timer := time.NewTimer(s.cfg.MeshReadyTimeout)
	defer timer.Stop()
	var ready *controlv1.MeshReadyAck
	select {
	case ready = <-c.meshReady:
	case <-timer.C:
		return nil, status.Error(codes.DeadlineExceeded, "robot did not join the mesh in time")
	case <-ctx.Done():
		return nil, status.FromContextError(ctx.Err()).Err()
	}
	if !ready.Success {
		return nil, status.Errorf(codes.Internal, "robot failed to join the mesh: %s", ready.ErrorMessage)
	}
	if err := s.registry.CompleteConnect(robotID, sess.ID); err != nil {
		return nil, status.Error(codes.Aborted, "session ended while connecting")
	}

	connected = true
	log.Printf("session %s started for robot %s by user %s", sess.ID, robotID, user)
	return &controlv1.ConnectToRobotResponse{
		SessionId:      sess.ID,
		SessionToken:   sess.Token,
		PlayerEndpoint: playerEP,
		RobotEndpoint:  ready.RobotEndpoint,
	}, nil
}

func (s *Server) startPlayer(ctx context.Context, sessionID string, c *connecting) (string, error) {
	exited, err := s.players.Start(c.robotID, sessionID, c.spawnToken)
	if err != nil {
		return "", status.Errorf(codes.Internal, "start player: %v", err)
	}
	timer := time.NewTimer(s.cfg.PlayerReadyTimeout)
	defer timer.Stop()
	select {
	case ep := <-c.playerReady:
		return ep, nil
	case <-exited:
		return "", status.Error(codes.Internal, "player exited before registering")
	case <-timer.C:
		return "", status.Error(codes.DeadlineExceeded, "player did not register in time")
	case <-ctx.Done():
		return "", status.FromContextError(ctx.Err()).Err()
	}
}

func (s *Server) PlayerStream(stream controlv1.ControlService_PlayerStreamServer) error {
	reg, err := recvWithin(s.cfg.RegisterTimeout, stream.Recv)
	if err != nil {
		return err
	}
	s.mu.Lock()
	c := s.connecting[reg.SessionId]
	s.mu.Unlock()
	if c == nil || subtle.ConstantTimeCompare([]byte(c.spawnToken), []byte(reg.SpawnToken)) != 1 {
		return status.Error(codes.PermissionDenied, "unknown session or wrong spawn token")
	}
	select {
	case c.playerReady <- reg.PlayerEndpoint:
	default:
		return status.Error(codes.AlreadyExists, "player already registered")
	}
	if err := stream.Send(&controlv1.RegisterPlayerAck{}); err != nil {
		return err
	}
	for {
		if _, err := stream.Recv(); err != nil {
			break
		}
	}
	s.endSession(c.robotID, reg.SessionId, "player exited")
	return nil
}

func (s *Server) DisconnectFromRobot(ctx context.Context, req *controlv1.DisconnectRequest) (*controlv1.DisconnectResponse, error) {
	if _, err := identity(ctx, s.auth); err != nil {
		return nil, err
	}
	if err := s.registry.CheckToken(req.RobotId, req.SessionId, req.SessionToken); err != nil {
		return nil, toStatus(err)
	}
	s.endSession(req.RobotId, req.SessionId, "user disconnected")
	return &controlv1.DisconnectResponse{}, nil
}

// recvWithin bounds a stream's first Recv. On timeout the handler returns, which cancels
// the stream and unblocks the Recv left behind.
func recvWithin[T any](d time.Duration, recv func() (T, error)) (T, error) {
	type result struct {
		msg T
		err error
	}
	ch := make(chan result, 1)
	go func() {
		msg, err := recv()
		ch <- result{msg, err}
	}()
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case r := <-ch:
		return r.msg, r.err
	case <-timer.C:
		var zero T
		return zero, status.Error(codes.DeadlineExceeded, "no registration in time")
	}
}

// HandleExpired = callback for robots that fails liveliness sweep check
func (s *Server) HandleExpired(e Expired) {
	log.Printf("robot %s missed heartbeats, marked offline", e.RobotID)
	s.players.Stop(e.SessionID)
}

func (s *Server) endSession(robotID, sessionID, reason string) {
	if s.registry.EndSession(robotID, sessionID) != nil {
		return
	}
	log.Printf("session %s for robot %s ended: %s", sessionID, robotID, reason)
	s.players.Stop(sessionID)
	s.mu.Lock()
	rs := s.streams[robotID]
	s.mu.Unlock()
	if rs != nil {
		stop := &controlv1.StopMeshDirective{SessionId: sessionID, Reason: reason}
		_ = rs.send(&controlv1.CloudDirective{Directive: &controlv1.CloudDirective_StopMesh{StopMesh: stop}})
	}
}

func (s *Server) deliverMeshReady(ack *controlv1.MeshReadyAck) {
	s.mu.Lock()
	c := s.connecting[ack.SessionId]
	s.mu.Unlock()
	if c != nil {
		select {
		case c.meshReady <- ack:
		default:
		}
	}
}

func (s *Server) registerAck(sessionID string) *controlv1.CloudDirective {
	return &controlv1.CloudDirective{Directive: &controlv1.CloudDirective_RegisterAck{RegisterAck: &controlv1.RegisterRobotAck{
		HeartbeatIntervalMs: s.cfg.HeartbeatInterval.Milliseconds(),
		HeartbeatTtlMs:      s.registry.ttl.Milliseconds(), // the registry's lease is the one truth
		SessionId:           sessionID,
	}}}
}

func toProtoStatus(st Status) controlv1.RobotStatus {
	switch st {
	case StatusOnline:
		return controlv1.RobotStatus_ROBOT_STATUS_ONLINE
	case StatusConnecting:
		return controlv1.RobotStatus_ROBOT_STATUS_CONNECTING
	case StatusInSession:
		return controlv1.RobotStatus_ROBOT_STATUS_IN_SESSION
	default:
		return controlv1.RobotStatus_ROBOT_STATUS_OFFLINE
	}
}

func toStatus(err error) error {
	switch {
	case errors.Is(err, ErrRobotNotFound), errors.Is(err, ErrSessionMismatch):
		return status.Error(codes.NotFound, err.Error())
	case errors.Is(err, ErrRobotBusy):
		return status.Error(codes.FailedPrecondition, err.Error())
	case errors.Is(err, ErrInvalidToken):
		return status.Error(codes.PermissionDenied, err.Error())
	default:
		return status.Error(codes.Internal, err.Error())
	}
}
