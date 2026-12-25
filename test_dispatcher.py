import threading
from types import SimpleNamespace
from dispatcher import ProviderDispatcher, _Seat, _streaming_dead_socket_limits
from provider_registry import ProviderRegistry
from providers import AIProvider, ProviderResponse
from streaming.deadlines import get_deadline_policy


class FakeProvider(AIProvider):
    def __init__(self, name: str):
        self.name = name

    def generate(self, prompt: str) -> ProviderResponse:
        return ProviderResponse(
            text=f"{self.name}: {prompt}",
            model=f"{self.name}-model",
            provider=self.name
        )

class SynchronisedProvider(AIProvider):
    def __init__(self, name: str, barrier: threading.Barrier):
        self.name = name
        self.barrier = barrier

    def generate(self, prompt: str) -> ProviderResponse:
        self.barrier.wait(timeout=2)

        return ProviderResponse(
            text=f"{self.name}: {prompt}",
            model=f"{self.name}-model",
            provider=self.name
        )


class FailingProvider(AIProvider):
    def generate(self, prompt: str) -> ProviderResponse:
        raise RuntimeError("Simulated provider failure")


def test_dispatcher():
    registry = ProviderRegistry()

    registry.register("openai", FakeProvider("openai"))
    registry.register("gemini", FailingProvider())
    registry.register("claude", FakeProvider("claude"))

    dispatcher = ProviderDispatcher(registry)

    results = dispatcher.dispatch("Hello Palace")

    assert len(results) == 3

    assert results["openai"].succeeded
    assert results["openai"].response.text == "openai: Hello Palace"

    assert not results["gemini"].succeeded
    assert results["gemini"].response is None
    assert results["gemini"].error == "Simulated provider failure"

    assert results["claude"].succeeded
    assert results["claude"].response.text == "claude: Hello Palace"

    selected_results = dispatcher.dispatch(
        "Selective test",
        provider_names=["openai", "claude"]
    )

    assert len(selected_results) == 2
    assert "openai" in selected_results
    assert "claude" in selected_results
    assert "gemini" not in selected_results

    barrier = threading.Barrier(3)

    parallel_registry = ProviderRegistry()
    parallel_registry.register(
        "one",
        SynchronisedProvider("one", barrier)
    )
    parallel_registry.register(
        "two",
        SynchronisedProvider("two", barrier)
    )
    parallel_registry.register(
        "three",
        SynchronisedProvider("three", barrier)
    )

    parallel_dispatcher = ProviderDispatcher(
        parallel_registry,
        max_workers=3
    )

    parallel_results = parallel_dispatcher.dispatch(
        "Parallel test"
    )

    assert all(
        result.succeeded
        for result in parallel_results.values()
    )


def test_streaming_dead_socket_limits():
    frontier = get_deadline_policy("frontier_reasoning", "round1")

    seat_pre_semantic = _Seat("openai", policy=frontier)
    assert _streaming_dead_socket_limits(seat_pre_semantic, 0.0) == (930.0, 0.0)

    seat_post_semantic = _Seat(
        "openai",
        policy=frontier,
        snapshot=SimpleNamespace(first_semantic_at=10.0, extra_grace_sec=0.0),
    )
    assert _streaming_dead_socket_limits(seat_post_semantic, 0.0) == (330.0, 0.0)

    seat_with_grace = _Seat(
        "openai",
        policy=frontier,
        snapshot=SimpleNamespace(first_semantic_at=0.0, extra_grace_sec=60.0),
    )
    assert _streaming_dead_socket_limits(seat_with_grace, 0.0) == (990.0, 0.0)

    seat_no_policy = _Seat("openai", policy=None)
    assert _streaming_dead_socket_limits(seat_no_policy, 0.0) == (930.0, 0.0)

    assert _streaming_dead_socket_limits(_Seat("openai", policy=frontier), 12.0) == (120.0, 120.0)
    _, abs_180 = _streaming_dead_socket_limits(_Seat("openai", policy=frontier), 180.0)
    assert abs_180 == 450.0


if __name__ == "__main__":
    test_dispatcher()
    test_streaming_dead_socket_limits()
    print("Dispatcher tests passed.")
