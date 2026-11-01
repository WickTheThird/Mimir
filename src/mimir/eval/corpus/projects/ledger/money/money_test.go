package money

import "testing"

func TestParseMinor(t *testing.T) {
	cases := map[string]int64{"12.34": 1234, "7": 700, "-0.50": -50}
	for in, want := range cases {
		got, err := ParseMinor(in)
		if err != nil || got != want {
			t.Errorf("ParseMinor(%q) = %d, %v; want %d", in, got, err, want)
		}
	}
}

func TestFormatMinor(t *testing.T) {
	if got := FormatMinor(1205, "EUR"); got != "€12.05" {
		t.Errorf("got %q", got)
	}
	if got := FormatMinor(-50, "EUR"); got != "-€0.50" {
		t.Errorf("got %q", got)
	}
}
