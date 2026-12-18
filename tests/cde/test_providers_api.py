"""Provider configuration (MOCK transports/clients, labelled) and the FastAPI surface."""
import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.cde.agents.base import WorkingAgent
from app.cde.api import create_app
from app.cde.config import Settings
from app.cde.evidence import SourceUnavailable
from app.cde.llm import AnthropicProvider, LLMProvider, LLMUnavailable, NullProvider, OpenAIProvider, get_llm
from app.cde.research_providers import TavilyProvider


class Out(BaseModel):
    x: int


class FakeLLM(LLMProvider):
    """MOCK provider returning scripted text."""
    name = "fake"

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)

    def _complete(self, system, user):
        return self.replies.pop(0), 10, 5


def test_llm_provider_selection_and_missing_key():
    assert isinstance(get_llm(Settings(llm_provider="none")), NullProvider)
    with pytest.raises(LLMUnavailable):
        get_llm(Settings(llm_provider="anthropic", anthropic_api_key=None))
    with pytest.raises(LLMUnavailable):
        get_llm(Settings(llm_provider="openai", openai_api_key=None))
    with pytest.raises(LLMUnavailable):
        get_llm(Settings(llm_provider="bogus"))
    with pytest.raises(LLMUnavailable):
        NullProvider().structured(Out, "s", "u")


def test_llm_structured_retries_on_invalid_json_and_tracks_usage():
    p = FakeLLM(["not json", '{"x": "str"}', 'noise {"x": 3} noise'])
    assert p.structured(Out, "s", "u").x == 3
    assert p.usage.calls == 3 and p.usage.input_tokens == 30 and p.usage.cost(1.0, 2.0) == pytest.approx(60 / 1e6)


def test_llm_structured_gives_up_after_retries():
    with pytest.raises(LLMUnavailable):
        FakeLLM(["bad"] * 5).structured(Out, "s", "u", max_parse_retries=1)


def test_anthropic_and_openai_adapters_with_fake_clients():
    class A:
        class messages:
            @staticmethod
            def create(**kw):
                class B:
                    type = "text"
                    text = '{"x": 1}'

                class U:
                    input_tokens = 7
                    output_tokens = 3

                class R:
                    content = [B()]
                    usage = U()

                return R()

    assert AnthropicProvider(None, "m", client=A()).structured(Out, "s", "u").x == 1

    class O:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    class M:
                        content = '{"x": 2}'

                    class C:
                        message = M()

                    class U:
                        prompt_tokens = 4
                        completion_tokens = 2

                    class R:
                        choices = [C()]
                        usage = U()

                    return R()

    assert OpenAIProvider(None, "m", client=O()).structured(Out, "s", "u").x == 2


def test_tavily_provider_with_mock_transport():
    def handler(req):
        return httpx.Response(200, json={"results": [{"url": "https://www.example.com/a", "title": "A", "content": "Example Corp builds widgets for enterprises. It raised funding recently."}]})
    store = TavilyProvider("k", transport=httpx.MockTransport(handler)).load("Example Corp", "https://www.example.com")
    assert store.docs and next(iter(store.docs.values())).source_type == "OFFICIAL"
    with pytest.raises(SourceUnavailable):
        TavilyProvider("k", transport=httpx.MockTransport(lambda r: httpx.Response(500))).load("X", "https://x.com")


@pytest.fixture
def client(make_engine):
    return TestClient(create_app(make_engine()))


def test_api_full_flow(client):
    assert client.get("/health").json()["status"] == "ok"
    rid = client.post("/runs", json={}).json()["run_id"]
    st = client.get(f"/runs/{rid}").json()
    assert st["status"] == "COMPLETED" and all(v["status"] == "COMPLETED" for v in st["stages"].values())
    assert any(e["type"] == "RUN_COMPLETED" for e in client.get(f"/runs/{rid}/trace").json())
    assert "Customer Discovery Report" in client.get(f"/runs/{rid}/report").json()["markdown"]
    assert client.get(f"/runs/{rid}/metrics").json()["workflow_completed"] is True
    assert client.get("/runs/nope").status_code == 404


def test_api_frontend_support_endpoints(client):
    assert "available_corpora" in client.get("/health").json()
    assert client.get("/icp").json()["criteria_weights"]
    rid = client.post("/runs", json={}).json()["run_id"]
    runs = client.get("/api/runs").json()
    assert any(r["run_id"] == rid for r in runs)
    detail = client.get(f"/api/runs/{rid}/detail").json()
    assert detail["run_id"] == rid and "stages" in detail
    ev = client.get(f"/api/runs/{rid}/evidence").json()
    assert len(ev["docs"]) > 0


def test_api_report_withheld_when_run_failed(make_engine):
    class BoomAgent(WorkingAgent):
        name, stage = "boom", "discovery"

        def run(self, ctx, feedback):
            raise RuntimeError("boom")

    eng = make_engine(working={"discovery": BoomAgent()})
    c = TestClient(create_app(eng))
    rid = c.post("/runs", json={}).json()["run_id"]
    assert c.get(f"/runs/{rid}").json()["status"] == "FAILED"
    assert c.get(f"/runs/{rid}/report").status_code == 409
    assert c.get(f"/runs/{rid}/issues").json()["open_issues"]
