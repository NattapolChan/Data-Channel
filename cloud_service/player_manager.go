package cloudservice

import (
	"fmt"
	"os"
	"os/exec"
	"slices"
	"sync"
	"syscall"
	"time"
)

// link to PLAYER_SPAWN_TOKEN=<random_token> in python player process
const SpawnTokenEnv = "PLAYER_SPAWN_TOKEN"

type PlayerManagerConfig struct {
	Command       []string
	Dir           string
	CloudAddr     string
	AdvertiseHost string
	StopTimeout   time.Duration
}

type PlayerManager struct {
	cfg     PlayerManagerConfig
	mu      sync.Mutex
	players map[string]*player
}

type player struct {
	cmd  *exec.Cmd
	done chan struct{}
}

func NewPlayerManager(cfg PlayerManagerConfig) *PlayerManager {
	return &PlayerManager{cfg: cfg, players: map[string]*player{}}
}

func (m *PlayerManager) Start(robotID, sessionID, spawnToken string) (<-chan struct{}, error) {
	args := append(slices.Clone(m.cfg.Command), "--robot-id", robotID, "--session-id", sessionID,
		"--cloud", m.cfg.CloudAddr, "--advertise-host", m.cfg.AdvertiseHost)
	cmd := exec.Command(args[0], args[1:]...)
	cmd.Dir = m.cfg.Dir
	cmd.Env = append(os.Environ(), SpawnTokenEnv+"="+spawnToken)
	cmd.Stdout, cmd.Stderr = os.Stderr, os.Stderr
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := cmd.Start(); err != nil {
		return nil, fmt.Errorf("start player: %w", err)
	}

	p := &player{cmd: cmd, done: make(chan struct{})}
	m.mu.Lock()
	m.players[sessionID] = p
	m.mu.Unlock()
	go func() {
		_ = cmd.Wait()
		m.mu.Lock()
		delete(m.players, sessionID)
		m.mu.Unlock()
		close(p.done)
	}()
	return p.done, nil
}

func (m *PlayerManager) Stop(sessionID string) {
	m.mu.Lock()
	p, ok := m.players[sessionID]
	m.mu.Unlock()
	if ok {
		go m.terminate(p)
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

func signalGroup(p *player, sig syscall.Signal) {
	_ = syscall.Kill(-p.cmd.Process.Pid, sig)
}
