// Parcel runs a frontend, an order API or a queue consumer from one small image.
package main

import (
	"bytes"
	"context"
	"database/sql"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"syscall"
	"time"

	_ "github.com/lib/pq"
)

//go:embed index.html
var page []byte

var batchID = regexp.MustCompile("^[a-zA-Z0-9_-]{1,48}$")
var conflict = errors.New("quantity changed for existing batch")

type batch struct {
	ID       string `json:"id"`
	Quantity int    `json:"quantity"`
}
type stats struct {
	Total   int `json:"total"`
	Pending int `json:"pending"`
	Done    int `json:"done"`
	Workers int `json:"workers"`
}

func decode(r io.Reader) (batch, error) {
	var b batch
	d := json.NewDecoder(r)
	d.DisallowUnknownFields()
	if d.Decode(&b) != nil || d.Decode(new(any)) != io.EOF || !batchID.MatchString(b.ID) || b.Quantity < 1 || b.Quantity > 300 {
		return batch{}, errors.New("expected id and quantity from 1 to 300")
	}
	return b, nil
}

// The CTE inserts items only when the batch key is new. Concurrent retries
// observe the winner in a separate READ COMMITTED statement.
func enqueue(ctx context.Context, db *sql.DB, b batch) (bool, error) {
	res, err := db.ExecContext(ctx, `WITH added AS (
  INSERT INTO batches(id,quantity) VALUES ($1,$2)
  ON CONFLICT (id) DO NOTHING RETURNING id, quantity
 ) INSERT INTO jobs(batch,item) SELECT id, generate_series(1,quantity) FROM added`, b.ID, b.Quantity)
	if err != nil {
		return false, err
	}
	n, err := res.RowsAffected()
	if err != nil || n > 0 {
		return n > 0, err
	}
	var old int
	if err = db.QueryRowContext(ctx, "SELECT quantity FROM batches WHERE id=$1", b.ID).Scan(&old); err != nil {
		return false, err
	}
	if old != b.Quantity {
		return false, conflict
	}
	return false, nil
}
func summary(ctx context.Context, db *sql.DB, id string) (stats, error) {
	var s stats
	err := db.QueryRowContext(ctx, `SELECT count(*), count(*) FILTER (WHERE completed_at IS NULL),
 count(completed_at), count(DISTINCT processor) FROM jobs WHERE ($1='' OR batch=$1)`, id).Scan(&s.Total, &s.Pending, &s.Done, &s.Workers)
	return s, err
}

// One transaction owns a row for the bounded simulation. A lost connection
// before commit releases the lock and leaves that item eligible for retry.
func consume(ctx context.Context, db *sql.DB, host string, delay time.Duration) (bool, error) {
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return false, err
	}
	defer tx.Rollback()
	var id string
	var item int
	err = tx.QueryRowContext(ctx, `SELECT batch,item FROM jobs WHERE completed_at IS NULL
 ORDER BY batch,item LIMIT 1 FOR UPDATE SKIP LOCKED`).Scan(&id, &item)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	select {
	case <-ctx.Done():
		return false, ctx.Err()
	case <-time.After(delay):
	}
	_, err = tx.ExecContext(ctx, "UPDATE jobs SET completed_at=clock_timestamp(),processor=$1 WHERE batch=$2 AND item=$3", host, id, item)
	if err != nil {
		return false, err
	}
	return true, tx.Commit()
}
func worker(ctx context.Context, db *sql.DB) {
	host, err := os.Hostname()
	if err != nil {
		log.Fatal(err)
	}
	for ctx.Err() == nil {
		task, cancel := context.WithTimeout(ctx, 6*time.Second)
		ok, err := consume(task, db, host, 500*time.Millisecond)
		cancel()
		if err != nil && ctx.Err() == nil {
			log.Print("processing failed: ", err)
		}
		if !ok {
			select {
			case <-ctx.Done():
				return
			case <-time.After(400 * time.Millisecond):
			}
		}
	}
}

