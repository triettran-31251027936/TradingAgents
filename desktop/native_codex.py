"""One model step over stdin/stdout for the native TradingAgents engine."""

from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tradingagents.llm_clients import create_llm_client  # noqa: E402
from tradingagents.llm_clients.cli_client import _strict_schema  # noqa: E402


def translate(request):
    """Preserve the engine's tool-call IDs and tool outputs across model steps."""
    history = [SystemMessage(content=request["system"])]
    for item in request["messages"]:
        match item["role"]:
            case "user":
                history.append(HumanMessage(content=item["text"]))
            case "assistant":
                history.append(AIMessage(
                    content="".join(part["text"] for part in item["parts"] if part["type"] == "text"),
                    tool_calls=[
                        {"name": part["name"], "args": part["args"], "id": part["callId"]}
                        for part in item["parts"] if part["type"] == "tool-call"
                    ],
                ))
            case "tool":
                history.extend(ToolMessage(
                    content=result["output"], name=result["name"], tool_call_id=result["callId"],
                    status="error" if result.get("isError") else "success",
                ) for result in item["results"])
            case _:
                raise ValueError("Invalid model message")
    return history


def run(payload, runtime):
    request = payload["request"]
    os.environ["TRADINGAGENTS_CLI_RUNTIME_DIR"] = runtime
    model = create_llm_client(
        {"agy-cli": "agy_cli", "codex-cli": "codex_cli"}[payload.get("provider", "codex-cli")],
        payload["model"], cli_reasoning_effort=payload.get("reasoning"),
    ).get_llm()
    response_format = request.get("responseFormat")
    if response_format is not None:
        model = model.model_copy(update={"response_schema": _strict_schema(response_format["schema"])})
    elif request.get("toolChoice") != "none":
        model = model.bind_tools([
            {"type": "function", "function": {
                "name": spec["name"], "description": spec["description"], "parameters": spec["inputSchema"],
            }} for spec in request["tools"]
        ])
    result = model.invoke(translate(request))
    return {
        "text": result.content,
        "calls": [
            {"callId": call["id"], "name": call["name"], "args": call["args"]}
            for call in result.tool_calls
        ],
        "usage": result.usage_metadata,
    }


def cancelled(_signal, _frame):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, cancelled)
    try:
        with TemporaryDirectory(prefix="tradingagents-native-codex-") as runtime:
            result = run(json.load(sys.stdin), runtime)
    except KeyboardInterrupt:
        return 130
    except TimeoutError:
        result = {"error": "timeout"}
    except (ValueError, RuntimeError, FileNotFoundError, KeyError, TypeError):
        # Keep provider diagnostics, prompt and local filenames off stdout/stderr.
        result = {"error": "provider"}
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
