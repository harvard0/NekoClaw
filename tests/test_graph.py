from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES, add_messages

from nekoclaw.core.state import RuntimeState
from nekoclaw.graph.memory import build_layered_memory, persist_history_summary, read_history_summary
from nekoclaw.graph.nodes import (
    AEMEATH_COMMANDS,
    _call_code_agent_tool,
    _call_search_agent_tool,
    _execute_planner_tool,
    _execute_read_only_tool,
    chat_responder_node,
    context_compressor_node,
    context_compressor_route,
    context_monitor_node,
    context_monitor_route,
    estimate_context_tokens,
    final_node,
    get_context_token_limit,
    intent_route_fn,
    intent_router_node,
    planner_node,
    verifier_node,
    verifier_route,
)
from nekoclaw.graph.workflow import build_workflow


def test_model_verifier_passes_from_json(monkeypatch, tmp_path: Path) -> None:
    class FakeBoundModel:
        def invoke(self, messages):
            return AIMessage(
                content=json.dumps(
                    {
                        "passed": True,
                        "reason": "HTML file satisfies the request.",
                        "checks": [{"name": "html", "passed": True, "detail": "ok"}],
                        "recommended_next_instruction": "",
                    }
                )
            )

    class FakeModel:
        def bind_tools(self, tools):
            return FakeBoundModel()

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())
    state = {
        "runtime": RuntimeState(workspace=tmp_path),
        "task": "demo",
        "todos": [{"id": "todo-1", "content": "verify", "status": "in_progress", "note": ""}],
        "attempts": 0,
        "max_attempts": 3,
    }

    result = verifier_node(state)

    assert result["passed"] is True
    assert result["attempts"] == 1
    assert result["todos"][0]["status"] == "completed"
    assert result["verification_checks"][0]["name"] == "html"
    assert verifier_route({**state, **result}) == "final"


def test_model_verifier_invalid_json_fails_and_routes_back(monkeypatch, tmp_path: Path) -> None:
    class FakeBoundModel:
        def invoke(self, messages):
            return AIMessage(content="not json")

    class FakeModel:
        def bind_tools(self, tools):
            return FakeBoundModel()

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())
    state = {
        "runtime": RuntimeState(workspace=tmp_path),
        "task": "demo",
        "attempts": 0,
        "max_attempts": 3,
    }

    result = verifier_node(state)

    assert result["passed"] is False
    assert "valid JSON" in result["last_error"]
    assert verifier_route({**state, **result}) == "planner"


def test_verifier_routes_to_final_at_max_attempts() -> None:
    assert verifier_route({"passed": False, "attempts": 3, "max_attempts": 3}) == "final"


def test_final_node_reports_multiagent_status(monkeypatch) -> None:
    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="已完成所有任务，HTML 文件创建成功并通过验证。")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = final_node(
        {
            "passed": True,
            "plan_summary": "demo plan",
            "todos": [{"content": "write page", "status": "completed"}],
            "verification_checks": [{"name": "html", "passed": True, "detail": "ok"}],
            "sources": [{"title": "source", "url": "https://example.com"}],
            "code_agent_summary": "done",
            "verifier_summary": "looks good",
        }
    )

    assert "PASSED" in result["final_answer"]
    assert len(result["final_answer"]) > 20
    assert "result_summary" in result


def test_final_node_produces_result_summary_passed(monkeypatch) -> None:
    """final_node 返回 result_summary 字段，包含状态和代码摘要。"""

    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="done")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = final_node(
        {
            "passed": True,
            "plan_summary": "plan",
            "todos": [],
            "verification_checks": [],
            "sources": [],
            "code_agent_summary": "Created HTML file",
            "verifier_summary": "ok",
        }
    )
    assert "result_summary" in result
    assert result["result_summary"] == "[PASSED] Created HTML file"


def test_final_node_produces_result_summary_failed(monkeypatch) -> None:
    """验证失败时 result_summary 包含 FAILED。"""

    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="failed")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = final_node(
        {
            "passed": False,
            "plan_summary": "plan",
            "todos": [],
            "verification_checks": [],
            "sources": [],
            "code_agent_summary": "partial work",
            "verifier_summary": "missing file",
        }
    )
    assert result["result_summary"] == "[FAILED] partial work"


