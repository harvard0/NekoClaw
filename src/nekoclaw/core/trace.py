"""
NekoClaw 追踪记录模块

本模块提供 Agent 工作流运行时的全链路追踪能力，记录每个事件、节点访问、工具调用等信息，
并生成结构化的 trace 文件（JSONL events、JSON summary、Markdown timeline），
用于调试、性能分析和运行回溯。

主要组件：
- TraceRecorder: 核心追踪记录器，负责收集和持久化运行时事件
- 辅助函数: JSON 序列化安全处理、payload 压缩、timeline 格式化等

文件输出结构：
    <workspace>/.nekoclaw/traces/<trace_id>/
        ├── events.jsonl    # 逐行记录的事件流
        ├── summary.json    # 汇总统计信息
        └── timeline.md     # 可读的时间线文档
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.messages import BaseMessage, message_to_dict


# ── 模块级常量 ──────────────────────────────────────────────────────────────

# 允许的 trace 模式集合，"on" 启用追踪，"off" 禁用追踪
VALID_TRACE_MODES = {"on", "off"}

# 追踪文件根目录（相对于 workspace）
TRACE_ROOT = Path(".nekoclaw") / "traces"

# 事件流文件名，每行一个 JSON 对象
EVENTS_FILE = "events.jsonl"

# 汇总统计文件名
SUMMARY_FILE = "summary.json"

# 可读时间线文件名（Markdown 格式）
TIMELINE_FILE = "timeline.md"

# payload 中文本字段的最大字符数，超出部分将被截断
MAX_PAYLOAD_TEXT = 1200

# timeline 头部保留的最大条目数（即最早的一批事件）
TIMELINE_HEAD_ITEMS = 40

# timeline 尾部保留的最大条目数（即最近的一批事件）
TIMELINE_TAIL_ITEMS = 80


def normalize_trace_mode(mode: str | None) -> str:
    """将用户输入的 trace 模式标准化为合法值。

    对输入进行 strip + lower 处理后，判断是否在 VALID_TRACE_MODES 中，
    不合法时回退到默认值 "on"。

    Args:
        mode: 用户指定的 trace 模式，可以为 None、空字符串或任意字符串。

    Returns:
        标准化后的 trace 模式，只可能是 "on" 或 "off"。

    Examples:
        >>> normalize_trace_mode("ON")
        'on'
        >>> normalize_trace_mode(None)
        'on'
        >>> normalize_trace_mode("verbose")
        'on'
    """
    normalized = (mode or "on").strip().lower()
    return normalized if normalized in VALID_TRACE_MODES else "on"


class TraceRecorder:
    """运行时追踪记录器。

    负责在整个 Agent 工作流执行过程中收集事件，维护统计数据（节点访问次数、
    工具调用次数、失败次数等），并在运行结束时生成 trace 文件。

    追踪数据采用"头尾双缓冲"策略管理 timeline：先填满头部缓冲区（TIMELINE_HEAD_ITEMS），
    超出后写入尾部缓冲区（TIMELINE_TAIL_ITEMS），尾部满时丢弃最旧条目并计数。
    这样可以同时保留运行初期和最近阶段的事件，中间部分被省略。

    Attributes:
        runtime: 运行时状态对象，包含 workspace、trace_mode 等配置。
        workspace: 工作目录路径。
        mode: 当前追踪模式，"on" 或 "off"。
        trace_id: 本次追踪的唯一标识符。
        task: 当前任务描述。
        root: 本次追踪文件的输出目录。
        started_at: 追踪开始的高精度时间戳（perf_counter）。
        started_at_iso: 追踪开始的 ISO 8601 格式时间。
        sequence: 事件序号计数器，每记录一个事件自动递增。
        errors: 追踪过程中捕获的错误信息列表。
        status: 当前运行状态（running / finished / interrupted）。
        node_visits: 图节点访问次数映射表。
        tool_calls: 工具调用总次数。
        failed_tool_calls: 失败的工具调用次数。
        approval_count: 需要审批的事件次数。
        checkpoint_count: 检查点保存次数。
        handoff_count: 节点间移交次数。
        final_status: 最终状态（passed / failed / 空字符串）。
        timeline_head: timeline 头部缓冲区。
        timeline_tail: timeline 尾部缓冲区。
        timeline_omitted: 被省略的 timeline 条目数。
    """

    def __init__(self, runtime: Any, task: str = "") -> None:
        """初始化追踪记录器。

        从 runtime 对象中读取 workspace 和 trace_mode 配置，如果追踪处于启用状态，
        则在文件系统中创建追踪输出目录，并将 trace_id 回写到 runtime 对象上。

        Args:
            runtime: 运行时状态对象，需提供 workspace（Path）和可选的 trace_mode（str）、
                     trace_id（str）属性。
            task: 当前任务的文本描述，用于在 trace 中标识本次运行。
        """
        self.runtime = runtime
        self.workspace = runtime.workspace
        # 从 runtime 读取 trace_mode，未设置时默认 "on"
        self.mode = normalize_trace_mode(getattr(runtime, "trace_mode", "on"))
        # 复用已有的 trace_id（如恢复场景），否则生成新的
        self.trace_id = getattr(runtime, "trace_id", None) or _new_trace_id()
        self.task = task
        # 追踪输出目录: <workspace>/.nekoclaw/traces/<trace_id>/
        self.root = self.workspace / TRACE_ROOT / self.trace_id
        # 使用 perf_counter 计算精确耗时（不受系统时钟调整影响）
        self.started_at = time.perf_counter()
        self.started_at_iso = utc_now()
        self.sequence = 0
        self.errors: list[str] = []
        self.status = "running"
        self.node_visits: dict[str, int] = {}
        self.tool_calls = 0
        self.failed_tool_calls = 0
        self.approval_count = 0
        self.checkpoint_count = 0
        self.handoff_count = 0
        self.final_status = ""
        # timeline 双缓冲：头部保存最早的事件，尾部保存最近的事件
        self.timeline_head: list[str] = []
        self.timeline_tail: list[str] = []
        self.timeline_omitted = 0
        # 仅在追踪启用时创建目录并回写 trace_id
        if self.enabled:
            setattr(runtime, "trace_id", self.trace_id)
            self.root.mkdir(parents=True, exist_ok=True)

    @property
    def enabled(self) -> bool:
        """判断追踪是否处于启用状态。

        Returns:
            当 mode 不为 "off" 时返回 True，否则返回 False。
        """
        return self.mode != "off"

    def start(self, inputs: dict[str, Any], *, resumed: bool = False, resume_event: dict[str, Any] | None = None) -> None:
        """记录工作流启动事件。

        在工作流开始执行时调用，记录任务信息、工作目录、是否恢复运行等初始状态。

        Args:
            inputs: 工作流的初始输入状态字典，包含 task、max_attempts 等字段。
            resumed: 是否从检查点恢复运行。
            resume_event: 恢复运行时的检查点事件，无恢复时为 None。
        """
        if not self.enabled:
            return
        self.record(
            "run_start",
            {
                "task": inputs.get("task", self.task),
                "workspace": str(self.workspace),
                "resumed": resumed,
                "resume": resume_event or {},
                "max_attempts": inputs.get("max_attempts"),
                "checkpoint_mode": getattr(self.runtime, "checkpoint_mode", ""),
            },
        )

    def record_custom_event(self, event: dict[str, Any]) -> None:
        """记录自定义事件（工具调用、检查点、handoff 等）。

        根据事件类型更新相应的统计数据，并将事件写入事件流。
        同时将payload中的node、name、event_type字段单独抽离记录。
        支持的事件类型：
        - tool_call: 工具调用请求
        - tool_result: 工具执行结果（统计失败和需要审批的情况）
        - handoff: 节点间的任务移交
        - checkpoint_saved: 检查点保存
        - checkpoint_resumed: 从检查点恢复

        Args:
            event: 自定义事件字典，需包含 "type" 字段标识事件类型。
        """
        if not self.enabled:
            return
        event_type = str(event.get("type", "custom_event"))
        # 根据事件类型更新对应的统计计数器
        if event_type == "tool_call":
            self.tool_calls += 1
        elif event_type == "tool_result":
            result = event.get("result")
            if isinstance(result, dict):
                if result.get("ok") is False:
                    self.failed_tool_calls += 1
                if result.get("requires_approval"):
                    self.approval_count += 1
        elif event_type == "handoff":
            self.handoff_count += 1
        elif event_type == "checkpoint_saved":
            self.checkpoint_count += 1
        elif event_type == "checkpoint_resumed":
            # 恢复事件记录到 timeline，便于追踪恢复过程
            self._timeline(f"resume {event.get('mode', '')} fallback={event.get('fallback', False)}")

        # 以 "custom:<type>" 格式写入事件流，便于后续按类型过滤
        self.record(
            f"custom:{event_type}",
            {
                "event_type": event_type,
                "node": event.get("node") or event.get("from") or "",
                "name": event.get("name") or "",
                "payload": compact_payload(event),
            },
        )

    def record_graph_update(self, event: dict[str, Any]) -> None:
        """记录图节点更新事件。

        当工作流的 LangGraph 图产生状态更新时调用，记录涉及的节点名称并更新节点访问计数。
        如果更新包含 "final" 节点，还会从 final_answer 中提取最终状态（passed / failed）。

        Args:
            event: 图更新事件字典，key 为节点名称，value 为该节点的状态更新。
        """
        if not self.enabled:
            return
        # event 的 key 即为本次更新涉及的图节点名称
        nodes = list(event.keys()) if isinstance(event, dict) else []
        for node in nodes:
            self.node_visits[node] = self.node_visits.get(node, 0) + 1
            # "final" 节点的 final_answer 字段包含 PASSED 标记表示任务通过
            if node == "final":
                update = event.get(node)
                if isinstance(update, dict):
                    self.final_status = "passed" if "PASSED" in str(update.get("final_answer", "")) else "failed"
        self.record(
            "graph_update",
            {
                "nodes": nodes,
                "payload": compact_payload(event),
            },
        )

    def end(self, *, status: str, latest_node: str = "", final_state: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """结束追踪并生成汇总文件。

        记录 run_end 事件后调用 write_summary() 将汇总信息写入磁盘。

        Args:
            status: 运行结束状态，通常为 "finished" 或 "interrupted"。
            latest_node: 最后执行的图节点名称。
            final_state: 工作流结束时的最终状态快照，包含 attempts、passed 等信息。

        Returns:
            追踪汇总事件字典（包含 type="trace_summary"），追踪未启用时返回 None。
        """
        if not self.enabled:
            return None
        self.status = status
        payload = {
            "status": status,
            "latest_node": latest_node,
            "attempts": (final_state or {}).get("attempts"),
            "passed": (final_state or {}).get("passed"),
            "final_status": self.final_status,
        }
        self.record("run_end", payload)
        return self.write_summary()

    def record(self, event_type: str, payload: dict[str, Any]) -> None:
        """底层事件记录方法。

        为事件分配序号和时间戳后，以 JSONL 格式追加写入 events.jsonl 文件，
        同时将格式化后的摘要添加到 timeline 缓冲区。任何写入异常会被捕获并记录到
        self.errors 中，不会中断工作流执行。

        Args:
            event_type: 事件类型标识符，如 "run_start"、"graph_update"、"custom:tool_call" 等。
            payload: 事件的数据负载，会被 compact_payload 压缩后存储。
        """
        if not self.enabled:
            return
        try:
            self.sequence += 1
            line = {
                "seq": self.sequence,
                "timestamp": utc_now(),
                "elapsed_ms": self.elapsed_ms(),
                "type": event_type,
                "payload": compact_payload(payload),
            }
            # 以追加模式写入 JSONL，每行一个完整的 JSON 对象
            with (self.root / EVENTS_FILE).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
            # 同步更新 timeline 缓冲区
            self._timeline(format_timeline_line(line))
        except Exception as exc:
            # 追踪写入失败不应影响主流程，仅记录错误
            self.errors.append(f"{type(exc).__name__}: {exc}")

    def write_summary(self) -> dict[str, Any] | None:
        """将追踪汇总信息写入磁盘文件。

        生成 summary.json（结构化汇总）和 timeline.md（可读时间线）两个文件。
        写入采用先写临时文件再原子替换的策略，避免写入过程中断导致文件损坏。

        Returns:
            追踪汇总事件字典，追踪未启用时返回 None。
        """
        if not self.enabled:
            return None
        summary = self.summary_payload()
        try:
            # 原子写入 summary.json
            write_json(self.root / SUMMARY_FILE, summary)
            # 生成可读的 Markdown 时间线文件
            (self.root / TIMELINE_FILE).write_text(build_timeline_markdown(summary, self.timeline_items()), encoding="utf-8")
        except Exception as exc:
            self.errors.append(f"{type(exc).__name__}: {exc}")
            # 写入失败时重新生成 payload（可能包含新捕获的错误信息）
            summary = self.summary_payload()
        return trace_summary_event(summary)

    def summary_payload(self) -> dict[str, Any]:
        """构建追踪汇总数据字典。

        汇总所有统计数据，包括文件路径、耗时、节点访问分布、工具调用统计等。

        Returns:
            包含所有追踪汇总信息的字典。
        """
        return {
            "trace_id": self.trace_id,
            "status": self.status,
            "workspace": str(self.workspace),
            "trace_dir": str(self.root),
            "events_file": str(self.root / EVENTS_FILE),
            "summary_file": str(self.root / SUMMARY_FILE),
            "timeline_file": str(self.root / TIMELINE_FILE),
            "started_at": self.started_at_iso,
            "ended_at": utc_now(),
            "duration_ms": self.elapsed_ms(),
            "event_count": self.sequence,
            # 按节点名称排序，便于阅读
            "node_visits": dict(sorted(self.node_visits.items())),
            "tool_calls": self.tool_calls,
            "failed_tool_calls": self.failed_tool_calls,
            "approval_count": self.approval_count,
            "checkpoint_count": self.checkpoint_count,
            "handoff_count": self.handoff_count,
            "final_status": self.final_status,
            "errors": list(self.errors),
            "timeline_omitted": self.timeline_omitted,
        }

    def elapsed_ms(self) -> int:
        """计算从追踪开始到当前时刻的毫秒数。

        使用 time.perf_counter() 实现高精度计时，不受系统时钟调整影响。

        Returns:
            已经过的毫秒数（四舍五入到整数）。
        """
        return round((time.perf_counter() - self.started_at) * 1000)

    def _timeline(self, text: str) -> None:
        """向 timeline 缓冲区追加一条记录。

        采用头尾双缓冲策略：
        1. 头部缓冲区未满时，写入头部
        2. 头部已满时，写入尾部
        3. 尾部也满时，丢弃尾部最旧的一条并递增省略计数

        这样可以同时保留运行初始阶段和最近阶段的事件记录。

        Args:
            text: 格式化后的 timeline 文本行。
        """
        if len(self.timeline_head) < TIMELINE_HEAD_ITEMS:
            self.timeline_head.append(text)
            return
        # 头部已满，写入尾部缓冲区
        if len(self.timeline_tail) >= TIMELINE_TAIL_ITEMS:
            # 尾部也满了，丢弃最旧的条目
            self.timeline_tail.pop(0)
            self.timeline_omitted += 1
        self.timeline_tail.append(text)

    def timeline_items(self) -> list[str]:
        """获取完整的 timeline 条目列表。

        将头部和尾部缓冲区合并，如果中间有省略条目则插入省略提示。

        Returns:
            timeline 文本行列表。
        """
        if self.timeline_omitted <= 0:
            return self.timeline_head + self.timeline_tail
        # 在头尾之间插入省略提示
        return self.timeline_head + [f"... omitted {self.timeline_omitted} event(s) ..."] + self.timeline_tail


def trace_summary_event(summary: dict[str, Any]) -> dict[str, Any]:
    """将追踪汇总数据包装为事件格式。

    在汇总字典基础上添加 "type": "trace_summary" 字段，使其可以作为
    标准的自定义事件通过事件流 yield 给调用方。

    Args:
        summary: 追踪汇总数据字典。

    Returns:
        包含 type 字段的追踪汇总事件字典。
    """
    return {
        "type": "trace_summary",
        **summary,
    }


def compact_payload(value: Any, *, limit: int = MAX_PAYLOAD_TEXT) -> Any:
    """压缩事件 payload，确保序列化安全且不超过大小限制。

    先通过 json_safe 将不可序列化的对象（如 LangChain Message、Path、dataclass）
    转换为 JSON 安全格式，再通过 _trim_nested 递归截断过长的文本字段。

    Args:
        value: 待压缩的任意类型数据。
        limit: 文本字段的最大字符数，默认 MAX_PAYLOAD_TEXT（1200）。

    Returns:
        压缩后的 JSON 安全数据。
    """
    safe = json_safe(value)
    return _trim_nested(safe, limit=limit)


def json_safe(value: Any) -> Any:
    """将任意类型的值转换为 JSON 序列化安全的格式。

    递归处理嵌套结构，按优先级进行以下转换：
    - LangChain BaseMessage → 通过 message_to_dict 转换
    - Path → 字符串
    - dataclass 实例 → 转为 dict 后递归处理
    - dict/list/tuple/set → 递归处理每个元素
    - 基本类型（str/int/float/bool/None）→ 直接返回
    - 其他类型 → 尝试 json.dumps 验证，失败则使用 repr()

    Args:
        value: 待转换的任意类型数据。

    Returns:
        JSON 序列化安全的数据。
    """
    # LangChain 消息对象需要特殊转换
    if isinstance(value, BaseMessage):
        return message_to_dict(value)
    # Path 对象转为字符串
    if isinstance(value, Path):
        return str(value)
    # dataclass 实例先转为 dict
    if is_dataclass(value) and not isinstance(value, type):
        return json_safe(asdict(value))
    # 字典：递归处理每个 value
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    # 列表/元组/集合：统一转为列表并递归处理
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    # JSON 基本类型直接返回
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    # 其他类型：尝试序列化验证，失败则回退到 repr
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)


def format_timeline_line(line: dict[str, Any]) -> str:
    """将事件行格式化为可读的 timeline 文本。

    根据事件类型生成不同格式的摘要：
    - graph_update: "123ms graph_update nodes=node_a, node_b"
    - custom:*: "456ms tool_call node_name tool_name"
    - 其他: "789ms event_type"

    Args:
        line: 包含 seq、timestamp、elapsed_ms、type、payload 的事件行字典。

    Returns:
        格式化后的单行 timeline 文本。
    """
    event_type = str(line.get("type", "event"))
    payload = line.get("payload") if isinstance(line.get("payload"), dict) else {}
    if event_type == "graph_update":
        nodes = ", ".join(payload.get("nodes", []))
        return f"{line.get('elapsed_ms')}ms graph_update nodes={nodes}"
    if event_type.startswith("custom:"):
        event_name = payload.get("event_type", event_type.removeprefix("custom:"))
        node = payload.get("node", "")
        name = payload.get("name", "")
        suffix = " ".join(part for part in [str(node), str(name)] if part)
        return f"{line.get('elapsed_ms')}ms {event_name} {suffix}".rstrip()
    return f"{line.get('elapsed_ms')}ms {event_type}"


def build_timeline_markdown(summary: dict[str, Any], timeline: list[str]) -> str:
    """构建可读的 Markdown 格式时间线文档。

    包含三个部分：
    1. 头部元信息（trace_id、status、duration、workspace、events 数）
    2. 汇总统计（节点分布、工具调用、审批、检查点等）
    3. 时间线事件列表

    Args:
        summary: 追踪汇总数据字典。
        timeline: 格式化后的 timeline 文本行列表。

    Returns:
        完整的 Markdown 格式时间线文档字符串。
    """
    lines = [
        "# NekoClaw Trace Timeline",
        "",
        f"- trace_id: {summary.get('trace_id', '')}",
        f"- status: {summary.get('status', '')}",
        f"- duration_ms: {summary.get('duration_ms', 0)}",
        f"- workspace: {summary.get('workspace', '')}",
        f"- events: {summary.get('event_count', 0)}",
        "",
        "## Summary",
        "",
        f"- nodes: {summary.get('node_visits', {})}",
        f"- tool_calls: {summary.get('tool_calls', 0)}",
        f"- failed_tool_calls: {summary.get('failed_tool_calls', 0)}",
        f"- approvals: {summary.get('approval_count', 0)}",
        f"- checkpoints: {summary.get('checkpoint_count', 0)}",
        f"- final_status: {summary.get('final_status', '')}",
        "",
        "## Timeline",
        "",
    ]
    lines.extend(f"- {item}" for item in timeline)
    if not timeline:
        lines.append("- (none)")
    return "\n".join(lines).rstrip() + "\n"


def write_json(path: Path, payload: dict[str, Any]) -> None:
    """安全地将 JSON 数据写入文件。

    采用"先写临时文件再原子替换"的策略，避免写入过程中断导致目标文件损坏。
    临时文件与目标文件在同一目录下，后缀为 ".tmp"。

    Args:
        path: 目标文件路径。
        payload: 待写入的 JSON 数据字典。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先写入临时文件
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    # 原子替换目标文件（在同一文件系统上是原子操作）
    tmp.replace(path)


