package main

import (
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestExactPaise(t *testing.T) {
	for _, c := range []struct {
		amounts []float64
		valid   bool
	}{
		{[]float64{-.30, .10, .20}, true},
		{[]float64{-1, .99}, false},
		{[]float64{-.01, .02}, false},
		{[]float64{-.005, .005}, false},
		{[]float64{math.NaN(), 1}, false},
		{[]float64{math.Inf(1), -1}, false},
	} {
		var lines []any
		for _, v := range c.amounts {
			lines = append(lines, map[string]any{"ledger": "Cash", "amount": v})
		}
		_, err := normaliseEntries(map[string]any{"entries": lines})
		if (err == nil) != c.valid {
			t.Errorf("%v: %v", c.amounts, err)
		}
	}
}

func TestClosedCompanyStopsBeforeImport(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		data, _ := io.ReadAll(r.Body)
		if !strings.Contains(string(data), "<ID>CompanyColl</ID>") {
			t.Error("Unexpected request to closed company")
		}
		io.WriteString(w, `<ENVELOPE><COMPANY NAME="Other"></COMPANY></ENVELOPE>`)
	}))
	defer srv.Close()
	a := Agent{TallyURL: srv.URL, Client: srv.Client()}
	for _, job := range []string{"tally.create_ledger", "tally.post_voucher", "tally.masters"} {
		_, err := a.execute(map[string]any{"job_type": job, "company_id": "Test", "payload": map[string]any{"name": "QA"}})
		if err == nil || err.Retryable {
			t.Errorf("%s: %v", job, err)
		}
	}
}