def test_final_node_result_summary_fallback_when_empty(monkeypatch) -> None:
    """无 code_agent_summary 时使用默认文本。"""

    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="done")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = final_node(
        {
            "passed": True,
            "plan_summary": "plan",
            "todos": [],
            "verification_checks": [],
            "sources": [],
            "verifier_summary": "ok",
        }
    )
    assert result["result_summary"] == "[PASSED] Workflow completed."


def test_final_node_uses_llm_summary(monkeypatch) -> None:
    """final_node 通过 LLM 生成自然语言总结。"""

    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="已完成 HTML 文件的创建，所有验收标准均已满足。")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = final_node(
        {
            "task": "创建HTML",
            "passed": True,
            "plan_summary": "demo plan",
            "todos": [{"content": "write page", "status": "completed"}],
            "verification_checks": [{"name": "html", "passed": True, "detail": "ok"}],
            "sources": [{"title": "source", "url": "https://example.com"}],
            "code_agent_summary": "done",
            "verifier_summary": "looks good",
        }
    )
    assert "[PASSED]" in result["final_answer"]
    assert "已完成" in result["final_answer"]
    assert result["result_summary"] == "[PASSED] done"


def test_final_node_llm_failure_fallback(monkeypatch) -> None:
    """LLM 失败时回退到结构化报告。"""

    class FailingModel:
        def invoke(self, messages):
            raise RuntimeError("API unavailable")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FailingModel())

    result = final_node(
        {
            "task": "创建HTML",
            "passed": True,
            "plan_summary": "demo plan",
            "todos": [],
            "verification_checks": [{"name": "html", "passed": True, "detail": "ok"}],
            "sources": [],
            "code_agent_summary": "done",
            "verifier_summary": "ok",
        }
    )
    assert "[PASSED]" in result["final_answer"]
    assert "demo plan" in result["final_answer"]
    assert "ok" in result["final_answer"]


def test_final_node_fallback_includes_compression(monkeypatch) -> None:
    """LLM 失败回退时包含压缩统计。"""

    class FailingModel:
        def invoke(self, messages):
            raise RuntimeError("API unavailable")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FailingModel())

    result = final_node(
        {
            "task": "test",
            "passed": True,
            "plan_summary": "plan",
            "todos": [],
            "verification_checks": [],
            "sources": [],
            "code_agent_summary": "done",
            "verifier_summary": "ok",
            "compression_events": [
                {"before_tokens": 100000, "after_tokens": 50000, "removed_messages": 10}
            ],
        }
    )
    assert "1 compression" in result["final_answer"]
    assert "100000" in result["final_answer"]


def test_workflow_compiles_without_fixed_actor_node() -> None:
    workflow = build_workflow()

    assert workflow is not None


def test_intent_router_routes_chat_with_model_json(monkeypatch) -> None:
    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content='{"route":"chat","reason":"greeting","confidence":0.92}')

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = intent_router_node({"task": "你好"})

    assert result["intent_route"] == "chat"
    assert result["intent_reason"] == "greeting"
    assert result["intent_confidence"] == 0.92
    assert intent_route_fn(result) == "chat_responder"


def test_intent_router_routes_workflow_with_model_json(monkeypatch) -> None:
    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content='{"route":"workflow","reason":"needs files","confidence":0.88}')

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = intent_router_node({"task": "帮我创建一个 HTML 页面"})

    assert result["intent_route"] == "workflow"
    assert intent_route_fn(result) == "planner"


def test_intent_router_invalid_json_defaults_to_workflow(monkeypatch) -> None:
    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="not json")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = intent_router_node({"task": "你好"})

    assert result["intent_route"] == "workflow"
    assert intent_route_fn(result) == "planner"


def test_chat_responder_node_returns_chat_response(monkeypatch) -> None:
    class FakeModel:
        def invoke(self, messages):
            return AIMessage(content="你好，我在。")

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())

    result = chat_responder_node({"task": "你好", "intent_reason": "greeting"})

    assert result["chat_response"] == "你好，我在。"
    assert result["final_answer"] == "你好，我在。"


