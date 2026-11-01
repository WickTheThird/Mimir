package numbering

import "testing"

func TestNext(t *testing.T) {
	if got := Next("INV", 2026, []string{"INV-2026-001", "INV-2026-002"}); got != "INV-2026-003" {
		t.Fatalf("got %s", got)
	}
}

func TestParse(t *testing.T) {
	if _, _, _, err := Parse("nope"); err == nil {
		t.Fatal("accepted garbage")
	}
}
