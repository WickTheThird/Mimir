package store

import (
	"errors"
	"testing"
)

func seeded(t *testing.T) *Store {
	s := New()
	for _, inv := range []Invoice{{"INV-2026-002", "Acme", 500}, {"INV-2026-001", "Acme", 1000}, {"INV-2026-003", "Bolt", 250}} {
		if err := s.Add(inv); err != nil {
			t.Fatal(err)
		}
	}
	return s
}

func TestGetAndMissing(t *testing.T) {
	s := seeded(t)
	if inv, err := s.Get("INV-2026-001"); err != nil || inv.Minor != 1000 {
		t.Fatalf("got %v %v", inv, err)
	}
	if _, err := s.Get("INV-2026-099"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound, got %v", err)
	}
}

func TestDuplicate(t *testing.T) {
	if err := seeded(t).Add(Invoice{"INV-2026-001", "X", 1}); err == nil {
		t.Fatal("duplicate accepted")
	}
}

func TestByCustomer(t *testing.T) {
	got := seeded(t).ByCustomer("Acme")
	if len(got) != 2 || got[0].Number != "INV-2026-001" {
		t.Fatalf("got %v", got)
	}
}

func TestLegacyTotal(t *testing.T) {
	if got := seeded(t).LegacyTotal(); got != 1750 {
		t.Fatalf("got %d", got)
	}
}
