package cpu

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gorilla/mux"

	otsim "github.com/patsec/ot-sim"
	"github.com/patsec/ot-sim/util"
)

func TestDisableEnableModule(t *testing.T) {
	ctx, cancel := context.WithCancel(util.SetConfigFile(context.Background(), "/dev/null"))

	defer otsim.Waiter.Wait()
	defer cancel()

	mod := &module{name: "sleep", path: "sleep 60"}
	modules[mod.name] = mod

	if err := StartModule(ctx, mod); err != nil {
		t.Fatal(err)
	}

	var api APIServer

	request := func(method string) int {
		r := httptest.NewRequest(method, "/api/v1/modules/sleep", nil)
		r = mux.SetURLVars(r, map[string]string{"name": "sleep"})
		w := httptest.NewRecorder()

		if method == http.MethodDelete {
			api.handleDisableModule(w, r)
		} else {
			api.handleEnableModule(w, r)
		}

		return w.Code
	}

	// Two quick disables: one disables the module, the other finds it
	// already disabled.
	codes := make(chan int)

	for range 2 {
		go func() { codes <- request(http.MethodDelete) }()
	}

	if a, b := <-codes, <-codes; min(a, b) != http.StatusNoContent || max(a, b) != http.StatusBadRequest {
		t.Fatalf("two disables: got %d and %d, want one %d and one %d", a, b, http.StatusNoContent, http.StatusBadRequest)
	}

	if code := request(http.MethodPost); code != http.StatusNoContent {
		t.Fatalf("enable after disable: got %d, want %d", code, http.StatusNoContent)
	}
}

func TestFailedStartIsNotEnabled(t *testing.T) {
	ctx, cancel := context.WithCancel(util.SetConfigFile(context.Background(), "/dev/null"))

	defer otsim.Waiter.Wait()
	defer cancel()

	// The executable exists but the working directory does not, so the
	// process never starts.
	mod := &module{name: "nodir", path: "true", workDir: "/nonexistent"}

	if err := StartModule(ctx, mod); err != nil {
		t.Fatal(err)
	}

	for deadline := time.Now().Add(5 * time.Second); mod.enabled(); time.Sleep(10 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("module still enabled after its process failed to start")
		}
	}
}
