"""CLI transport, tool loop and structured decisions, without paid inference."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel

from tradingagents.llm_clients.cli_client import CLIChatModel, _strict_schema
from tradingagents.llm_clients.factory import create_llm_client, create_tier_client


@pytest.fixture
def cli_model(tmp_path, monkeypatch):
    executable = tmp_path / "fake-cli"
    executable.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        + """
import json, os, pathlib, sys, time
args = sys.argv[1:]
prompt = next((a.split("=", 1)[1] for a in args if a.startswith("--print=")), None)
if prompt is None:
    prompt = sys.stdin.read()
pathlib.Path(os.environ["TEST_CAPTURE"]).write_text(prompt)
time.sleep(float(os.environ.get("TEST_DELAY", "0")))
if os.environ.get("TEST_ERROR_MESSAGE"):
    print(os.environ["TEST_ERROR_MESSAGE"], file=sys.stderr)
sys.exit(int(os.environ["TEST_EXIT"])) if os.environ.get("TEST_EXIT") else None
answer = json.loads(os.environ.get("TEST_ANSWER", '{"content":"report","tool_calls":[]}'))
if "exec" in args:
    schema = pathlib.Path(args[args.index("--output-schema") + 1])
    json.loads(schema.read_text())
    pathlib.Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps(answer))
    events = [{"type":"turn.completed"}]
else:
    events = [{"event":"result","result":{"status":"SUCCESS","structured_output":answer}}]
if os.environ.get("TEST_NATIVE_TOOL"):
    events.insert(0, {"type":"item.completed","item":{"type":"command_execution"},
        "event":"step_update","step_update":{"step_type":"tool"}})
if os.environ.get("TEST_FINISH"):
    events.insert(0, {"event":"step_update","step_update":{"step_type":"tool","tool_name":"finish"}})
if os.environ.get("TEST_NO_COMPLETION"):
    events = []
for event in events:
    print(json.dumps(event))
