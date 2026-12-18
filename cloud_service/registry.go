package cloudservice

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"errors"
	"sort"
	"sync"
	"time"
)

type Status int

const (
	StatusOffline Status = iota
	StatusOnline
	StatusConnecting
	StatusInSession
)

func (s Status) String() string {
	return [...]string{"OFFLINE", "ONLINE", "CONNECTING", "IN_SESSION"}[s]
}

var (
	ErrDuplicateRobot  = errors.New("robot already registered by a live instance")
	ErrRobotNotFound   = errors.New("robot not found or offline")
	ErrRobotBusy       = errors.New("robot is busy with another session")
	ErrSessionMismatch = errors.New("no such session for this robot")
	ErrInvalidToken    = errors.New("invalid session token")
)

type Session struct {
	ID    string
	Token string
}

type RobotInfo struct {
	ID            string
	Status        Status
	LastHeartbeat time.Time
}

// Expired is a robot the sweeper marked OFFLINE;
type Expired struct {
	RobotID   string
	SessionID string
}

type robot struct {
	instanceID    string
	status        Status
	lastHeartbeat time.Time
	session       Session
}

// Registry is the SSOT for robot state. Every state transition needs mutex.
type Registry struct {
	mu        sync.Mutex
	robots    map[string]*robot
	ttl       time.Duration
	retention time.Duration // OFFLINE robots are forgotten this long after their last heartbeat
	now       func() time.Time
}

func NewRegistry(ttl, retention time.Duration, now func() time.Time) *Registry {
	return &Registry{robots: map[string]*robot{}, ttl: ttl, retention: retention, now: now}
}

// Register adds a robot, resumes the same instance within its lease, or hands a dead/stale robot to a new instance.
func (r *Registry) Register(robotID, instanceID string) (dropped string, err error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if old, ok := r.robots[robotID]; ok {
		if r.alive(old) {
			if old.instanceID != instanceID {
				return "", ErrDuplicateRobot
			}
			old.lastHeartbeat = r.now() // reconnect after a blip keeps the session
			return "", nil
		}
		dropped = old.session.ID
	}
	r.robots[robotID] = &robot{instanceID: instanceID, status: StatusOnline, lastHeartbeat: r.now()}
	return dropped, nil
}

func (r *Registry) Heartbeat(robotID, instanceID string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	rb, err := r.instance(robotID, instanceID)
	if err != nil {
		return err
	}
	rb.lastHeartbeat = r.now()
	return nil
}

func (r *Registry) MarkOffline(robotID, instanceID string) (dropped string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	rb, err := r.instance(robotID, instanceID)
	if err != nil {
		return ""
	}
	return r.setOffline(rb)
}

// ONLINE -> CONNECTING
func (r *Registry) BeginConnect(robotID string) (Session, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	rb, ok := r.robots[robotID]
	switch {
	case !ok || rb.status == StatusOffline:
		return Session{}, ErrRobotNotFound
	case rb.status != StatusOnline:
		return Session{}, ErrRobotBusy
	}
	rb.status = StatusConnecting
	rb.session = Session{ID: randomHex(), Token: randomHex()}
	return rb.session, nil
}

// CONNECTING -> IN_SESSION
func (r *Registry) CompleteConnect(robotID, sessionID string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	rb, err := r.session(robotID, sessionID)
	if err != nil {
		return err
	}
	if rb.status != StatusConnecting {
		return ErrSessionMismatch
	}
	rb.status = StatusInSession
	return nil
}

// EndSession moves CONNECTING & IN_SESSION -> ONLINE when failing to connect, disconnect, player exit.
func (r *Registry) EndSession(robotID, sessionID string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	rb, err := r.session(robotID, sessionID)
	if err != nil {
		return err
	}
	rb.status = StatusOnline
	rb.session = Session{}
	return nil
}

// SessionID is the robot's CONNECTING or IN_SESSION session, or "" if it has none.
func (r *Registry) SessionID(robotID string) string {
	r.mu.Lock()
	defer r.mu.Unlock()
	if rb, ok := r.robots[robotID]; ok {
		return rb.session.ID
	}
	return ""
}

func (r *Registry) CheckToken(robotID, sessionID, token string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	rb, err := r.session(robotID, sessionID)
	if err != nil {
		return err
	}
	if subtle.ConstantTimeCompare([]byte(rb.session.Token), []byte(token)) != 1 {
		return ErrInvalidToken
	}
	return nil
}

func (r *Registry) List() []RobotInfo {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]RobotInfo, 0, len(r.robots))
	for id, rb := range r.robots {
		out = append(out, RobotInfo{ID: id, Status: rb.status, LastHeartbeat: rb.lastHeartbeat})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	return out
}

// Sweep marks robots with stale heartbeats OFFLINE, and forgets long-OFFLINE ones
func (r *Registry) Sweep() []Expired {
	r.mu.Lock()
	defer r.mu.Unlock()
	var expired []Expired
	for id, rb := range r.robots {
		switch {
		case rb.status == StatusOffline && r.now().Sub(rb.lastHeartbeat) > r.retention:
			delete(r.robots, id)
		case rb.status != StatusOffline && !r.alive(rb):
			expired = append(expired, Expired{RobotID: id, SessionID: r.setOffline(rb)})
		}
	}
	return expired
}

func (r *Registry) RunSweeper(ctx context.Context, interval time.Duration, onExpired func(Expired)) {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			for _, e := range r.Sweep() {
				onExpired(e)
			}
		}
	}
}

func (r *Registry) alive(rb *robot) bool {
	return rb.status != StatusOffline && r.now().Sub(rb.lastHeartbeat) <= r.ttl
}

func (r *Registry) setOffline(rb *robot) (dropped string) {
	dropped = rb.session.ID
	rb.status = StatusOffline
	rb.session = Session{}
	return dropped
}

func (r *Registry) instance(robotID, instanceID string) (*robot, error) {
	rb, ok := r.robots[robotID]
	if !ok || rb.instanceID != instanceID || rb.status == StatusOffline {
		return nil, ErrRobotNotFound
	}
	return rb, nil
}

func (r *Registry) session(robotID, sessionID string) (*robot, error) {
	rb, ok := r.robots[robotID]
	if !ok || sessionID == "" || rb.session.ID != sessionID {
		return nil, ErrSessionMismatch
	}
	return rb, nil
}

func randomHex() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}