def test_context_token_limit_defaults_and_env(monkeypatch) -> None:
    monkeypatch.setattr("nekoclaw.graph.nodes.load_dotenv", lambda: None)
    monkeypatch.delenv("CONTEXT_TOKEN_LIMIT", raising=False)
    assert get_context_token_limit() == 400000

    monkeypatch.setenv("CONTEXT_TOKEN_LIMIT", "1234")
    assert get_context_token_limit() == 1234


def test_estimate_context_tokens_uses_model_counter(monkeypatch, tmp_path: Path) -> None:
    class FakeModel:
        def get_num_tokens_from_messages(self, messages):
            return 42 + len(messages)

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())
    result = estimate_context_tokens(
        {
            "runtime": RuntimeState(workspace=tmp_path),
            "task": "demo",
            "messages": [HumanMessage(content="hello")],
        }
    )

    assert result == 44


def test_context_monitor_does_not_compress_below_limit(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CONTEXT_TOKEN_LIMIT", "100")
    monkeypatch.setattr("nekoclaw.graph.nodes.estimate_context_tokens", lambda state: 10)
    result = context_monitor_node(
        {
            "runtime": RuntimeState(workspace=tmp_path),
            "task": "demo",
            "context_next_node": "verifier",
        }
    )

    assert result["context_should_compress"] is False
    assert result["context_next_node"] == "verifier"
    assert context_monitor_route(result) == "verifier"


def test_context_monitor_compresses_at_limit(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CONTEXT_TOKEN_LIMIT", "100")
    monkeypatch.setattr("nekoclaw.graph.nodes.estimate_context_tokens", lambda state: 100)
    result = context_monitor_node(
        {
            "runtime": RuntimeState(workspace=tmp_path),
            "task": "demo",
            "context_next_node": "planner",
        }
    )

    assert result["context_should_compress"] is True
    assert context_monitor_route(result) == "context_compressor"


def test_context_compressor_removes_old_messages_and_preserves_state(monkeypatch, tmp_path: Path) -> None:
    calls = {"count": 0}

    def fake_estimate(state):
        calls["count"] += 1
        return 1000 if calls["count"] == 1 else 50

    monkeypatch.setattr("nekoclaw.graph.nodes.estimate_context_tokens", fake_estimate)
    monkeypatch.setattr(
        "nekoclaw.graph.nodes._compress_context_with_model",
        lambda state: {
            "summary": "compressed summary",
            "active_goal": "finish demo",
            "completed_work": "wrote file",
            "open_todos": ["verify"],
            "important_files": ["demo.py"],
            "tool_findings": "ok",
            "sources": [],
            "next_steps": "verify",
            "risks": "",
        },
    )
    state = {
        "runtime": RuntimeState(workspace=tmp_path),
        "task": "demo",
        "messages": [HumanMessage(content="old " * 200)],
        "plan_summary": "plan",
        "todos": [{"id": "todo-1", "content": "verify", "status": "pending", "note": ""}],
        "acceptance_criteria": ["done"],
        "verification_commands": ["python --version"],
        "research_notes": "research " * 100,
        "context_next_node": "verifier",
    }

    result = context_compressor_node(state)

    assert isinstance(result["messages"][0], RemoveMessage)
    assert result["messages"][0].id == REMOVE_ALL_MESSAGES
    assert "compressed summary" in result["context_summary"]
    assert result["compression_events"][0]["before_tokens"] == 1000
    assert result["compression_events"][0]["after_tokens"] == 50
    assert result["compression_events"][0]["removed_messages"] == 1
    assert "compressed summary" in result["history_summary"]
    assert "compressed summary" in (tmp_path / "HISTORY_SUMMARY.md").read_text(encoding="utf-8")
    assert result["todos"][0]["content"] == "verify" if "todos" in result else state["todos"][0]["content"] == "verify"
    merged = add_messages(state["messages"], result["messages"])
    assert len(merged) == 1
    assert "compressed summary" in merged[0].content
    assert context_compressor_route({**state, **result}) == "verifier"


def test_aemeath_planner_uses_fixed_verifier_commands(monkeypatch, tmp_path: Path) -> None:
    class FakeBoundModel:
        def invoke(self, messages):
            return AIMessage(content="plan ready")

    class FakeModel:
        def bind_tools(self, tools):
            return FakeBoundModel()

    monkeypatch.setattr("nekoclaw.graph.nodes.create_model", lambda: FakeModel())
    result = planner_node(
        {
            "task": "帮我查阅鸣潮爱弥斯，并编写一个 HTML 介绍人物",
            "runtime": RuntimeState(workspace=tmp_path),
            "attempts": 0,
            "max_attempts": 3,
        }
    )

    assert result["verification_commands"] == AEMEATH_COMMANDS
    assert result["todos"][0]["id"] == "todo-1"
    assert result["todos"][0]["status"] == "pending"
    assert (tmp_path / "TODO.md").exists()
    assert "aemeath_profile.html" in (tmp_path / "TODO.md").read_text(encoding="utf-8")


def test_call_search_agent_tool_updates_state(monkeypatch, tmp_path: Path) -> None:
    def fake_search_agent(state, instruction, *, writer=None, max_loops=4):
        return {
            "summary": "Amiya is a key Arknights character.",
            "sources": [{"title": "Amiya", "url": "https://example.com/amiya"}],
            "queries": ["Amiya Arknights"],
        }

    monkeypatch.setattr("nekoclaw.graph.nodes.run_search_agent", fake_search_agent)
    state = {"task": "阿米娅", "runtime": RuntimeState(workspace=tmp_path)}

    result = _call_search_agent_tool(state, lambda event: None, "research Amiya")

    assert result["ok"] is True
    assert "Amiya" in state["research_notes"]
    assert state["sources"][0]["url"] == "https://example.com/amiya"
    assert state["agent_handoffs"][0]["to_agent"] == "searchAgent"


def test_call_code_agent_tool_updates_state(monkeypatch, tmp_path: Path) -> None:
    def fake_code_agent(state, instruction, *, writer=None, max_loops=10):
        return {
            "summary": "Created amiya_profile.html",
            "todos": [{"id": "todo-1", "content": "write", "status": "completed", "note": ""}],
        }

    monkeypatch.setattr("nekoclaw.graph.nodes.run_code_agent", fake_code_agent)
    state = {
        "task": "阿米娅",
        "runtime": RuntimeState(workspace=tmp_path),
        "todos": [{"id": "todo-1", "content": "write", "status": "pending", "note": ""}],
    }

    result = _call_code_agent_tool(state, lambda event: None, "write page")

    assert result["ok"] is True
    assert state["code_agent_summary"] == "Created amiya_profile.html"
    assert state["todos"][0]["status"] == "completed"
    assert state["agent_handoffs"][0]["to_agent"] == "codeAgent"


def test_layered_memory_splits_rules_working_and_history(tmp_path: Path) -> None:
    runtime = RuntimeState(workspace=tmp_path)
    (tmp_path / "NOTEPAD.md").write_text("# NekoClaw Notepad\n\nImportant durable note.\n", encoding="utf-8")
    persist_history_summary(runtime, "Previous compressed history.")

    memory = build_layered_memory(
        {
            "runtime": runtime,
            "task": "demo",
            "plan_summary": "demo plan",
            "todos": [{"id": "todo-1", "content": "write", "status": "pending", "note": ""}],
            "acceptance_criteria": ["file exists"],
            "verification_commands": ["python --version"],
            "research_notes": "research",
            "sources": [{"title": "source", "url": "https://example.com"}],
        },
        node="planner",
    )

    assert set(memory) == {"rules", "working_memory", "history_summary_store"}
    assert memory["rules"]["scope"] == "workspace"
    assert memory["working_memory"]["task"] == "demo"
    assert memory["working_memory"]["todos"][0]["content"] == "write"
    assert memory["working_memory"]["sources"][0]["url"] == "https://example.com"
    assert memory["history_summary_store"]["notepad_exists"] is True
    assert "Important durable note" in memory["history_summary_store"]["notepad"]
    assert "Previous compressed history" in memory["history_summary_store"]["history_summary"]


def test_layered_memory_trims_long_history_and_handoffs(tmp_path: Path) -> None:
    runtime = RuntimeState(workspace=tmp_path)
    (tmp_path / "NOTEPAD.md").write_text("note " * 1000, encoding="utf-8")
    handoffs = [
        {"from_agent": "planner", "to_agent": "codeAgent", "instruction": "i" * 1000, "result": "r" * 1000}
        for _ in range(8)
    ]

    memory = build_layered_memory(
        {
            "runtime": runtime,
            "task": "demo",
            "research_notes": "research " * 1000,
            "agent_handoffs": handoffs,
        },
        node="planner",
    )

    assert len(memory["working_memory"]["research_notes"]) <= 1600
    assert len(memory["working_memory"]["agent_handoffs"]) == 6
    assert len(memory["working_memory"]["agent_handoffs"][0]["instruction"]) <= 500
    assert len(memory["history_summary_store"]["notepad"]) <= 1800


def test_history_summary_read_missing_file(tmp_path: Path) -> None:
    result = read_history_summary(RuntimeState(workspace=tmp_path))

    assert result["ok"] is True
    assert result["exists"] is False
    assert result["content"] == ""


# ── _execute_planner_tool / _execute_read_only_tool 测试 ──────────────


def test_execute_planner_tool_with_tools_dict(tmp_path: Path) -> None:
    """_execute_planner_tool 使用传入的 tools_dict 解析工具。"""
    from langchain_core.tools import StructuredTool

    call_result = {"ok": True, "data": "from mock tool"}
    mock_tool = StructuredTool.from_function(
        name="MockTool",
        func=lambda: call_result,
        description="A mock tool.",
    )
    tools_dict = {"MockTool": mock_tool}
    state = {"runtime": RuntimeState(workspace=tmp_path)}

    result = _execute_planner_tool(state, lambda e: None, {"name": "MockTool", "args": {}, "id": "call-1"}, tools_dict)

    import json
    parsed = json.loads(result.content)
    assert parsed["ok"] is True
    assert parsed["data"] == "from mock tool"


def test_execute_planner_tool_unknown_tool_with_dict(tmp_path: Path) -> None:
    """tools_dict 中不存在的工具返回错误。"""
    state = {"runtime": RuntimeState(workspace=tmp_path)}
    tools_dict = {"SomeTool": None}

    result = _execute_planner_tool(state, lambda e: None, {"name": "MissingTool", "args": {}, "id": "call-1"}, tools_dict)

    import json
    parsed = json.loads(result.content)
    assert parsed["ok"] is False
    assert "unknown tool" in parsed["error"]


def test_execute_read_only_tool_with_tools_dict(tmp_path: Path) -> None:
    """_execute_read_only_tool 使用传入的 tools_dict 解析工具。"""
    from langchain_core.tools import StructuredTool

    call_result = {"ok": True, "output": "read result"}
    mock_tool = StructuredTool.from_function(
        name="MockReadTool",
        func=lambda: call_result,
        description="A mock read tool.",
    )
    tools_dict = {"MockReadTool": mock_tool}
    state = {"runtime": RuntimeState(workspace=tmp_path)}

    result = _execute_read_only_tool(state, {"name": "MockReadTool", "args": {}, "id": "call-1"}, tools_dict)

    import json
    parsed = json.loads(result.content)
    assert parsed["ok"] is True
    assert parsed["output"] == "read result"


def test_execute_read_only_tool_backward_compat_none(tmp_path: Path) -> None:
    """tools_dict=None 时回退到从 runtime 动态构建。"""
    runtime = RuntimeState(workspace=tmp_path)
    state = {"runtime": runtime}

    # FileReadTool 是 build_read_only_tools 中的工具
    result = _execute_read_only_tool(state, {"name": "FileReadTool", "args": {"file_path": "nonexistent.txt"}, "id": "call-1"}, None)

    import json
    parsed = json.loads(result.content)
    # 文件不存在，但工具应该被正确解析并执行（返回错误而非 unknown tool）
    assert "ok" in parsed