""",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    monkeypatch.setenv("TEST_CAPTURE", str(tmp_path / "prompt.txt"))
    return CLIChatModel(
        provider="codex_cli",
        executable=str(executable),
        runtime_dir=str(tmp_path / "runtime"),
        timeout=5,
    )


@tool
def quote(symbol: str) -> str:
    """Get a stock quote."""
    return f"{symbol}: 100"


def test_native_worker_keeps_tool_results_and_limits_each_step(cli_model, monkeypatch, tmp_path):
    worker = Path(__file__).resolve().parents[1] / "desktop" / "native_codex.py"
    monkeypatch.setenv("TRADINGAGENTS_CODEX_BIN", cli_model.executable)
    request = {
        "system": "Use only the supplied evidence.",
        "messages": [{"role": "user", "text": "Check BID."}],
        "tools": [{
            "name": "quote", "description": "Get a stock quote.",
            "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}},
        }],
    }

    def call_worker():
        result = subprocess.run(
            [sys.executable, "-B", str(worker)],
            input=json.dumps({"model": "gpt-fixture", "request": request}),
            capture_output=True, text=True, check=True, timeout=15,
        )
        return json.loads(result.stdout)

    monkeypatch.setenv("TEST_ANSWER", json.dumps({
        "content": "", "tool_calls": [{"name": "quote", "arguments": json.dumps({"symbol": "BID"})}],
    }))
    first = call_worker()
    call, = first["calls"]
    assert call["name"] == "quote" and call["args"] == {"symbol": "BID"}
    assert first["usage"] is None
    request["messages"] += [
        {"role": "assistant", "parts": [{"type": "tool-call", **call}]},
        {"role": "tool", "results": [
            {"callId": call["callId"], "name": "quote", "output": "quote not available", "isError": True},
        ]},
    ]
    request["toolChoice"] = "none"
    assert call_worker() == {"error": "provider"}
    monkeypatch.setenv("TEST_ANSWER", '{"content":"No verified price","tool_calls":[]}')
    assert call_worker()["text"] == "No verified price"
    sent = (tmp_path / "prompt.txt").read_text()
    history = json.loads(sent.split("\nCONVERSATION:\n", 1)[1])
    assert history[-1]["tool_call_id"] == call["callId"] and history[-1]["status"] == "error"
    assert "AVAILABLE_TRADINGAGENTS_TOOLS:\n[]\n" in sent


@pytest.mark.parametrize("provider", ["codex_cli", "agy_cli"])
def test_real_subprocess_io_and_tool_result_roundtrip(cli_model, monkeypatch, tmp_path, provider):
    cli_model = cli_model.model_copy(update={"provider": provider})
    monkeypatch.setenv(
        "TEST_ANSWER",
        json.dumps(
            {"content": "", "tool_calls": [{"name": "quote", "arguments": '{"symbol":"FPT"}'}]}
        ),
    )
    bound = cli_model.bind_tools([quote])
    first = bound.invoke([HumanMessage(content="Analyze FPT")])
    call = first.tool_calls[0]
    assert call["name"] == "quote" and call["args"] == {"symbol": "FPT"}
    result = quote.invoke(call["args"])
    monkeypatch.setenv("TEST_ANSWER", '{"content":"FPT quote is 100","tool_calls":[]}')
    final = bound.invoke(
        [
            HumanMessage(content="Analyze FPT"),
            first,
            ToolMessage(content=result, name="quote", tool_call_id=call["id"]),
        ]
    )
    assert final.content == "FPT quote is 100" and not final.tool_calls
    sent = (tmp_path / "prompt.txt").read_text()
    assert "FPT: 100" in sent and call["id"] in sent


class Decision(BaseModel):
    rating: str
    price: float | None = None


@pytest.mark.parametrize("provider", ["codex_cli", "agy_cli"])
def test_structured_pydantic_decision(cli_model, monkeypatch, provider):
    monkeypatch.setenv("TEST_ANSWER", '{"rating":"Hold","price":null}')
    model = cli_model.model_copy(update={"provider": provider})
    decision = model.with_structured_output(Decision).invoke("Decide")
    assert isinstance(decision, Decision) and decision.rating == "Hold" and decision.price is None


def test_schema_conversion_keeps_nullability_without_mutating_original():
    original = Decision.model_json_schema()
    strict = _strict_schema(original)
    assert strict["required"] == ["rating", "price"]
    assert strict["additionalProperties"] is False
    assert {s["type"] for s in strict["properties"]["price"]["anyOf"]} == {"number", "null"}
    assert original["properties"]["price"]["default"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"content": "", "tool_calls": [{"name": "delete_files", "arguments": "{}"}]},
        {"content": "", "tool_calls": [{"name": "quote", "arguments": "[]"}]},
        {"content": 3, "tool_calls": []},
    ],
)
def test_invalid_output_is_refused(cli_model, monkeypatch, payload):
    monkeypatch.setenv("TEST_ANSWER", json.dumps(payload))
    with pytest.raises(ValueError):
        cli_model.bind_tools([quote]).invoke("Analyze")


@pytest.mark.parametrize("provider", ["codex_cli", "agy_cli"])
def test_native_tool_usage_is_refused(cli_model, monkeypatch, provider):
    monkeypatch.setenv("TEST_NATIVE_TOOL", "1")
    with pytest.raises(RuntimeError, match="native tool"):
        cli_model.model_copy(update={"provider": provider}).invoke("Analyze")


def test_agy_schema_finish_is_not_an_external_tool(cli_model, monkeypatch):
    monkeypatch.setenv("TEST_FINISH", "1")
    assert (
        cli_model.model_copy(update={"provider": "agy_cli"}).invoke("Analyze").content == "report"
    )


def test_agy_refuses_long_history_without_truncation(cli_model, monkeypatch):
    import tradingagents.llm_clients.cli_client as cli

    monkeypatch.setattr(cli, "agy_prompt_budget", lambda command: 120_000)
    with pytest.raises(ValueError, match="no history was truncated"):
        cli_model.model_copy(update={"provider": "agy_cli"}).invoke("x" * 120_001)


def test_agy_darwin_budget_includes_environment_and_preserves_longer_input(monkeypatch):
    import tradingagents.llm_clients.cli_client as cli

    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setattr(cli.os, "sysconf", lambda name: 1_048_576)
    assert cli.agy_prompt_budget(["agy", "--sandbox"]) == 200_000
    monkeypatch.setattr(cli.os, "sysconf", lambda name: 131_072)
    assert 0 < cli.agy_prompt_budget(["agy", "--sandbox"]) < 120_000


def test_timeout_terminates_process(cli_model, monkeypatch):
    monkeypatch.setenv("TEST_DELAY", "10")
    with pytest.raises(TimeoutError):
        cli_model.model_copy(update={"timeout": 0.2}).invoke("Analyze")


def test_cli_failure_never_becomes_a_report(cli_model, monkeypatch):
    monkeypatch.setenv("TEST_EXIT", "2")
    with pytest.raises(RuntimeError, match="sign-in"):
        cli_model.invoke("Analyze")


def test_missing_completion_is_not_success(cli_model, monkeypatch):
    monkeypatch.setenv("TEST_NO_COMPLETION", "1")
    with pytest.raises(RuntimeError, match="complete"):
        cli_model.invoke("Analyze")


def test_factory_and_split_tiers_use_cli_without_api_keys(cli_model, monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_CODEX_BIN", cli_model.executable)
    monkeypatch.setenv("TRADINGAGENTS_AGY_BIN", cli_model.executable)
    for provider in ("codex_cli", "agy_cli"):
        assert create_llm_client(provider, "default").get_llm().provider == provider
    config = {
        "llm_provider": "codex_cli",
        "quick_think_llm": "default",
        "deep_think_provider": "agy_cli",
        "deep_think_llm": "default",
    }
    assert create_tier_client(config, "quick").get_llm().provider == "codex_cli"
    assert create_tier_client(config, "deep").get_llm().provider == "agy_cli"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("You have hit your usage limit. private-key-do-not-display", "usage limit reached"),
        ("Unauthorized: private-key-do-not-display", "sign-in required"),
    ],
)
def test_known_cli_errors_are_actionable_without_echoing_provider_secrets(
    cli_model, monkeypatch, message, expected
):
    monkeypatch.setenv("TEST_EXIT", "1")
    monkeypatch.setenv("TEST_ERROR_MESSAGE", message)
    with pytest.raises(RuntimeError, match=expected) as error:
        cli_model.invoke("Analyze")
    assert "private-key-do-not-display" not in str(error.value)


def test_stateless_cli_requests_can_run_in_parallel_with_a_bound(tmp_path):
    import concurrent.futures

    executable = tmp_path / "parallel-cli"
    capture = tmp_path / "captures"
    capture.mkdir()
    executable.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        + """
