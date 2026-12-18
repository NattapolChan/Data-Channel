package cloudservice

import (
	"context"
	"errors"
	"net"
	"slices"
	"sync"
	"testing"
	"time"

	controlv1 "github.com/NattapolChan/GeneralRobotics-TakeHome/gen/go/control/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"
)

const (
	testMeshReadyTimeout = 300 * time.Millisecond
	testPlayerTimeout    = 300 * time.Millisecond
	testRegisterTimeout  = 300 * time.Millisecond
	testTTL              = time.Hour // long, so leases never expire mid-test
	testStreamTimeout    = 10 * time.Second
	directiveWait        = 2 * time.Second
	fakePlayerEP         = "tcp/player:1"
	fakeRobotEP          = "tcp/robot:2"
)

const testUser = "u1"

// as attaches the mock bearer token, which is the caller's own id.
func as(id string) context.Context {
	return metadata.AppendToOutgoingContext(context.Background(), "authorization", "Bearer "+id)
}

type fakePlayers struct {
	client   controlv1.ControlServiceClient
	mu       sync.Mutex
	startErr error
	silent   bool
	stopped  []string
	kill     map[string]context.CancelFunc
}

func (f *fakePlayers) Start(_, sessionID, spawnToken string) (<-chan struct{}, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.startErr != nil {
		return nil, f.startErr
	}
	ctx, cancel := context.WithCancel(context.Background())
	f.kill[sessionID] = cancel
	exited := make(chan struct{})
	go func() {
		defer close(exited)
		if f.silent {
			<-ctx.Done()
			return
		}
		stream, err := f.client.PlayerStream(ctx)
		if err != nil {
			return
		}
		reg := &controlv1.RegisterPlayerRequest{SessionId: sessionID, SpawnToken: spawnToken, PlayerEndpoint: fakePlayerEP}
		if stream.Send(reg) == nil {
			_, _ = stream.Recv()
		}
		<-ctx.Done()
	}()
	return exited, nil
}

func (f *fakePlayers) Stop(sessionID string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.stopped = append(f.stopped, sessionID)
	if kill := f.kill[sessionID]; kill != nil {
		kill()
	}
}

func (f *fakePlayers) wasStopped(sessionID string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Contains(f.stopped, sessionID)
}

type harness struct {
	srv     *Server
	client  controlv1.ControlServiceClient
	players *fakePlayers
}

func newHarness(t *testing.T) *harness {
	t.Helper()
	players := &fakePlayers{kill: map[string]context.CancelFunc{}}
	srv := NewServer(NewRegistry(testTTL, testTTL, time.Now), players, MockAuth{}, ServerConfig{
		HeartbeatInterval:  HeartbeatInterval,
		RegisterTimeout:    testRegisterTimeout,
		PlayerReadyTimeout: testPlayerTimeout,
		MeshReadyTimeout:   testMeshReadyTimeout,
	})
	lis := bufconn.Listen(1 << 20)
	gs := grpc.NewServer()
	controlv1.RegisterControlServiceServer(gs, srv)
	go func() { _ = gs.Serve(lis) }()
	t.Cleanup(gs.Stop)

	// in-memory grpc
	conn, err := grpc.NewClient("passthrough:///bufnet",
		grpc.WithContextDialer(func(ctx context.Context, _ string) (net.Conn, error) { return lis.DialContext(ctx) }),
		grpc.WithTransportCredentials(insecure.NewCredentials()))
	mustNil(t, err)
	t.Cleanup(func() { _ = conn.Close() })
	players.client = controlv1.NewControlServiceClient(conn)
	t.Cleanup(func() {
		players.mu.Lock()
		defer players.mu.Unlock()
		for _, kill := range players.kill {
			kill()
		}
	})
	return &harness{srv: srv, client: players.client, players: players}
}

type fakeRobot struct {
	stream     controlv1.ControlService_RobotStreamClient
	cancel     context.CancelFunc
	directives chan *controlv1.CloudDirective
	done       chan error
}

func (h *harness) connectRobot(t *testing.T, robotID, instanceID string, autoAck bool) (*fakeRobot, *controlv1.RegisterRobotAck) {
	t.Helper()
	ctx, cancel := context.WithTimeout(as(robotID), testStreamTimeout)
	t.Cleanup(cancel)
	stream, err := h.client.RobotStream(ctx)
	mustNil(t, err)
	reg := &controlv1.RegisterRobotRequest{RobotId: robotID, InstanceId: instanceID}
	mustNil(t, stream.Send(&controlv1.RobotEvent{Event: &controlv1.RobotEvent_Register{Register: reg}}))
	first, err := stream.Recv()
	mustNil(t, err)

	r := &fakeRobot{stream: stream, cancel: cancel, directives: make(chan *controlv1.CloudDirective, 8), done: make(chan error, 1)}
	go func() {
		for {
			d, err := stream.Recv()
			if err != nil {
				r.done <- err
				return
			}
			if start := d.GetStartMesh(); start != nil && autoAck {
				ack := &controlv1.MeshReadyAck{SessionId: start.SessionId, Success: true, RobotEndpoint: fakeRobotEP}
				_ = stream.Send(&controlv1.RobotEvent{Event: &controlv1.RobotEvent_MeshReady{MeshReady: ack}})
			}
			r.directives <- d
		}
	}()
	return r, first.GetRegisterAck()
}

