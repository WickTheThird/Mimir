package store

import (
	"errors"
	"fmt"
	"sort"
)

// ErrNotFound is returned when an invoice does not exist.
var ErrNotFound = errors.New("not found")

// Invoice is one bill to one customer.
type Invoice struct {
	Number   string
	Customer string
	Minor    int64
}

// Store keeps invoices by number.
type Store struct {
	byNumber map[string]Invoice
}

// New returns an empty store.
func New() *Store {
	return &Store{byNumber: map[string]Invoice{}}
}

// Add stores an invoice, refusing a duplicate number.
func (s *Store) Add(inv Invoice) error {
	if _, ok := s.byNumber[inv.Number]; ok {
		return fmt.Errorf("duplicate invoice %s", inv.Number)
	}
	s.byNumber[inv.Number] = inv
	return nil
}

// Get returns the invoice with this number.
func (s *Store) Get(number string) (Invoice, error) {
	inv, ok := s.byNumber[number]
	if !ok {
		return Invoice{}, fmt.Errorf("invoice %s: %w", number, ErrNotFound)
	}
	return inv, nil
}

// ByCustomer lists a customer's invoices in number order.
func (s *Store) ByCustomer(customer string) []Invoice {
	var out []Invoice
	for _, inv := range s.byNumber {
		if inv.Customer == customer {
			out = append(out, inv)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Number < out[j].Number })
	return out
}

// LegacyTotal is deprecated: the sum of every invoice, from before reports.
func (s *Store) LegacyTotal() int64 {
	var total int64
	for _, inv := range s.byNumber {
		total += inv.Minor
	}
	return total
}
