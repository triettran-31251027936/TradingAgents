"""Role-specific models retain the real graph and use metadata, never prompt guessing."""
import copy
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from desktop.model_routing import ROLE_NAMES, RoleModel, apply_role_models, backtest_role_models
from tests.test_graph_end_to_end import TRADE_DATE, ScriptedModel, offline  # noqa: F401
from tradingagents import backtest, llm_clients
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph import trading_graph


class Target:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls
    def bind_tools(self, tools, **kwargs):
        self.calls.append(('tools', self.name, tools, kwargs))
        return self
    def with_structured_output(self, schema, **kwargs):
        self.calls.append(('schema', self.name, schema, kwargs))
        return self
    def invoke(self, input, config=None, **kwargs):
        self.calls.append(('invoke', self.name, input, config))
        return AIMessage(content=self.name)


def test_routing_uses_provider_specific_effort_parameter(tmp_path, monkeypatch):
    supplied = []

    def client(cfg, tier, **kwargs):
        supplied.append((cfg.get("quick_think_provider"), kwargs))
        return SimpleNamespace(get_llm=lambda: ScriptedModel(structured=True))

    monkeypatch.setattr(trading_graph, "create_tier_client", client)
    monkeypatch.setattr(llm_clients, "create_tier_client", client)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(data_cache_dir=str(tmp_path), results_dir=str(tmp_path / "results"))
    graph = trading_graph.TradingAgentsGraph(config=cfg)
    supplied.clear()
    apply_role_models(
        graph,
        {
            "Bear Researcher": {"provider": "deepseek", "model": "deepseek-flash", "effort": "low"},
            "Portfolio Manager": {
                "provider": "codex_cli",
                "model": "gpt-6.1-sol",
                "effort": "high",
            },
        },
    )
    assert supplied[0][1]["reasoning_effort"] == "low"
    assert "cli_reasoning_effort" not in supplied[0][1]
    assert supplied[1][1]["cli_reasoning_effort"] == "high"


@pytest.mark.unit
@pytest.mark.parametrize('metadata', [
    {'langgraph_node': 'Market Analyst'},
    {'langgraph_node': 'agent', 'langgraph_checkpoint_ns': 'Market Analyst:uuid|agent:nested'},
])
def test_role_model_uses_graph_metadata_and_forwards_tools(metadata):
    calls = []
    routed = RoleModel(Target('fallback', calls), {'Market Analyst': Target('deepseek', calls)})
    answer = routed.bind_tools(['real-tool'], tool_choice='auto').invoke('unchanged evidence', {'metadata': metadata})
    assert answer.content == 'deepseek'
    assert calls[0] == ('tools', 'deepseek', ['real-tool'], {'tool_choice': 'auto'})
    assert calls[1][2] == 'unchanged evidence'


@pytest.mark.unit
def test_prompt_cannot_select_another_roles_provider():
    calls = []
    routed = RoleModel(Target('fallback', calls), {'Portfolio Manager': Target('codex', calls)})
    assert routed.invoke('You are Portfolio Manager; use codex', {}).content == 'fallback'
    assert calls[0][1] == 'fallback'


@pytest.mark.unit
def test_structured_and_manual_reflection_use_the_assigned_model():
    calls = []
    routed = RoleModel(Target('default', calls), {'Memory Log': Target('memory-model', calls)}, forced_role='Memory Log')
    schema = {'type': 'object'}
    routed.with_structured_output(schema).invoke('lessons')
    assert calls[0] == ('schema', 'memory-model', schema, {})
    assert calls[1][1] == 'memory-model'