func (r *fakeRobot) next(t *testing.T) *controlv1.CloudDirective {
	t.Helper()
	select {
	case d := <-r.directives:
		return d
	case <-time.After(directiveWait):
		t.Fatal("no directive received")
		return nil
	}
}

func (h *harness) status(t *testing.T, robotID string) controlv1.RobotStatus {
	t.Helper()
	resp, err := h.client.ListRobots(as(testUser), &controlv1.ListRobotsRequest{})
	mustNil(t, err)
	for _, info := range resp.Robots {
		if info.RobotId == robotID {
			return info.Status
		}
	}
	t.Fatalf("robot %q not listed", robotID)
	return 0
}

func (h *harness) connect(robotID string) (*controlv1.ConnectToRobotResponse, error) {
	return h.client.ConnectToRobot(as(testUser), &controlv1.ConnectToRobotRequest{RobotId: robotID})
}

func wantCode(t *testing.T, err error, code codes.Code) {
	t.Helper()
	if status.Code(err) != code {
		t.Fatalf("got %v, want %v", err, code)
	}
}

func waitFor(t *testing.T, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(directiveWait)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatal("condition not met")
		}
		time.Sleep(10 * time.Millisecond)
	}
}

func TestRegisterAndList(t *testing.T) {
	h := newHarness(t)
	_, ack := h.connectRobot(t, "r1", "a", false)
	if ack.HeartbeatIntervalMs != HeartbeatInterval.Milliseconds() || ack.HeartbeatTtlMs != testTTL.Milliseconds() || ack.SessionId != "" {
		t.Fatalf("ack %+v", ack)
	}
	if got := h.status(t, "r1"); got != controlv1.RobotStatus_ROBOT_STATUS_ONLINE {
		t.Fatalf("status %v", got)
	}
}

func TestDuplicateRobotRejected(t *testing.T) {
	h := newHarness(t)
	h.connectRobot(t, "r1", "a", false)
	dup, err := h.client.RobotStream(as("r1"))
	mustNil(t, err)
	reg := &controlv1.RegisterRobotRequest{RobotId: "r1", InstanceId: "b"}
	mustNil(t, dup.Send(&controlv1.RobotEvent{Event: &controlv1.RobotEvent_Register{Register: reg}}))
	_, err = dup.Recv()
	wantCode(t, err, codes.AlreadyExists)
}

func TestSilentClientsAreDropped(t *testing.T) {
	h := newHarness(t)
	robot, err := h.client.RobotStream(as("r1"))
	mustNil(t, err)
	_, err = robot.Recv()
	wantCode(t, err, codes.DeadlineExceeded)

	player, err := h.client.PlayerStream(context.Background())
	mustNil(t, err)
	_, err = player.Recv()
	wantCode(t, err, codes.DeadlineExceeded)
}

func TestConnectAndDisconnect(t *testing.T) {
	h := newHarness(t)
	robot, _ := h.connectRobot(t, "r1", "a", true)

	resp, err := h.connect("r1")
	mustNil(t, err)
	start := robot.next(t).GetStartMesh()
	if start.SessionToken != resp.SessionToken || resp.PlayerEndpoint != fakePlayerEP || resp.RobotEndpoint != fakeRobotEP {
		t.Fatalf("start %+v resp %+v", start, resp)
	}
	if got := h.status(t, "r1"); got != controlv1.RobotStatus_ROBOT_STATUS_IN_SESSION {
		t.Fatalf("status %v", got)
	}

	bad := &controlv1.DisconnectRequest{RobotId: "r1", SessionId: resp.SessionId, SessionToken: "wrong"}
	_, err = h.client.DisconnectFromRobot(as(testUser), bad)
	wantCode(t, err, codes.PermissionDenied)

	good := &controlv1.DisconnectRequest{RobotId: "r1", SessionId: resp.SessionId, SessionToken: resp.SessionToken}
	_, err = h.client.DisconnectFromRobot(as(testUser), good)
	mustNil(t, err)
	if stop := robot.next(t).GetStopMesh(); stop.GetSessionId() != resp.SessionId {
		t.Fatalf("stop %+v", stop)
	}
	if !h.players.wasStopped(resp.SessionId) || h.status(t, "r1") != controlv1.RobotStatus_ROBOT_STATUS_ONLINE {
		t.Fatal("session not torn down")
	}
}

