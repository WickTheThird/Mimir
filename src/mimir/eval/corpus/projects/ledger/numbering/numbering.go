package numbering

import (
	"fmt"
	"regexp"
	"strconv"
)

var pattern = regexp.MustCompile(`^([A-Z]+)-(\d{4})-(\d{3,})$`)

// Parse splits an invoice number into prefix, year and sequence.
func Parse(number string) (string, int, int, error) {
	m := pattern.FindStringSubmatch(number)
	if m == nil {
		return "", 0, 0, fmt.Errorf("not an invoice number: %q", number)
	}
	year, _ := strconv.Atoi(m[2])
	seq, _ := strconv.Atoi(m[3])
	return m[1], year, seq, nil
}

// Next is the next number in the year's sequence, starting at 001.
func Next(prefix string, year int, existing []string) string {
	highest := 0
	for _, number := range existing {
		p, y, seq, err := Parse(number)
		if err != nil {
			continue
		}
		if p == prefix && y == year && seq > highest {
			highest = seq
		}
	}
	return fmt.Sprintf("%s-%d-%03d", prefix, year, highest+1)
}
