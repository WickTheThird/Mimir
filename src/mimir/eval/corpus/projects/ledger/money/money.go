package money

import (
	"fmt"
	"strconv"
	"strings"
)

var symbols = map[string]string{"EUR": "€"}

// ParseMinor reads a decimal amount such as "12.34" as minor units.
func ParseMinor(amount string) (int64, error) {
	text := strings.TrimSpace(amount)
	negative := strings.HasPrefix(text, "-")
	text = strings.TrimPrefix(text, "-")
	whole, fraction, _ := strings.Cut(text, ".")
	fraction = (fraction + "00")[:2]
	w, err := strconv.ParseInt(whole, 10, 64)
	if err != nil {
		return 0, fmt.Errorf("parse %q: %w", amount, err)
	}
	f, err := strconv.ParseInt(fraction, 10, 64)
	if err != nil {
		return 0, fmt.Errorf("parse %q: %w", amount, err)
	}
	minor := w*100 + f
	if negative {
		minor = -minor
	}
	return minor, nil
}

// FormatMinor renders minor units with the currency symbol.
func FormatMinor(minor int64, currency string) string {
	symbol, ok := symbols[currency]
	if !ok {
		symbol = "€"
	}
	sign := ""
	if minor < 0 {
		sign = "-"
		minor = -minor
	}
	return fmt.Sprintf("%s%s%d.%02d", sign, symbol, minor/100, minor%100)
}
