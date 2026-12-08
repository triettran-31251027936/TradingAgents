"""Choose role models from LangGraph metadata, preserving its original workflow."""

from __future__ import annotations

from langchain_core.runnables import Runnable
from langchain_core.runnables.config import ensure_config

ROLE_NAMES = (
    "Market Analyst",
    "Sentiment Analyst",
    "News Analyst",
    "Fundamentals Analyst",
    "Bull Researcher",
    "Bear Researcher",
    "Research Manager",
    "Trader",
    "Aggressive Analyst",
    "Conservative Analyst",
    "Neutral Analyst",
    "Portfolio Manager",
    "Memory Log",
)


class RoleModel(Runnable):
    def __init__(
        self,
        fallback,
        models,
        *,
        tools=None,
        tool_kwargs=None,
        schema=None,
        schema_kwargs=None,
        forced_role=None,
        runtime=None,
        specs=None,
    ):
        self.fallback, self.models = fallback, models
        self.tools, self.tool_kwargs = tools, tool_kwargs or {}
        self.schema, self.schema_kwargs = schema, schema_kwargs or {}
        self.forced_role = forced_role
        self.runtime, self.specs = runtime, specs or {}

    def _copy(self, **changes):
        values = {
            "fallback": self.fallback,
            "models": self.models,
            "tools": self.tools,
            "tool_kwargs": self.tool_kwargs,
            "schema": self.schema,
            "schema_kwargs": self.schema_kwargs,
            "forced_role": self.forced_role,
            "runtime": self.runtime,
            "specs": self.specs,
        }
        values.update(changes)
        return RoleModel(**values)

    def bind_tools(self, tools, **kwargs):
        return self._copy(tools=tools, tool_kwargs=kwargs)

    def with_structured_output(self, schema, **kwargs):
        return self._copy(schema=schema, schema_kwargs=kwargs, tools=None)

    def invoke(self, input, config=None, **kwargs):
        cfg = ensure_config(config)
        metadata = cfg.get("metadata", {})
        role = self.forced_role or metadata.get("langgraph_node")
        if role not in ROLE_NAMES:
            # Nested analyst graphs name their own LLM node "agent"; the
            # enclosing analyst is recorded in the checkpoint namespace.
            namespace = metadata.get("langgraph_checkpoint_ns", "")
            role = next(
                (
                    part.split(":", 1)[0]
                    for part in namespace.split("|")
                    if part.split(":", 1)[0] in ROLE_NAMES
                ),
                None,
            )
        model = self.models.get(role, self.fallback)
        schema = self.schema
        structured_retry = None
        plain_sentiment = False
        if self.runtime and self.runtime.guarded_sentiment(role):
            from desktop.grounding import GroundedSentimentReport

            plain_sentiment = schema is None
            schema = GroundedSentimentReport
        if self.runtime and self.runtime.quant and role == "Portfolio Manager":
            from desktop.runtime_models import ExecutablePortfolioDecision
            from tradingagents.agents.schemas import PortfolioDecision

            if schema is PortfolioDecision:
                schema = ExecutablePortfolioDecision
            if isinstance(schema, type) and issubclass(schema, PortfolioDecision):
                from tradingagents.llm_clients.cli_client import CLIChatModel

                if isinstance(model, CLIChatModel) and model.provider == "codex_cli":
                    effort = "low" if model.cli_reasoning_effort in ("low", "medium") else "medium"
                    structured_retry = model.model_copy(update={"cli_reasoning_effort": effort})
        if schema is not None:
            model = model.with_structured_output(schema, **self.schema_kwargs)
        elif self.tools is not None:
            model = model.bind_tools(self.tools, **self.tool_kwargs)
        if self.runtime and role in ROLE_NAMES:
            value = self.runtime.prompt(input, role)
            spec = self.specs.get(role, {})
            try:
                result = self.runtime.invoke(role, spec, model, value, cfg, schema=schema)
            except TimeoutError:
                if structured_retry is None:
                    raise
                retry_spec = {
                    **spec, "provider": structured_retry.provider, "model": structured_retry.model_name,
                    "effort": structured_retry.cli_reasoning_effort, "retry_reason": "structured_output_timeout",
                }
                self.runtime.emit("warning", {"message": (
                    "Portfolio Manager hết thời gian. Đang thử lại một lần với cùng đầu vào "
                    "và cùng định dạng quyết định."
                )})
                result = self.runtime.invoke(
                    role, retry_spec, structured_retry.with_structured_output(schema, **self.schema_kwargs),
                    value, cfg, schema=schema,
                )
            if plain_sentiment:
                from langchain_core.messages import AIMessage

                from tradingagents.agents.schemas import render_sentiment_report

                return AIMessage(content=render_sentiment_report(result))
            return result
        return model.invoke(input, config=cfg, **kwargs)