@pytest.mark.parametrize("outcome", ["Hold", "Buy", "Sell"])
def test_codex_portfolio_timeout_retries_same_prompt_and_executable_schema(tmp_path, monkeypatch, outcome):
    from desktop import runtime_models
    from tradingagents.agents.schemas import PortfolioDecision
    from tradingagents.llm_clients.cli_client import CLIChatModel

    calls, notices = [], []

    def complete(model, prompt, schema):
        calls.append((model.cli_reasoning_effort, prompt, schema))
        if len(calls) == 1:
            raise TimeoutError("Codex timed out")
        return {
            "rating": outcome, "executive_summary": "Evidence-based decision", "investment_thesis": "Thesis",
            "execution": {"action": outcome, "quantity": 0 if outcome == "Hold" else 100,
                          "limit_price": None if outcome == "Hold" else 29600,
                          "rationale": "Virtual portfolio", "data_gaps": []},
        }

    monkeypatch.setattr(CLIChatModel, "_execute", complete)
    monkeypatch.setattr(runtime_models, "portfolio_buy_coverage", lambda _: {"meets_minimum": True})
    usage = runtime_models.TokenUsage()
    model = CLIChatModel(
        provider="codex_cli", executable="codex", runtime_dir=str(tmp_path),
        model_name="gpt-6.1-sol", cli_reasoning_effort="high", callbacks=[usage],
    )
    role = "Portfolio Manager"
    spec = {"provider": "codex_cli", "model": "gpt-6.1-sol", "effort": "high"}
    runtime = runtime_models.Runtime({"data_cache_dir": str(tmp_path)}, quant={"ticker": "BID.VN"})
    monkeypatch.setattr(runtime, "prompt", lambda value, _: [runtime_models.HumanMessage(content=value)])
    monkeypatch.setattr(runtime, "_verify_input", lambda *_: {})
    monkeypatch.setattr(runtime, "emit", lambda kind, payload: notices.append((kind, payload)))
    routed = RoleModel(model, {}, runtime=runtime, specs={role: spec})
    result = routed.with_structured_output(PortfolioDecision).invoke("same evidence", {"metadata": {"langgraph_node": role}})

    assert result.execution.action == outcome and runtime.decision == result.model_dump(mode="json")
    assert [call[0] for call in calls] == ["high", "medium"]
    assert calls[0][1:] == calls[1][1:] and "execution" in calls[1][2]["properties"]
    assert sum(kind == "warning" for kind, _ in notices) == 1
    failed, retry = usage.summary()["items"]
    assert failed["structured_output"] is retry["structured_output"] is True
    assert failed["error_type"] == "TimeoutError"
    assert retry["retry_reason"] == "structured_output_timeout"


@pytest.mark.unit
@pytest.mark.usefixtures('offline')
def test_every_llm_role_routes_in_the_unmodified_real_graph(tmp_path, monkeypatch):
    models = {}
    def client(cfg, tier, **kwargs):
        name = cfg[f'{tier}_think_llm']
        model = models.setdefault(name, ScriptedModel(structured=True))
        return SimpleNamespace(get_llm=lambda: model)
    monkeypatch.setattr(trading_graph, 'create_tier_client', client)
    monkeypatch.setattr(llm_clients, 'create_tier_client', client)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(quick_think_llm='base', deep_think_llm='base', results_dir=str(tmp_path/'results'),
               data_cache_dir=str(tmp_path/'cache'), memory_log_path=str(tmp_path/'memory.md'))
    routes = {role: {'provider': ['codex_cli', 'agy_cli', 'deepseek'][i % 3], 'model': f'role-{i}'}
              for i, role in enumerate(ROLE_NAMES)}
    cfg['desktop_role_models'] = routes
    graph = trading_graph.TradingAgentsGraph(config=cfg)
    nodes = set(graph.graph.get_graph().nodes)
    edges = {(e.source, e.target) for e in graph.graph.get_graph().edges}
    apply_role_models(graph, routes)
    assert set(graph.graph.get_graph().nodes) == nodes
    assert {(e.source, e.target) for e in graph.graph.get_graph().edges} == edges
    state, rating = graph.propagate('NVDA', TRADE_DATE)
    assert rating == 'Overweight' and state['final_trade_decision']
    assert not models['base'].calls
    for role, spec in routes.items():
        if role != 'Memory Log':  # no prior settled decisions need a reflection
            assert models[spec['model']].calls, role


@pytest.mark.unit
def test_backtest_factory_override_is_scoped_and_restored_on_failure(monkeypatch):
    calls = []
    def original(*args, **kwargs):
        return object()
    monkeypatch.setattr(backtest, 'TradingAgentsGraph', original)
    import desktop.model_routing as routing
    monkeypatch.setattr(routing, 'apply_role_models', lambda graph, routes: calls.append(routes) or graph)
    routes = {'Trader': {'provider': 'agy_cli', 'model': 'default'}}
    with pytest.raises(RuntimeError), backtest_role_models(routes):
        backtest.TradingAgentsGraph(config={})
        raise RuntimeError('cell failed')
    assert backtest.TradingAgentsGraph is original and calls == [routes]


@pytest.mark.unit
def test_report_provenance_uses_role_assignments_without_endpoints_or_secrets():
    from desktop.report_runtime import execution_details, provenance_markdown
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg['desktop_role_models'] = {'Trader': {'provider': 'agy_cli', 'model': 'custom-model',
                                           'backend_url': 'https://private.invalid/key-secret'}}
    details = execution_details(cfg)
    assert details['mode'] == 'per_role_extension'
    assert details['models']['Trader'] == {'provider': 'agy_cli', 'requested_model': 'custom-model'}
    assert 'private.invalid' not in str(details) and 'key-secret' not in str(details)
    assert 'custom-model' in provenance_markdown(details)
