package main

import (
	"context"
	"database/sql"
	"fmt"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestBatchContract(t *testing.T) {
	for _, s := range []string{`{"id":"bad id","quantity":1}`, `{"id":"A","quantity":301}`, `{"id":"A","quantity":0}`, `{"id":"A","quantity":1}{}`, `{"id":"A","quantity":1,"x":0}`, `{}`} {
		if _, err := decode(strings.NewReader(s)); err == nil {
			t.Error(s)
		}
	}
	if b, err := decode(strings.NewReader(`{"id":"ABC-123","quantity":300}`)); err != nil || b.Quantity != 300 {
		t.Fatal(b, err)
	}
}
func TestTour(t *testing.T) {
	v := tour()
	if v <= 0 || v != tour() || distance(2, 13) != distance(13, 2) {
		t.Fatal(v)
	}
	t.Log("route distance", v)
}
func TestWeb(t *testing.T) {
	backend := httptest.NewServer(api(nil))
	defer backend.Close()
	f := frontend(backend.URL)
	for _, tc := range []struct {
		method, path string
		status       int
		contains     string
	}{
		{"GET", "/", 200, "Dispatch board"}, {"GET", "/api/tour", 200, fmt.Sprint(tour())}, {"GET", "/api/batches", 405, ""}, {"POST", "/api/batches", 400, ""}, {"GET", "/not-found", 404, ""}} {
		r := httptest.NewRequest(tc.method, tc.path, nil)
		w := httptest.NewRecorder()
		f.ServeHTTP(w, r)
		if w.Code != tc.status || !strings.Contains(w.Body.String(), tc.contains) {
			t.Errorf("%s: %d", tc.path, w.Code)
		}
	}
}

// Run only against an empty, disposable database initialized with init.sql.
func TestQueueIntegration(t *testing.T) {
	if os.Getenv("PARCEL_TEST_DB") == "" {
		t.Skip("requires disposable PostgreSQL")
	}
	connect := func(role string) *sql.DB {
		db, err := sql.Open("postgres", os.Getenv("PARCEL_TEST_DB")+" user=parcel_"+role)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { db.Close() })
		return db
	}
	a, w, r := connect("api"), connect("worker"), connect("scaler")
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	b := batch{fmt.Sprintf("test-%d", time.Now().UnixNano()), 30}
	var group sync.WaitGroup
	results := make(chan bool, 8)
	for i := 0; i < 8; i++ {
		group.Add(1)
		go func() {
			defer group.Done()
			ok, err := enqueue(ctx, a, b)
			if err != nil {
				t.Error(err)
			}
			results <- ok
		}()
	}
	group.Wait()
	close(results)
	created := 0
	for v := range results {
		if v {
			created++
		}
	}
	if created != 1 {
		t.Fatal("accepted", created)
	}
	if _, err := enqueue(ctx, a, batch{b.ID, 31}); err != conflict {
		t.Fatal(err)
	}
	if _, err := r.Exec("SELECT * FROM jobs"); err == nil {
		t.Fatal("scaler read jobs")
	}
	var depth int
	if err := r.QueryRow("SELECT depth FROM pending_count").Scan(&depth); err != nil || depth != 30 {
		t.Fatal(err, depth)
	}
	if _, err := consume(ctx, w, "first", time.Millisecond); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 3; i++ {
		group.Add(1)
		go func() {
			defer group.Done()
			for {
				ok, err := consume(ctx, w, fmt.Sprintf("worker-%d", i), time.Millisecond)
				if err != nil {
					t.Error(err)
				}
				if !ok {
					return
				}
			}
		}()
	}
	group.Wait()
	s, err := summary(ctx, a, b.ID)
	if err != nil || s.Pending != 0 || s.Total != 30 || s.Done != 30 || s.Workers < 2 {
		t.Fatal(err, s)
	}
	t.Logf("single accepted batch, %+v", s)
}
