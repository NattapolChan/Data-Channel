package cloudservice

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const (
	testStopTimeout = 500 * time.Millisecond
	exitWait        = 5 * time.Second
)

func python() string {
	if p := os.Getenv("PYTHON"); p != "" {
		return p
	}
	return "python3"
}

func newTestManager(t *testing.T, code string) *PlayerManager {
	t.Helper()
	m := NewPlayerManager(PlayerManagerConfig{
		Command:       []string{python(), "-c", code},
		Dir:           t.TempDir(),
		CloudAddr:     "127.0.0.1:1",
		AdvertiseHost: "127.0.0.1",
		StopTimeout:   testStopTimeout,
	})
	t.Cleanup(m.StopAll)
	return m
}

func waitExited(t *testing.T, exited <-chan struct{}) {
	t.Helper()
	select {
	case <-exited:
	case <-time.After(exitWait):
		t.Fatal("player did not exit")
	}
}

func TestStartPassesTokenByEnvNotArgv(t *testing.T) {
	out := filepath.Join(t.TempDir(), "out")
	m := newTestManager(t, "import os, sys; open('"+out+"', 'w')"+
		".write(os.environ['"+SpawnTokenEnv+"'] + '|' + ' '.join(sys.argv))")
	exited, err := m.Start("r1", "s1", "tok-secret")
	mustNil(t, err)
	waitExited(t, exited)

	got, err := os.ReadFile(out)
	mustNil(t, err)
	token, argv, _ := strings.Cut(string(got), "|")
	if token != "tok-secret" || strings.Contains(argv, "tok-secret") || !strings.Contains(argv, "--session-id s1") {
		t.Fatalf("token %q argv %q", token, argv)
	}
}

func TestStopEscalatesToSigkill(t *testing.T) {
	m := newTestManager(t, "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)")
	exited, err := m.Start("r1", "s1", "tok")
	mustNil(t, err)
	time.Sleep(200 * time.Millisecond)

	start := time.Now()
	m.Stop("s1")
	waitExited(t, exited)
	if elapsed := time.Since(start); elapsed < testStopTimeout {
		t.Fatalf("stopped after %v, before the SIGKILL escalation", elapsed)
	}
}
