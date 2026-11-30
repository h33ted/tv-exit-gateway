from gatewayd.policy import AUTO, choose_exit_node

from .conftest import peer


def test_auto_picks_first_available_in_order() -> None:
    peers = [peer("a", online=False), peer("b"), peer("c")]
    choice = choose_exit_node(peers, ["a", "b", "c"], AUTO, None)
    assert choice.node is not None and choice.node.id == "b"


def test_auto_is_sticky_while_current_is_usable() -> None:
    peers = [peer("a"), peer("b")]
    choice = choose_exit_node(peers, ["a", "b"], AUTO, current_id="b")
    assert choice.node is not None and choice.node.id == "b"


def test_auto_ignores_current_outside_candidates() -> None:
    peers = [peer("a"), peer("x")]
    choice = choose_exit_node(peers, ["a"], AUTO, current_id="x")
    assert choice.node is not None and choice.node.id == "a"


def test_auto_skips_quarantined_and_non_exit_nodes() -> None:
    peers = [peer("a"), peer("b", exit_opt=False), peer("c")]
    choice = choose_exit_node(peers, ["a", "b", "c"], AUTO, None, quarantined={"a"})
    assert choice.node is not None and choice.node.id == "c"


def test_auto_none_available() -> None:
    choice = choose_exit_node([peer("a", online=False)], ["a"], AUTO, None)
    assert choice.node is None
    assert "none of the selected" in choice.reason


def test_auto_without_candidates() -> None:
    choice = choose_exit_node([peer("a")], [], AUTO, None)
    assert choice.node is None
    assert "no exit nodes selected" in choice.reason


def test_pinned_ignores_quarantine() -> None:
    choice = choose_exit_node([peer("a"), peer("b")], ["a", "b"], "b", None, quarantined={"b"})
    assert choice.node is not None and choice.node.id == "b"


def test_pinned_offline_gives_none_without_fallback() -> None:
    choice = choose_exit_node([peer("a"), peer("b", online=False)], ["a", "b"], "b", None)
    assert choice.node is None
    assert "pinned" in choice.reason
