package report

import (
	"fmt"

	"example.com/ledger/money"
	"example.com/ledger/store"
)

// Summary is one line per invoice of a customer, then the total.
func Summary(s *store.Store, customer string) []string {
	var lines []string
	var total int64
	for _, inv := range s.ByCustomer(customer) {
		lines = append(lines, fmt.Sprintf("%s %s", inv.Number, money.FormatMinor(inv.Minor, "EUR")))
		total += inv.Minor
	}
	lines = append(lines, "Total "+money.FormatMinor(total, "EUR"))
	return lines
}
