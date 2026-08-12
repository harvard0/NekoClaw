# Code Review: TUI 事件展示优化 + Final LLM 总结

**日期**: 2026-07-31
**范围**: TUI 事件流展示系统、Final 节点 LLM 总结、测试覆盖
**变更量**: 9 files, +699 / -59 lines

---

## 变更概述

### 1. Final 节点 LLM 总结（`graph/nodes.py` + `prompts/stage4.py`）

**Before**: `final_node` 机械拼接状态字段生成结构化报告，无 LLM 调用。
**After**: `final_node` 调用 LLM（`FINAL_SUMMARY_PROMPT`）生成自然语言总结，失败时回退到结构化报告。

关键改动：
- 新增 `FINAL_SUMMARY_PROMPT`（stage4.py），指导 LLM 以自然语言回答用户任务
- `final_node` 新增 LLM 调用，上下文包含 task/plan/todos/verifier/sources
- 返回值新增 `result_summary` 字段（短格式 `[PASSED] code_summary`，用于 TUI 状态栏）
- LLM 异常通过 `writer` 发送 `final_llm_error` 事件，不静默吞掉
- LLM 输出前剥离已有的 `[PASSED]`/`[FAILED]` 前缀，防止双前缀

### 2. TUI 事件缓冲与阶段分组（`cli/tui/app.py`）

**Before**: 每个事件立即创建独立 Collapsible 卡片，30+ 卡片导致 DOM 臃肿。
**After**: 中间事件缓冲到 `_phase_buffer`，遇到 final/verifier/chat/user 时刷写为 2 级嵌套卡片组。

关键改动：
- `_handle_event()`：中间事件进缓冲，重要事件刷写后单独展示
- `_flush_phase()`：按 node 前缀分组，创建 `▶ Neko Working... → ▶ Planner → ▶ tool_call` 嵌套结构
- `_FLUSH_CATEGORIES = {"final", "verifier", "chat", "user"}`：独立展示的事件类别
- `_infer_phase()`：从缓冲区最后一个事件推断当前阶段名
- `_compact_body()` 对 final 使用 `shorten(body, 3000)`，LLM 总结有合理上限

### 3. TUI 实时占位卡片（`cli/tui/app.py`）

**Before**: 事件流在任务完成前完全空白。
**After**: 任务执行期间显示实时更新的 "Neko Working..." 占位卡片。

关键改动：
- `_ensure_live_card()`：首次缓冲事件时创建 Vertical + Static 卡片
- `_update_live_card(text)`：每个新事件到达时更新 Static 文本
- `_remove_live_card()`：`_flush_phase` 开头移除占位卡片

### 4. TUI 侧边栏实时反馈（`cli/tui/app.py`）

**Before**: 侧边栏只显示静态统计信息。
**After**: 任务运行时显示当前阶段和已缓冲事件计数。

关键改动：
- `_refresh_sidebar()` 新增 `phase` 行：`planner (12 events)`

### 5. context_monitor 去重（`cli/tui/app.py`）

**Before**: `stream_mode=["updates", "custom"]` 导致每个 graph node 产生 2 个事件。
**After**: `context_monitor` 和 `context_compressor` 的 graph_event 被隐藏，只保留 custom_event。

### 6. summarize_graph_event Final 优先使用 final_answer（`cli/event_summary.py`）

**Before**: Final 事件 body 使用 `result_summary`（短格式）。
**After**: 优先使用 `final_answer`（LLM 完整总结）。

### 7. 测试覆盖（`tests/`）

新增 9 个测试，总计 205 个，全部通过（~4.8s）。

| 测试文件 | 新增测试 | 覆盖内容 |
|---------|---------|---------|
| test_graph.py | 3 | LLM 路径、LLM 失败回退、压缩事件回退 |
| test_tui.py | 3 | 事件缓冲刷写、实时卡片生命周期、阶段推断 |
| test_formatter.py | 3 | summarize_graph_event final 的 3 种回退路径 |

### 8. README 更新（`README.md` + `docs/归档/README.md`）

