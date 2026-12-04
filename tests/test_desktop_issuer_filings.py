import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import Runnable

from desktop import issuer_filings as filings
from tradingagents.graph.conditional_logic import ConditionalLogic
from tradingagents.graph.propagation import Propagator
from tradingagents.graph.setup import GraphSetup


def test_filing_catalogue_enforces_publication_section_and_page_boundaries(tmp_path, monkeypatch):
    verified = []
    monkeypatch.setattr(filings, "verified_document", lambda source, *_a, **_kw: verified.append(source))
    assert filings.catalog("BID.VN", "2026-10-29", tmp_path) is None
    assert filings.catalog("VIC.VN", "2026-12-04", tmp_path) is None
    assert not verified
    assert len(filings.catalog("BID.VN", "2026-10-30", tmp_path)["filings"]) == 1

    evidence = filings.catalog("BID.VN", "2026-12-04", tmp_path)
    assert len(evidence["filings"]) == 2
    listing, reader = filings.tools_for(evidence, tmp_path)
    first = json.loads(listing.invoke({"symbol": "bid.vn", "limit": 1}))
    assert first["filings"][0]["form"] == "investor_presentation"
    second = json.loads(listing.invoke({"symbol": "BID", "limit": 1, "after": first["next_cursor"]}))
    accession = second["filings"][0]["accession"]
    assert accession == "bidv-2026-q3-consolidated" and second["next_cursor"] is None
    with pytest.raises(ValueError, match="same filters"):
        listing.invoke({"symbol": "BID", "form": "interim_consolidated", "after": first["next_cursor"]})
    args = {"symbol": "BID", "accession": accession, "section": "customer_loans"}
    with pytest.raises(ValueError, match="selected section"):
        reader.invoke({**args, "page": 3})
    with pytest.raises(ValueError, match="for BID.VN"):
        reader.invoke({**args, "symbol": "VIC"})
    no_text = json.loads(reader.invoke(args))
    assert no_text["source_url"].endswith("#page=21") and not no_text["text"]

    monkeypatch.setattr(filings, "_read_page", lambda *_a: ("ocr_vi", "x" * 5000))
    part = json.loads(reader.invoke(args))
    rest = json.loads(reader.invoke({**args, **part["next"]}))
    assert part["source_url"].endswith("#page=21")
    assert part["extraction_method"] == "ocr_vi"
    assert len(part["text"]) + len(rest["text"]) == 5000
    assert rest["next"] == {"page": 22, "offset": 0}


def test_original_fundamentals_graph_runs_both_filing_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(filings, "verified_document", lambda *_a, **_kw: None)
    monkeypatch.setattr(filings, "_read_page", lambda *_a: ("ocr_vi", "Credit quality on page 21"))
    evidence = filings.catalog("BID.VN", "2026-12-04", tmp_path)
    tools = filings.tools_for(evidence, tmp_path)

    class Analyst(Runnable):
        def bind_tools(self, offered, **kwargs):
            assert {"filings", "filing_section", "get_income_statement"} <= {tool.name for tool in offered}
            return self

        def invoke(self, input, config=None, **kwargs):
            results = [message for message in input.to_messages() if isinstance(message, ToolMessage)]
            if not results:
                tool_call = {"name": "filings", "args": {"symbol": "BID"}, "id": "list"}
            elif len(results) == 1:
                rows = json.loads(results[0].content)["filings"]
                tool_call = {"name": "filing_section", "args": {
                    "symbol": "BID", "accession": rows[1]["accession"], "section": "customer_loans",
                }, "id": "read"}
            else:
                section = json.loads(results[1].content)
                assert section["text"] == "Credit quality on page 21"
                return AIMessage(content=section["source_url"])
            return AIMessage(content="", tool_calls=[tool_call])

    setup = GraphSetup(Analyst(), Analyst(), ConditionalLogic(), 4)
    graph = setup.setup_graph(("fundamentals",), fundamentals_tools=tools).compile()
    analysts = dict(graph.get_subgraphs())
    result = analysts["Fundamentals Analyst"].invoke(
        Propagator().create_initial_state("BID.VN", "2026-12-04"),
    )
    assert result["fundamentals_report"].endswith("#page=21")
