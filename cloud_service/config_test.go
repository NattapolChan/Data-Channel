package cloudservice

import (
	"os"
	"regexp"
	"strconv"
	"testing"
	"time"
)

func TestTimingAgreesWithPython(t *testing.T) {
	src, err := os.ReadFile("../pkg/config.py")
	mustNil(t, err)
	py := func(name string, unit time.Duration) time.Duration {
		m := regexp.MustCompile(`(?m)^` + name + ` = ([\d.]+)`).FindSubmatch(src)
		if m == nil {
			t.Fatalf("%s is not in pkg/config.py", name)
		}
		v, err := strconv.ParseFloat(string(m[1]), 64)
		mustNil(t, err)
		return time.Duration(v * float64(unit))
	}
	ping := py("GRPC_KEEPALIVE_TIME_MS", time.Millisecond)
	noticeLoss := ping + py("GRPC_KEEPALIVE_TIMEOUT_MS", time.Millisecond) + py("RECONNECT_BACKOFF_S", time.Second)

	for _, rule := range []struct {
		name string
		ok   bool
	}{
		{"gRPC accepts the robot's pings", ping >= KeepaliveMinTime},
		{"robot can notice a dead connection and retry within its lease", noticeLoss < HeartbeatTTL},
		{"robot reports a failed join before the Cloud gives up", py("MESH_CONNECT_TIMEOUT_S", time.Second) < StepTimeout},
		{"User outwaits Player start plus robot join", py("CONNECT_TIMEOUT_S", time.Second) > 2*StepTimeout},
	} {
		if !rule.ok {
			t.Errorf("timing rule broken: %s", rule.name)
		}
	}
}
