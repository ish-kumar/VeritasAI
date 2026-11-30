"""Smoke check: the app and every graph node import as the `src` package (guards the M0 import-layout fix)."""


def test_app_and_graph_import():
    import main
    from src.graph.state_machine import create_legal_rag_graph

    assert main.app.title
    assert create_legal_rag_graph() is not None
