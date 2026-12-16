package cloudservice

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"
)

type ExitFunc func(robotID, sessionID string, err error)

type PlayerManagerConfig struct {
	Command       []string
	Dir           string
	AdvertiseHost string
	ReadyTimeout  time.Duration
	StopTimeout   time.Duration
	OnExit        ExitFunc
}

type PlayerManager struct {
	cfg     PlayerManagerConfig
	mu      sync.Mutex
	players map[string]*player
}

type player struct {
	robotID string
	cmd     *exec.Cmd
	done    chan struct{}
}

func NewPlayerManager(cfg PlayerManagerConfig) *PlayerManager {
	return &PlayerManager{cfg: cfg, players: map[string]*player{}}
}

func (m *PlayerManager) Spawn(ctx context.Context, robotID, sessionID string) (string, error) {
	args := append(slices.Clone(m.cfg.Command), "--robot-id", robotID, "--advertise-host", m.cfg.AdvertiseHost)
	cmd := exec.Command(args[0], args[1:]...)
	cmd.Dir = m.cfg.Dir
	cmd.Stderr = os.Stderr
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return "", err
	}
	if err := cmd.Start(); err != nil {
		return "", fmt.Errorf("start player: %w", err)
	}

	p := &player{robotID: robotID, cmd: cmd, done: make(chan struct{})}
	m.mu.Lock()
	m.players[sessionID] = p
	m.mu.Unlock()

	ready := make(chan string, 1)
	go m.supervise(sessionID, p, stdout, ready)

	timer := time.NewTimer(m.cfg.ReadyTimeout)
	defer timer.Stop()
	select {
		case endpoint, ok := <-ready:
			if ok {
				return endpoint, nil
			}
			err = errors.New("player exited before READY")
		case <-timer.C:
			err = errors.New("player not ready in time")
		case <-ctx.Done():
			err = ctx.Err()
	}
	signalGroup(p, syscall.SIGKILL)
	<-p.done
	return "", err
}

func (m *PlayerManager) Stop(sessionID string) {
	m.mu.Lock()
	p, ok := m.players[sessionID]
	m.mu.Unlock()
	if ok {
		m.terminate(p)
	}
}

func (m *PlayerManager) StopAll() {
	m.mu.Lock()
	players := make([]*player, 0, len(m.players))
	for _, p := range m.players {
		players = append(players, p)
	}
	m.mu.Unlock()

	var wg sync.WaitGroup
	for _, p := range players {
		wg.Go(func() { m.terminate(p) })
	}
	wg.Wait()
}

func (m *PlayerManager) terminate(p *player) {
	signalGroup(p, syscall.SIGTERM)
	select {
	case <-p.done:
	case <-time.After(m.cfg.StopTimeout):
		signalGroup(p, syscall.SIGKILL)
		<-p.done
	}
}

func (m *PlayerManager) supervise(sessionID string, p *player, stdout io.Reader, ready chan<- string) {
	scanner := bufio.NewScanner(stdout)
	if scanner.Scan() {
		if endpoint, ok := strings.CutPrefix(scanner.Text(), "READY "); ok {
			ready <- endpoint
		}
	}
	close(ready)
	_, _ = io.Copy(io.Discard, stdout)
	err := p.cmd.Wait()

	m.mu.Lock()
	delete(m.players, sessionID)
	m.mu.Unlock()
	close(p.done)
	if m.cfg.OnExit != nil {
		m.cfg.OnExit(p.robotID, sessionID, err)
	}
}

func signalGroup(p *player, sig syscall.Signal) {
	_ = syscall.Kill(-p.cmd.Process.Pid, sig) // ESRCH if already gone
}