- 节点表格：final 从 "汇总报告" 改为 "LLM 自然语言总结"
- TUI 描述：添加嵌套卡片组、实时进度卡片、侧边栏 phase 信息
- 执行流程：final 输出改为 LLM 总结

### 9. 代码质量修复（review 中发现）

| 文件 | 修复内容 |
|------|---------|
| `graph/nodes.py` | 截断注释补全 |
| `skills/loader.py` | YAML description 列表语法支持（`" ".join()`） |
| `agents/code_agent.py` | 预构建 `tools_dict`，避免每次工具执行重复构建 |
| `agents/search_agent.py` | 预构建 `web_tool`，避免每次搜索重复构建 |

---

## Review Findings

### 已修复（本次 review 中发现并修复）

| # | 文件 | 行 | 问题 | 修复 |
|---|------|---|------|------|
| 1 | nodes.py | 751 | `except Exception: pass` 静默吞掉 LLM 异常 | 改为 `writer` 发送 `final_llm_error` 事件 |
| 2 | app.py | 999 | final `_compact_body` 无长度限制 | 添加 `shorten(body, 3000)` |
| 3 | app.py | 598 | 内联集合重复 `_FLUSH_CATEGORIES` 常量 | 改为 `self._FLUSH_CATEGORIES` |
| 4 | nodes.py | 771 | LLM 输出可能带 `[PASSED]` 前缀导致双前缀 | 剥离已有前缀后再拼接 |
| 5 | test_tui.py | 329 | 测试用 `__new__` 绕过初始化 | 改为正常初始化 app |
| 6 | nodes.py | 1050 | 截断注释 `# 使用预构建的工具映射表建` | 补全为 `# 使用预构建的工具映射表，避免重复构建` |
| 7 | loader.py | 82 | YAML description 列表被 `str()` 转为 Python repr | 列表时 `" ".join()` 拼接 |
| 8a | code_agent.py | 196 | `build_tools` + `build_skill_load_tool` 每次执行都重建 | 预构建 `tools_dict` 并传入执行函数 |
| 8b | search_agent.py | 176 | `build_web_search_tool` 每次执行都重建 | 预构建 `web_tool` 并传入执行函数 |

### 未修复

无。所有发现的问题均已修复。

---

## 架构决策记录

### Q: 为什么用缓冲-刷写而非实时流式挂载？

**A**: Textual 的 `Collapsible.mount()` 不会将子组件放入可折叠的 Content 区域（`compose()` 仅在初始挂载时调用）。实时挂载到 Collapsible 的子组件不会被折叠/展开控制。

**替代方案**：
- 自建 Vertical + toggle header：可实现但失去 Collapsible 的内置样式和交互
- 每次事件到达时重建整个 Collapsible：可实现但导致布局抖动和滚动位置重置

**结论**：缓冲-刷写是 Textual 框架约束下的最佳平衡点。侧边栏实时反馈弥补了事件流区域的空白。

### Q: 为什么 final_node 调用 LLM 而非直接拼接？

**A**: 用户希望最终结果像 chat 回答一样自然，而非结构化技术报告。LLM 能将 plan/todos/checks/sources 等元数据综合为流畅的自然语言。

**风险控制**：LLM 失败时回退到结构化报告，`result_summary` 始终为确定性格式（`[PASSED] code_summary`）。

### Q: 为什么 verifier 独立展示而非进缓冲？

**A**: Verifier 的 PASS/FAIL 结果是用户最关心的信息之一，需要突出展示。将其从缓冲中独立出来，确保用户一眼看到验收结果。

---

## 测试矩阵

| 路径 | 测试数 | 耗时 | 状态 |
|------|--------|------|------|
| test_graph.py | 33 | ~1.2s | ✅ |
| test_runtime.py | 20 | ~0.3s | ✅ |
| test_session.py | 2 | ~0.01s | ✅ |
| test_skills.py | 49 | ~0.8s | ✅ |
| test_tools.py | 43 | ~0.3s | ✅ |
| test_trace.py | 6 | ~0.05s | ✅ |
| test_tui.py | 17 | ~2.0s | ✅ |
| test_formatter.py | 35 | ~0.1s | ✅ |
| **合计** | **205** | **~4.8s** | **✅** |
