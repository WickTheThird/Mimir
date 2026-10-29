from invoicing.render import legacy_render, render_text


def test_render_text(invoice):
    text = render_text(invoice)
    assert "Invoice INV-2026-001" in text
    assert "Bricks x3  €37.50" in text
    assert "Subtotal: €117.50" in text
    assert "Total: €144.53" in text
    assert "Due: 2026-04-01" in text


def test_legacy_render(invoice):
    assert legacy_render(invoice) == "INV-2026-001;Acme;11750"
