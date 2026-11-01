"""One parser for every language: definitions, errors, and code compared without comments."""

import pytest

from mimir.agent.syntax import definitions, errors, language_of, same_code

GO = """package store

import (
\t"errors"
\t"fmt"
)

const MaxItems = 10

var ErrMissing = errors.New("missing")

type Store struct{ items map[string]int }

func (s *Store) Get(k string) (int, error) {
\tv, ok := s.items[k]
\tif !ok {
\t\treturn 0, fmt.Errorf("no %s: %w", k, ErrMissing)
\t}
\treturn v, nil
}

func New() *Store { return &Store{items: map[string]int{}} }
"""

TS = """import { x } from "./x";
export const LIMIT = 3;
export interface Item { id: string }
export function total(items: Item[]): number { return items.length; }
export class Cart {
  private items: Item[] = [];
  add(item: Item): void { this.items.push(item); }
}
"""

RUST = """use std::collections::HashMap;
pub const LIMIT: usize = 3;
#[derive(Debug)]
pub struct Store { items: HashMap<String, i32> }
impl Store {
    pub fn get(&self, k: &str) -> Option<i32> { self.items.get(k).copied() }
}
"""


def spans(text, language):
    return {d.name: (d.kind, d.start, d.end) for d in definitions(text, language)}


def test_go_definitions_name_methods_by_their_receiver():
    found = spans(GO, "go")
    assert found["<imports>"] == ("imports", 3, 6)
    assert found["MaxItems"] == ("value", 8, 8)
    assert found["Store"] == ("type", 12, 12)
    assert found["Store.Get"] == ("function", 14, 20)
    assert found["New"] == ("function", 22, 22)


def test_typescript_exports_and_class_methods():
    found = spans(TS, "typescript")
    assert found["total"] == ("function", 4, 4)
    assert found["Cart"] == ("type", 5, 8)
    assert found["Cart.add"] == ("function", 7, 7)
    assert found["LIMIT"][0] == "value"


def test_rust_impl_methods_and_attributes_belong_to_their_item():
    found = spans(RUST, "rust")
    assert found["Store"] == ("type", 3, 4)
    assert found["Store.get"] == ("function", 6, 6)


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("func main( {", "go"),
        ("def f(:\n  pass", "python"),
        ("fn x( {", "rust"),
        ("function f( {", "javascript"),
        ("class A { void m( }", "java"),
    ],
)
def test_a_broken_file_is_reported_with_a_line(text, language):
    assert errors(text, language) and errors(text, language)[0].startswith("line 1")


def test_a_clean_file_has_no_errors():
    assert errors(GO, "go") == [] and errors(TS, "typescript") == [] and errors(RUST, "rust") == []


def test_comments_layout_and_quote_style_are_not_changes():
    assert same_code("const a = 'x';\n", 'const a = "x"; // hi\n', "typescript")
    assert same_code("x := 1\n", "x := 1 // note\n", "go")
    assert not same_code("const a = 1;\n", "const a = 2;\n", "typescript")


def test_languages_by_extension():
    assert [language_of(p) for p in ("a.go", "b.tsx", "c.rs", "d.py", "e.txt")] == [
        "go",
        "tsx",
        "rust",
        "python",
        None,
    ]
