package cpu

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	otsim "github.com/patsec/ot-sim"
	"github.com/patsec/ot-sim/util"
)

const (
	EXEC_DEFAULT_VENV = "/opt/venv"

	// A module that exits sooner than RESTART_DELAY_MAX after it started is
	// restarted after a delay that starts at RESTART_DELAY_MIN and doubles each
	// time, up to RESTART_DELAY_MAX. One that ran longer restarts at once.
	RESTART_DELAY_MIN = 1 * time.Second
	RESTART_DELAY_MAX = 60 * time.Second
)

var errModuleEnabled = errors.New("module already enabled")

type module struct {
	sync.Mutex

	ctx      context.Context
	name     string
	path     string
	args     []string
	workDir  string
	env      []string
	canceler chan struct{}

	initialized bool
}

func (this *module) init(ctx context.Context) {
	if this.initialized {
		return
	}

	var (
		config = util.MustConfigFile(ctx)
		path   = strings.ReplaceAll(this.path, "{{config_file}}", config)
		parts  = strings.Split(path, " ")
	)

	this.ctx = ctx

	this.path = parts[0]
	this.args = parts[1:]

	this.initialized = true
}

func (this *module) enabled() bool {
	this.Lock()
	defer this.Unlock()

	return this.canceler != nil
}

// disable stops the module's process and returns false if the module is
// already disabled.
func (this *module) disable() bool {
	this.Lock()
	defer this.Unlock()

	if this.canceler == nil {
		return false
	}

	close(this.canceler)
	this.canceler = nil

	return true
}

var (
	hostname string
	modules  = make(map[string]*module)
)

func init() {
	var err error

	if hostname, err = os.Hostname(); err != nil {
		panic(err)
	}
}