import json, os, pathlib, sys, time
args=sys.argv[1:]; prompt=sys.stdin.read(); start=time.monotonic()
folder=pathlib.Path("""
        + repr(str(capture))
        + """)
(folder/(str(os.getpid())+'.start')).write_text('started')
deadline=time.monotonic()+3
while len(list(folder.glob('*.start')))<2 and time.monotonic()<deadline:time.sleep(.02)
time.sleep(.15)
pathlib.Path(args[args.index('--output-last-message')+1]).write_text(json.dumps({'content':'ok','tool_calls':[]}))
(folder/(str(os.getpid())+'.json')).write_text(json.dumps({'start':start,'end':time.monotonic(),'cwd':str(pathlib.Path.cwd()),'prompt':prompt}))
print(json.dumps({'type':'turn.completed'}))
"""
    )
    executable.chmod(0o700)
    model = CLIChatModel(
        provider="codex_cli",
        executable=str(executable),
        runtime_dir=str(tmp_path / "runtime"),
        max_concurrency=2,
        timeout=10,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        answers = list(executor.map(lambda i: model.invoke(f"private job {i}").content, range(4)))
    assert answers == ["ok"] * 4
    rows = [json.loads(p.read_text()) for p in capture.glob("*.json")]
    assert len({r["cwd"] for r in rows}) == 4
    intervals = sorted([(r["start"], 1) for r in rows] + [(r["end"], -1) for r in rows])
    count = peak = 0
    for _, change in intervals:
        count += change
        peak = max(peak, count)
    assert peak == 2
    assert all(not __import__("pathlib").Path(r["cwd"]).exists() for r in rows)


def test_codex_native_reasoning_effort_is_explicit(cli_model, tmp_path):
    model = cli_model.model_copy(
        update={"cli_reasoning_effort": "high", "model_name": "gpt-6.1-sol"}
    )
    command = model._command(tmp_path, tmp_path / "schema.json")
    assert command[command.index("--config") + 1] == 'model_reasoning_effort="high"'
    assert command[command.index("--model") + 1] == "gpt-6.1-sol"
    assert command[-1] == "-"


def test_neon_high_worker_uses_approved_cli_and_high_effort(cli_model, monkeypatch, tmp_path):
    from desktop.native_codex import run

    monkeypatch.setenv("TRADINGAGENTS_AGY_BIN", cli_model.executable)
    monkeypatch.setenv("TRADINGAGENTS_CODEX_BIN", "/does/not/exist")
    model = cli_model.model_copy(update={
        "provider": "agy_cli", "model_name": "gemini-4-neon-high", "cli_reasoning_effort": "high",
    })
    command = model._command(tmp_path, tmp_path / "answer.json")
    assert command[command.index("--effort") + 1] == "high"
    assert command[command.index("--model") + 1] == "gemini-4-neon-high"
    assert "--sandbox" in command and "--dangerously-skip-permissions" not in command
    reply = run({
        "provider": "agy-cli", "model": "gemini-4-neon-high", "reasoning": "high",
        "request": {"system": "Check dates", "messages": [{"role": "user", "text": "BID [e1]"}],
                    "toolChoice": "none"},
    }, str(tmp_path))
    assert reply["text"] == "report"
    assert "BID [e1]" in (tmp_path / "prompt.txt").read_text()
