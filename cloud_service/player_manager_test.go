package cloudservice

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const (
	testReadyTimeout = 5 * time.Second
	testStopTimeout  = 500 * time.Millisecond
	shortTimeout     = 300 * time.Millisecond
	exitWait         = 5 * time.Second
)

type exitEvent struct {
	robotID, sessionID string
	err                error
}

func python() string {
	if p := os.Getenv("PYTHON"); p != "" {
		return p
	}
	return "python3"
}

func newTestManager(t *testing.T, command []string, readyTimeout time.Duration) (*PlayerManager, chan exitEvent) {
	t.Helper()
	repoRoot, err := filepath.Abs("..")
	mustNil(t, err)
	exits := make(chan exitEvent, 4)
	m := NewPlayerManager(PlayerManagerConfig{
		Command:       command,
		Dir:           repoRoot,
		AdvertiseHost: "127.0.0.1",
		ReadyTimeout:  readyTimeout,
		StopTimeout:   testStopTimeout,
		OnExit:        func(r, s string, err error) { exits <- exitEvent{r, s, err} },
	})
	t.Cleanup(m.StopAll)
	return m, exits
}

func script(code string) []string {
	return []string{python(), "-c", code}
}

func waitExit(t *testing.T, exits chan exitEvent) exitEvent {
	t.Helper()
	select {
	case e := <-exits:
		return e
	case <-time.After(exitWait):
		t.Fatal("no exit reported")
		return exitEvent{}
	}
}

func TestSpawnRealPlayerAndStop(t *testing.T) {
	m, exits := newTestManager(t, []string{python(), "-m", "cloud_service.player"}, testReadyTimeout)
	endpoint, err := m.Spawn(context.Background(), "r1", "s1")
	mustNil(t, err)
	if !strings.HasPrefix(endpoint, "tcp/127.0.0.1:") {
		t.Fatalf("endpoint %q", endpoint)
	}

	m.Stop("s1")
	if e := waitExit(t, exits); e != (exitEvent{"r1", "s1", nil}) {
		t.Fatalf("exit %+v, want clean exit on SIGTERM", e)
	}
}

func TestSpawnFailsWhenPlayerExitsBeforeReady(t *testing.T) {
	m, exits := newTestManager(t, script("import sys; sys.exit(1)"), testReadyTimeout)
	if _, err := m.Spawn(context.Background(), "r1", "s1"); err == nil {
		t.Fatal("expected error")
	}
	waitExit(t, exits)
}

func TestSpawnTimesOutAndKillsPlayer(t *testing.T) {
	m, exits := newTestManager(t, script("import time; time.sleep(30)"), shortTimeout)
	start := time.Now()
	if _, err := m.Spawn(context.Background(), "r1", "s1"); err == nil {
		t.Fatal("expected timeout")
	}
	if elapsed := time.Since(start); elapsed > shortTimeout+exitWait/2 {
		t.Fatalf("spawn took %v", elapsed)
	}
	waitExit(t, exits)
}

func TestStopEscalatesToSigkill(t *testing.T) {
	code := "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); " +
		"print('READY tcp/x:1', flush=True); time.sleep(30)"
	m, exits := newTestManager(t, script(code), testReadyTimeout)
	_, err := m.Spawn(context.Background(), "r1", "s1")
	mustNil(t, err)

	m.Stop("s1")
	if e := waitExit(t, exits); e.err == nil {
		t.Fatal("expected the player to be killed")
	}
}

func TestSelfExitIsReported(t *testing.T) {
	m, exits := newTestManager(t, script("print('READY tcp/x:1', flush=True)"), testReadyTimeout)
	_, err := m.Spawn(context.Background(), "r1", "s1")
	mustNil(t, err)

	if e := waitExit(t, exits); e != (exitEvent{"r1", "s1", nil}) {
		t.Fatalf("exit %+v", e)
	}
	m.Stop("s1")
}
