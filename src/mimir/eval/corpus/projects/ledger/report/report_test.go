package report

import (
	"reflect"
	"testing"

	"example.com/ledger/store"
)

func TestSummary(t *testing.T) {
	s := store.New()
	_ = s.Add(store.Invoice{Number: "INV-2026-001", Customer: "Acme", Minor: 1205})
	_ = s.Add(store.Invoice{Number: "INV-2026-002", Customer: "Acme", Minor: 50})
	want := []string{"INV-2026-001 €12.05", "INV-2026-002 €0.50", "Total €12.55"}
	if got := Summary(s, "Acme"); !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v", got)
	}
}
