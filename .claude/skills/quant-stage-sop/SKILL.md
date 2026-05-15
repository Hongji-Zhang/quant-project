---
name: quant-stage-sop
description: A股量化项目阶段交接SOP — 判断阶段完成/下一步/风险。当用户粘贴总报告、询问"现在进行到哪一步"或需要阶段判断时调用。
---

# Quant Stage SOP

## Trigger

- 用户粘贴 Claude Code 总报告
- 询问 "现在进行到哪一步" / "下一步是什么"
- 需要判断当前阶段是否完成

## Workflow

### 1. 提炼当前基线

从总报告或对话中提取：
- 最新 commit hash
- 修改文件列表
- 稳定验证命令
- 验证结果（FEASIBLE / INFEASIBLE / 异常）
- 当前配置关键参数

### 2. 判断阶段完成状态

- `git status --short` 是否 clean？
- 验证命令是否通过？
- 是否还有已知未修复问题？
- 总报告是否明确标注 "完成" 或 "blocked"？

### 3. 识别风险和阻塞点

- 是否有约束违规（invested < min_invested, weight > upper, 负持仓）？
- 是否有功能不正常（dry_run / paper_ledger / replay 失败）？
- 是否需要联网但网络不可用？
- 是否有数据不足（本地只有 15 stocks）？

### 4. 建议下一步

- 如果当前阶段 clean + 验证通过 → 建议进入下一阶段
- 如果有已知 bug → 建议先修复
- 如果被阻塞 → 明确说明阻塞原因和解除条件
- 如果用户未指定下一阶段 → 列出候选选项

### 5. 输出格式

```markdown
[STAGE ASSESSMENT]
- current: <phase name>
- status: done / needs-fix / blocked
- baseline: <command>
- risk: none / <specific>
- next: <recommendation>
```

## Principles

- 默认使用 project agents + relevant skills
- 低频输出，除非遇到阻塞或需要决策
- 最小验证：`git status --short` + 用户指定的验证命令
- 不自动进入下一阶段，等待用户确认
- 不修改业务代码
