from cloudops.handlers.common import Lazy


def test_lazy_does_not_build_until_first_use():
    calls = []
    lazy = Lazy(lambda: calls.append(1) or type("C", (), {"ping": lambda self: "pong"})())
    assert calls == []
    assert lazy.ping() == "pong" and lazy.ping() == "pong"
    assert calls == [1]  # built exactly once


def test_lazy_build_failure_surfaces_on_use_not_on_creation():
    def boom():
        raise RuntimeError("secret has no value yet")
    lazy = Lazy(boom)  # must not raise here (intake still answers 401 for unsigned calls)
    try:
        lazy.anything
    except RuntimeError as e:
        assert "no value yet" in str(e)
    else:
        raise AssertionError("expected the build error on first use")