def normalize_trace_path(path: Path) -> Path:
    """将追踪路径标准化为绝对路径。

    Args:
        path: 原始路径。

    Returns:
        解析后的绝对路径。
    """
    return path.resolve()


def utc_now() -> str:
    """获取当前 UTC 时间的 ISO 8601 格式字符串。

    Returns:
        如 "2024-01-15T12:30:45.123456+00:00" 格式的时间字符串。
    """
    return datetime.now(timezone.utc).isoformat()


def _trim_nested(value: Any, *, limit: int) -> Any:
    """递归截断嵌套数据结构中的过长文本字段。

    处理规则：
    - 字符串：超过 limit 时截断并添加 "..." 后缀
    - 字典：递归处理每个 value
    - 列表：最多保留前 80 个元素，递归处理每个元素
    - 其他类型：原样返回

    Args:
        value: 待处理的数据。
        limit: 文本字段的最大字符数。

    Returns:
        截断后的数据。
    """
    if isinstance(value, str):
        return value if len(value) <= limit else value[: limit - 3] + "..."
    if isinstance(value, dict):
        return {key: _trim_nested(item, limit=limit) for key, item in value.items()}
    if isinstance(value, list):
        # 列表最多保留 80 个元素，避免超长列表导致文件过大
        return [_trim_nested(item, limit=limit) for item in value[:80]]
    return value


def _new_trace_id() -> str:
    """生成新的追踪 ID。

    格式为 "trace-YYYYMMDD-HHMMSS-<6位随机hex>"，保证时间有序且全局唯一。

    Returns:
        新生成的追踪 ID 字符串。
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"trace-{stamp}-{uuid4().hex[:6]}"
