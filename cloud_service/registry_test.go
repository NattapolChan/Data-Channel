package cloudservice

import (
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const (
	ttl       = 3 * time.Second
	retention = time.Minute
)

type fakeClock struct {
	mu sync.Mutex
	t  time.Time
}

func (c *fakeClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.t
}

func (c *fakeClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.t = c.t.Add(d)
}

func newTestRegistry() (*Registry, *fakeClock) {
	clock := &fakeClock{t: time.Unix(0, 0)}
	return NewRegistry(ttl, retention, clock.Now), clock
}

func mustNil(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func robotStatus(t *testing.T, r *Registry, id string) Status {
	t.Helper()
	for _, info := range r.List() {
		if info.ID == id {
			return info.Status
		}
	}
	t.Fatalf("robot %q not listed", id)
	return StatusOffline
}

func TestDuplicateRegistration(t *testing.T) {
	r, clock := newTestRegistry()
	_, err := r.Register("r1", "a")
	mustNil(t, err)

	if _, err := r.Register("r1", "b"); !errors.Is(err, ErrDuplicateRobot) {
		t.Fatalf("live duplicate: got %v", err)
	}

	clock.Advance(ttl + time.Second)
	_, err = r.Register("r1", "b")
	mustNil(t, err)
}

func TestTakeoverAfterStreamCloseDropsSession(t *testing.T) {
	r, _ := newTestRegistry()
	_, _ = r.Register("r1", "a")
	s, err := r.BeginConnect("r1")
	mustNil(t, err)
	mustNil(t, r.CompleteConnect("r1", s.ID))

	if dropped := r.MarkOffline("r1", "a"); dropped != s.ID {
		t.Fatalf("dropped %q, want %q", dropped, s.ID)
	}
	_, err = r.Register("r1", "b")
	mustNil(t, err)
	if got := robotStatus(t, r, "r1"); got != StatusOnline {
		t.Fatalf("status %v", got)
	}
}

func TestReconnectWithinLeaseKeepsSession(t *testing.T) {
	r, _ := newTestRegistry()
	_, _ = r.Register("r1", "a")
	s, _ := r.BeginConnect("r1")
	mustNil(t, r.CompleteConnect("r1", s.ID))

	dropped, err := r.Register("r1", "a")
	mustNil(t, err)
	if dropped != "" || robotStatus(t, r, "r1") != StatusInSession {
		t.Fatalf("dropped %q, status %v", dropped, robotStatus(t, r, "r1"))
	}
}

func TestOldInstanceCannotAffectSuccessor(t *testing.T) {
	r, clock := newTestRegistry()
	_, _ = r.Register("r1", "a")
	clock.Advance(ttl + time.Second)
	_, _ = r.Register("r1", "b")

	if err := r.Heartbeat("r1", "a"); !errors.Is(err, ErrRobotNotFound) {
		t.Fatalf("stale heartbeat: got %v", err)
	}
	r.MarkOffline("r1", "a")
	if got := robotStatus(t, r, "r1"); got != StatusOnline {
		t.Fatalf("stale MarkOffline changed successor to %v", got)
	}
}

func TestBeginConnectErrors(t *testing.T) {
	r, _ := newTestRegistry()
	if _, err := r.BeginConnect("nope"); !errors.Is(err, ErrRobotNotFound) {
		t.Fatalf("unknown: got %v", err)
	}
	_, _ = r.Register("r1", "a")
	r.MarkOffline("r1", "a")
	if _, err := r.BeginConnect("r1"); !errors.Is(err, ErrRobotNotFound) {
		t.Fatalf("offline: got %v", err)
	}
	_, _ = r.Register("r1", "b")
	_, err := r.BeginConnect("r1")
	mustNil(t, err)
	if _, err := r.BeginConnect("r1"); !errors.Is(err, ErrRobotBusy) {
		t.Fatalf("busy: got %v", err)
	}
}

func TestConcurrentConnectExactlyOneWins(t *testing.T) {
	r, _ := newTestRegistry()
	_, _ = r.Register("r1", "a")

	var wins atomic.Int32
	var wg sync.WaitGroup
	for range 64 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if _, err := r.BeginConnect("r1"); err == nil {
				wins.Add(1)
			}
		}()
	}
	wg.Wait()
	if wins.Load() != 1 {
		t.Fatalf("%d winners", wins.Load())
	}
}

func TestSessionLifecycle(t *testing.T) {
	r, _ := newTestRegistry()
	_, _ = r.Register("r1", "a")
	s, _ := r.BeginConnect("r1")
	if s.ID == "" || s.Token == "" || s.ID == s.Token {
		t.Fatalf("bad session %+v", s)
	}

	if err := r.CompleteConnect("r1", "other"); !errors.Is(err, ErrSessionMismatch) {
		t.Fatalf("wrong session: got %v", err)
	}
	mustNil(t, r.CompleteConnect("r1", s.ID))
	if got := robotStatus(t, r, "r1"); got != StatusInSession {
		t.Fatalf("status %v", got)
	}

	mustNil(t, r.EndSession("r1", s.ID))
	if got := robotStatus(t, r, "r1"); got != StatusOnline {
		t.Fatalf("status %v", got)
	}
	if err := r.EndSession("r1", s.ID); !errors.Is(err, ErrSessionMismatch) {
		t.Fatalf("ending twice: got %v", err)
	}
}

func TestSweepExpiresStaleRobots(t *testing.T) {
	r, clock := newTestRegistry()
	_, _ = r.Register("r1", "a")
	_, _ = r.Register("r2", "a")
	s, _ := r.BeginConnect("r1")

	clock.Advance(ttl - time.Second)
	mustNil(t, r.Heartbeat("r2", "a"))
	clock.Advance(2 * time.Second)

	expired := r.Sweep()
	if len(expired) != 1 || expired[0] != (Expired{RobotID: "r1", SessionID: s.ID}) {
		t.Fatalf("expired %+v", expired)
	}
	if robotStatus(t, r, "r1") != StatusOffline || robotStatus(t, r, "r2") != StatusOnline {
		t.Fatalf("statuses %v %v", robotStatus(t, r, "r1"), robotStatus(t, r, "r2"))
	}
	if len(r.Sweep()) != 0 {
		t.Fatal("offline robot expired twice")
	}

	clock.Advance(retention)
	r.Sweep()
	if names := r.List(); len(names) != 1 || names[0].ID != "r2" {
		t.Fatalf("long-offline robot still listed: %+v", names)
	}
}