// Compute a deterministic delivery tour for a synthetic set of stops.
// Repeated nearest-neighbor trials from different depots provide CPU work.
func tour() int {
	const n = 180
	best := int(1e9)
	for start := 0; start < 24; start++ {
		seen := [n]bool{}
		cur, cost := start, 0
		for step := 1; step < n; step++ {
			seen[cur] = true
			next, shortest := 0, 100000
			for j := 0; j < n; j++ {
				if seen[j] {
					continue
				}
				d := distance(cur, j)
				if d < shortest {
					shortest = d
					next = j
				}
			}
			cost += shortest
			cur = next
		}
		cost += distance(cur, start)
		if cost < best {
			best = cost
		}
	}
	return best
}
func distance(a, b int) int {
	x := (a*79)%997 - (b*79)%997
	y := (a*a*13)%991 - (b*b*13)%991
	if x < 0 {
		x = -x
	}
	if y < 0 {
		y = -y
	}
	return x + y
}
func respond(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(value); err != nil {
		log.Print(err)
	}
}
func api(db *sql.DB) http.Handler {
	m := http.NewServeMux()
	m.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		defer cancel()
		if db.PingContext(ctx) != nil {
			http.Error(w, "database unavailable", 503)
			return
		}
		w.WriteHeader(200)
	})
	m.HandleFunc("GET /api/tour", func(w http.ResponseWriter, r *http.Request) { respond(w, 200, map[string]int{"distance": tour()}) })
	m.HandleFunc("GET /api/stats", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
		defer cancel()
		s, err := summary(ctx, db, r.URL.Query().Get("id"))
		if err != nil {
			http.Error(w, "query unavailable", 503)
			return
		}
		respond(w, 200, s)
	})
	m.HandleFunc("POST /api/batches", func(w http.ResponseWriter, r *http.Request) {
		b, err := decode(http.MaxBytesReader(w, r.Body, 1024))
		if err != nil {
			http.Error(w, err.Error(), 400)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 4*time.Second)
		defer cancel()
		added, err := enqueue(ctx, db, b)
		switch {
		case errors.Is(err, conflict):
			http.Error(w, err.Error(), 409)
		case err != nil:
			http.Error(w, "insert unavailable", 503)
		case added:
			respond(w, 201, b)
		default:
			respond(w, 200, b)
		}
	})
	return m
}
func frontend(target string) http.Handler {
	u, err := url.Parse(target)
	if err != nil || u.Host == "" || u.Scheme != "http" {
		log.Fatal("invalid upstream")
	}
	proxy := httputil.NewSingleHostReverseProxy(u)
	proxy.Transport = &http.Transport{DisableKeepAlives: true, ResponseHeaderTimeout: 10 * time.Second}
	m := http.NewServeMux()
	m.Handle("/api/", proxy)
	m.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(200) })
	m.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		http.ServeContent(w, r, "index.html", time.Time{}, bytes.NewReader(page))
	})
	return m
}
func main() {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	var handler http.Handler
	role := os.Getenv("ROLE")
	switch role {
	case "web":
		handler = frontend(os.Getenv("UPSTREAM"))
	case "api", "worker":
		uri := url.URL{Scheme: "postgres", Host: os.Getenv("DB_HOST"), Path: "/parcel", RawQuery: "sslmode=disable&connect_timeout=3", User: url.UserPassword("parcel_"+role, os.Getenv("DB_PASSWORD"))}
		db, err := sql.Open("postgres", uri.String())
		if err != nil {
			log.Fatal("cannot configure database")
		}
		defer db.Close()
		db.SetMaxOpenConns(6)
		db.SetMaxIdleConns(2)
		if role == "worker" {
			worker(ctx, db)
			return
		}
		handler = api(db)
	default:
		log.Fatal("ROLE must be web, api or worker")
	}
	addr := os.Getenv("LISTEN")
	if addr == "" {
		addr = ":8080"
	}
	srv := &http.Server{Addr: addr, Handler: handler, ReadHeaderTimeout: 4 * time.Second, ReadTimeout: 12 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 30 * time.Second}
	drained := make(chan struct{})
	go func() {
		defer close(drained)
		<-ctx.Done()
		drain, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		if err := srv.Shutdown(drain); err != nil {
			log.Print(err)
		}
	}()
	fmt.Println("starting", role, addr)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
	<-drained
}