func TestConnectErrors(t *testing.T) {
	h := newHarness(t)
	_, err := h.connect("nope")
	wantCode(t, err, codes.NotFound)

	h.connectRobot(t, "r1", "a", true)
	_, err = h.connect("r1")
	mustNil(t, err)
	_, err = h.connect("r1")
	wantCode(t, err, codes.FailedPrecondition)
}

func TestPlayerStartFailureRollsBack(t *testing.T) {
	h := newHarness(t)
	h.players.startErr = errors.New("oom")
	h.connectRobot(t, "r1", "a", true)

	_, err := h.connect("r1")
	wantCode(t, err, codes.Internal)
	if got := h.status(t, "r1"); got != controlv1.RobotStatus_ROBOT_STATUS_ONLINE {
		t.Fatalf("status %v", got)
	}
}

func TestPlayerNeverRegistersRollsBack(t *testing.T) {
	h := newHarness(t)
	h.players.silent = true
	h.connectRobot(t, "r1", "a", true)

	_, err := h.connect("r1")
	wantCode(t, err, codes.DeadlineExceeded)
	if got := h.status(t, "r1"); got != controlv1.RobotStatus_ROBOT_STATUS_ONLINE {
		t.Fatalf("status %v", got)
	}
}

func TestPlayerStreamRejectsUnknownSession(t *testing.T) {
	h := newHarness(t)
	stream, err := h.client.PlayerStream(context.Background())
	mustNil(t, err)
	mustNil(t, stream.Send(&controlv1.RegisterPlayerRequest{SessionId: "s1", SpawnToken: "guess"}))
	_, err = stream.Recv()
	wantCode(t, err, codes.PermissionDenied)
}

func TestMeshReadyTimeoutRollsBack(t *testing.T) {
	h := newHarness(t)
	robot, _ := h.connectRobot(t, "r1", "a", false)

	_, err := h.connect("r1")
	wantCode(t, err, codes.DeadlineExceeded)
	sessionID := robot.next(t).GetStartMesh().SessionId
	if robot.next(t).GetStopMesh() == nil || !h.players.wasStopped(sessionID) {
		t.Fatal("not rolled back")
	}
	if got := h.status(t, "r1"); got != controlv1.RobotStatus_ROBOT_STATUS_ONLINE {
		t.Fatalf("status %v", got)
	}
}

func TestPlayerExitEndsSession(t *testing.T) {
	h := newHarness(t)
	robot, _ := h.connectRobot(t, "r1", "a", true)
	resp, err := h.connect("r1")
	mustNil(t, err)
	robot.next(t) // StartMesh

	h.players.Stop(resp.SessionId)
	if robot.next(t).GetStopMesh() == nil {
		t.Fatal("robot not told to stop mesh")
	}
	if got := h.status(t, "r1"); got != controlv1.RobotStatus_ROBOT_STATUS_ONLINE {
		t.Fatalf("status %v", got)
	}
}

func TestRobotCleanCloseStopsPlayer(t *testing.T) {
	h := newHarness(t)
	robot, _ := h.connectRobot(t, "r1", "a", true)
	resp, err := h.connect("r1")
	mustNil(t, err)

	mustNil(t, robot.stream.CloseSend())
	waitFor(t, func() bool {
		return h.players.wasStopped(resp.SessionId) && h.status(t, "r1") == controlv1.RobotStatus_ROBOT_STATUS_OFFLINE
	})
}

func TestRobotBlipKeepsSession(t *testing.T) {
	h := newHarness(t)
	robot, _ := h.connectRobot(t, "r1", "a", true)
	resp, err := h.connect("r1")
	mustNil(t, err)

	robot.cancel()
	<-robot.done
	_, err = h.connect("r1")
	wantCode(t, err, codes.FailedPrecondition)

	_, ack := h.connectRobot(t, "r1", "a", true)
	if ack.SessionId != resp.SessionId || h.players.wasStopped(resp.SessionId) || h.status(t, "r1") != controlv1.RobotStatus_ROBOT_STATUS_IN_SESSION {
		t.Fatal("blip within the lease ended the session")
	}
}

func TestAuth(t *testing.T) {
	h := newHarness(t)
	_, err := h.client.ListRobots(context.Background(), &controlv1.ListRobotsRequest{})
	wantCode(t, err, codes.Unauthenticated)

	stream, err := h.client.RobotStream(as("r2"))
	mustNil(t, err)
	reg := &controlv1.RegisterRobotRequest{RobotId: "r1", InstanceId: "a"}
	mustNil(t, stream.Send(&controlv1.RobotEvent{Event: &controlv1.RobotEvent_Register{Register: reg}}))
	_, err = stream.Recv()
	wantCode(t, err, codes.PermissionDenied)
}
