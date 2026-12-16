package cloudservice

import "testing"

func TestTimingRules(t *testing.T) {
	for _, rule := range []struct {
		name string
		ok   bool
	}{
		{"TTL tolerates at least 2 missed heartbeats", HeartbeatTTL >= 3*HeartbeatInterval},
		{"sweep runs more often than heartbeats", SweepInterval < HeartbeatInterval},
		{"Player stop finishes within shutdown", PlayerStopTimeout < ShutdownTimeout},
	} {
		if !rule.ok {
			t.Errorf("timing rule broken: %s", rule.name)
		}
	}
}