def apply_role_models(graph, routes, callbacks=(), runtime=None):
    """Reuse the upstream graph with routed LLMs and run-scoped document tools."""
    if not routes and runtime is None:
        return graph
    from tradingagents.graph.setup import GraphSetup
    from tradingagents.llm_clients import create_tier_client
    from tradingagents.memory.reflection import Reflector

    models, cache = {}, {}
    if not hasattr(graph, "_desktop_base_models"):
        graph._desktop_base_models = (graph.quick_thinking_llm, graph.deep_thinking_llm)
    for role, spec in routes.items():
        key = (
            spec["provider"],
            spec["model"],
            spec.get("backend_url"),
            spec.get("effort"),
            spec.get("max_tokens"),
        )
        if key not in cache:
            cfg = {
                **graph.config,
                "quick_think_provider": key[0],
                "quick_think_llm": key[1],
                "backend_url": None,
                "quick_think_backend_url": key[2],
            }
            if spec.get("max_tokens") is not None:
                cfg["max_tokens"] = spec["max_tokens"]
            from desktop.budget import constrain

            cfg = constrain(cfg, spec)
            cache[key] = create_tier_client(
                cfg,
                "quick",
                callbacks=list(callbacks),
                **(
                    {
                        "reasoning_effort"
                        if spec["provider"] == "deepseek"
                        else "cli_reasoning_effort": spec["effort"]
                    }
                    if spec.get("effort")
                    else {}
                ),
            ).get_llm()
        models[role] = cache[key]
    quick = RoleModel(graph._desktop_base_models[0], models, runtime=runtime, specs=routes)
    deep = RoleModel(graph._desktop_base_models[1], models, runtime=runtime, specs=routes)
    graph.quick_thinking_llm, graph.deep_thinking_llm = quick, deep
    graph.reflector = Reflector(quick._copy(forced_role="Memory Log"))
    graph.graph_setup = GraphSetup(
        quick, deep, graph.conditional_logic, graph.config["max_tool_rounds"]
    )
    extensions = {}
    if runtime and runtime.quant:
        tools = []
        filing_catalog = runtime.quant.get("filings_catalog") or {}
        if filing_catalog.get("filings"):
            from desktop.issuer_filings import tools_for

            tools.extend(tools_for(filing_catalog, graph.config["data_cache_dir"]))
        screening = runtime.quant.get("bank_screen") or {}
        if screening.get("members"):
            from desktop.bank_screen import make_tool

            tools.append(make_tool(screening, runtime.quant["ticker"]))
        equity = runtime.quant.get("bank_equity") or {}
        if equity.get("status") == "available":
            from desktop.bank_equity import make_tool as make_equity_tool

            tools.append(make_equity_tool(equity))
        if enterprise := runtime.quant.get("enterprise_dcf_inputs"):
            from desktop.enterprise_dcf import make_tool as make_dcf_tool

            tools.append(make_dcf_tool(enterprise))
        if tools:
            extensions["fundamentals_tools"] = tuple(tools)
    graph.workflow = graph.graph_setup.setup_graph(
        graph.selected_analysts, memory_node=graph._memory_step, **extensions
    )
    graph.graph = graph.workflow.compile()
    return graph


from contextlib import contextmanager  # noqa: E402


@contextmanager
def backtest_role_models(routes):
    """Use the same role transports in upstream backtest's graph factory.

    A desktop job owns one Python process, so this scoped factory override is
    isolated from other desktop requests and restores the original on failure.
    The original backtest loop, scoring, resume and settlement stay unchanged.
    """
    if not routes:
        yield
        return
    from tradingagents import backtest

    original = backtest.TradingAgentsGraph

    def factory(*args, **kwargs):
        return apply_role_models(original(*args, **kwargs), routes)

    backtest.TradingAgentsGraph = factory
    try:
        yield
    finally:
        backtest.TradingAgentsGraph = original