// StartModule starts the process for another module and monitors it to make
// sure it doesn't die, restarting it if it does.
func StartModule(ctx context.Context, mod *module) error {
	mod.Lock()
	defer mod.Unlock()

	if mod.canceler != nil {
		return errModuleEnabled
	}

	// Reset PATH env variable just in case it's modified with a working
	// directory below. This way, the PATH doesn't grow unnecessarily with
	// possible duplicates.
	defer os.Setenv("PATH", os.Getenv("PATH"))

	mod.init(ctx)

	// Update the PATH to include a default Python virtual environment at
	// `/opt/venv` that users can install Python executables to if they don't
	// want to chance breaking system packages.
	os.Setenv("PATH", fmt.Sprintf("%s%c%s", filepath.Join(EXEC_DEFAULT_VENV, "bin"), filepath.ListSeparator, os.Getenv("PATH")))

	if mod.workDir != "" {
		dir := filepath.Clean(mod.workDir)
		venv := filepath.Join(dir, ".venv")

		stat, err := os.Stat(venv)
		if err == nil && stat.IsDir() {
			log.Printf("[CPU] activating Python Virtual Environment for module %s\n", mod.name)
			// Update the PATH to include the virtual environment's bin
			// directory so exec.LookPath finds executables here too.
			os.Setenv("PATH", fmt.Sprintf("%s%c%s", filepath.Join(venv, "bin"), filepath.ListSeparator, os.Getenv("PATH")))
		}
	}

	// The call to exec.Command made below also makes a call to exec.LookPath,
	// but we do it explicitly here so we can error out early and with a useful
	// error message.
	exePath, err := exec.LookPath(mod.path)
	if err != nil {
		return fmt.Errorf("module executable does not exist at %s", mod.path)
	}

	cancel := make(chan struct{})
	mod.canceler = cancel

	otsim.Waiter.Add(1)

	go func() {
		defer otsim.Waiter.Done()

		// However the supervisor ends, the module is no longer enabled, unless
		// a newer start already replaced this one.
		defer func() {
			mod.Lock()
			defer mod.Unlock()

			if mod.canceler == cancel {
				mod.canceler = nil
			}
		}()

		var (
			elasticClient *http.Client
			elasticURL    string
			lokiClient    *http.Client
			lokiURL       string
		)

		if e := ctxGetElasticEndpoint(ctx); e != "" {
			index := ctxGetElasticIndex(ctx)

			elasticClient = new(http.Client)
			elasticURL = fmt.Sprintf("%s/%s/_bulk", e, index)
		}

		if e := ctxGetLokiEndpoint(ctx); e != "" {
			lokiClient = new(http.Client)
			lokiURL = fmt.Sprintf("%s/loki/api/v1/push", e)
		}

		var delay time.Duration

		for {
			// Holding the lock from the check through cmd.Start means a disable
			// either lands first, and the module isn't launched, or after, and the
			// select below stops the process it started.
			mod.Lock()

			select {
			case <-cancel:
				mod.Unlock()
				log.Printf("[CPU] %s module has been disabled\n", mod.name)
				return
			default:
			}

			// Not using `exec.CommandContext` here since we're catching the context
			// being canceled below in order to gracefully terminate the child
			// process. Using `exec.CommandContext` forcefully kills the child process
			// when the context is canceled.
			cmd := exec.Command(exePath, mod.args...)
			cmd.Env = append(os.Environ(), mod.env...)

			if mod.workDir != "" {
				cmd.Dir = mod.workDir
				log.Printf("[CPU] working directory for module %s set to %s\n", mod.name, cmd.Dir)
			}

			stdout, _ := cmd.StdoutPipe()
			stderr, _ := cmd.StderrPipe()

			log.Printf("[CPU] starting %s module\n", mod.name)

			err := cmd.Start()
			mod.Unlock()

			if err != nil {
				log.Printf("[CPU] [ERROR] starting %s module: %v\n", mod.name, err)
				return
			}

			started := time.Now()

			go func() {
				scanner := bufio.NewScanner(stdout)
				scanner.Split(bufio.ScanLines)

				var values [][]string

				for scanner.Scan() {
					text := scanner.Text()

					if elasticClient != nil || lokiClient != nil {
						values = append(values, []string{fmt.Sprintf("%d", time.Now().UnixNano()), text})

						if len(values) >= 10 {
							if elasticClient != nil {
								bulk := buildElasticBulk(mod.name, "log", values)

								resp, err := elasticClient.Post(elasticURL, "application/x-ndjson", bytes.NewBuffer(bulk))
								if err == nil {
									resp.Body.Close()
								}
							}

							if lokiClient != nil {
								stream := buildLokiStream(mod.name, "log", values)

								resp, err := lokiClient.Post(lokiURL, "application/json", bytes.NewBuffer(stream))
								if err == nil {
									resp.Body.Close()
								}
							}

							values = nil
						}
					}

					log.Printf("[LOG] %s\n", text)
				}
			}()

			go func() {
				scanner := bufio.NewScanner(stderr)
				scanner.Split(bufio.ScanLines)

				var values [][]string

				for scanner.Scan() {
					text := scanner.Text()

					if elasticClient != nil || lokiClient != nil {
						values = append(values, []string{fmt.Sprintf("%d", time.Now().UnixNano()), text})

						if len(values) >= 10 {
							if elasticClient != nil {
								bulk := buildElasticBulk(mod.name, "error", values)

								resp, err := elasticClient.Post(elasticURL, "application/x-ndjson", bytes.NewBuffer(bulk))
								if err == nil {
									resp.Body.Close()
								}
							}

							if lokiClient != nil {
								stream := buildLokiStream(mod.name, "error", values)

								resp, err := lokiClient.Post(lokiURL, "application/json", bytes.NewBuffer(stream))
								if err == nil {
									resp.Body.Close()
								}
							}

							values = nil
						}
					}

					log.Printf("[LOG] [ERROR] %s\n", text)
				}
			}()

			wait := make(chan error)

			go func() {
				err := cmd.Wait()
				wait <- err
			}()

			select {
			case err := <-wait:
				if err, ok := err.(*exec.ExitError); ok {
					if err.ExitCode() == util.ExitNoRestart {
						log.Printf("[CPU] [ERROR] %s module died and requested no restart\n", mod.name)
						return
					}
				}

				delay = restartDelay(delay, time.Since(started))

				log.Printf("[CPU] [ERROR] %s module died (%v)... restarting in %v\n", mod.name, err, delay)

				select {
				case <-time.After(delay):
					continue
				case <-cancel:
					log.Printf("[CPU] %s module has been disabled\n", mod.name)
					return
				case <-ctx.Done():
					log.Printf("[CPU] %s module has stopped\n", mod.name)
					return
				}
			case <-cancel:
				log.Printf("[CPU] disabling %s module\n", mod.name)
				cmd.Process.Signal(syscall.SIGTERM)

				select {
				case <-wait: // SIGTERM *should* cause cmd to exit
					log.Printf("[CPU] %s module has been disabled\n", mod.name)
					return
				case <-time.After(10 * time.Second):
					log.Printf("[CPU] forcefully disabling %s module\n", mod.name)
					cmd.Process.Kill()

					return
				}
			case <-ctx.Done():
				log.Printf("[CPU] stopping %s module\n", mod.name)
				cmd.Process.Signal(syscall.SIGTERM)

				select {
				case <-wait: // SIGTERM *should* cause cmd to exit
					log.Printf("[CPU] %s module has stopped\n", mod.name)
					return
				case <-time.After(10 * time.Second):
					log.Printf("[CPU] forcefully killing %s module\n", mod.name)
					cmd.Process.Kill()

					return
				}
			}
		}
	}()

	return nil
}

// restartDelay returns how long to wait before restarting a module that ran
// for uptime, given the delay used before its last restart.
func restartDelay(last, uptime time.Duration) time.Duration {
	if uptime >= RESTART_DELAY_MAX {
		return 0
	}

	if last == 0 {
		return RESTART_DELAY_MIN
	}

	return min(2*last, RESTART_DELAY_MAX)
}

func buildElasticBulk(name, typ string, values [][]string) []byte {
	var docs []string

	for _, val := range values {
		ts, _ := strconv.ParseInt(val[0], 10, 64)
		ts = ts / 1000000 // milliseconds since epoch

		docs = append(docs, `{"index":{}}`)

		doc := fmt.Sprintf(
			`{"@timestamp": %d, "host": %s, "module": %s, "type": %s, "log": %s}`,
			ts, hostname, name, typ, val[1],
		)

		docs = append(docs, doc)
	}

	body := strings.Join(docs, "\n")
	return []byte(body)
}

func buildLokiStream(name, typ string, values [][]string) []byte {
	stream := map[string]any{
		"stream": map[string]any{
			"host":   hostname,
			"module": name,
			"type":   typ,
		},
		"values": values,
	}

	streams := map[string]any{
		"streams": []any{stream},
	}

	body, _ := json.Marshal(streams)
	return body
}
