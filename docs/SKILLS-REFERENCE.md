# Skills 完整参考手册

> 已安装于 Claude Code，所有技能可通过 `/skill-name` 或 `Skill` 工具调用  
> 创建时间：2026-12-27

---

## 一、Superpowers（obra/superpowers v7.1.0）

15 个技能，覆盖**从想法到合并**的完整开发流程。

### 构思阶段

| 技能 | 触发条件 | 做什么 |
|------|---------|--------|
| `brainstorming` | 任何创造性工作前——新功能、组件、规划 | 用提问帮你理清真正要做什么，在写任何代码之前必须用 |
| `writing-plans` | 有 spec 或需求后、写代码前 | 把 spec 拆成可执行的实现计划，每个 task 独立可测试 |
| `using-git-worktrees` | 开始功能开发需要隔离环境时 | 检测或创建隔离的 git worktree |

### 实现阶段

| 技能 | 触发条件 | 做什么 |
|------|---------|--------|
| `test-driven-development` | 写任何功能或修 bug，在实现之前 | 红 → 绿 → 重构循环。先写测试、看测试失败、再写实现 |
| `subagent-driven-development` | 执行有多任务的实现计划 | 每个 task 派一个子 Agent（fresh context），完成后立刻 review |
| `executing-plans` | 在本会话内亲自执行计划（不用子 Agent） | 按 plan 逐个 task 执行，带进度追踪 |
| `dispatching-parallel-agents` | 2+ 个互不依赖的任务需要同时做 | 并行派出多个子 Agent，各自独立工作 |

### 审查与验证

| 技能 | 触发条件 | 做什么 |
|------|---------|--------|
| `requesting-code-review` | 完成功能、合并前 | 派出审查子 Agent 做 code review |
| `receiving-code-review` | 收到 review 意见后 | 验证后再改——不是盲目接受，技术上严格要求 |
| `verification-before-completion` | 声称"完成了/通过了/修好了"之前 | 必须跑一遍验证命令，用证据说话，禁止空口说 |

### 收尾

| 技能 | 触发条件 | 做什么 |
|------|---------|--------|
| `finishing-a-development-branch` | 实现完成、测试全过 | 决定怎么集成——PR / 合并 / 清理 worktree |

### 调试与诊断

| 技能 | 触发条件 | 做什么 |
|------|---------|--------|
| `systematic-debugging` | 遇到任何 bug、测试失败 | 先找根因再修。铁律：NO FIXES WITHOUT ROOT CAUSE |
| `diagnosing-superpowers` | Superpowers 本身出问题时 | 从 session transcript 诊断为什么技能没触发 |

### 元技能

| 技能 | 触发条件 | 做什么 |
|------|---------|--------|
| `using-superpowers` | 每次对话开始时自动注入 | 教 AI 何时必须调用技能——"哪怕 1% 可能适用也必须用" |
| `writing-skills` | 创建或修改技能 | 用 TDD 方法论写技能文档 |

---

## 二、Matt Pocock Skills v1.3.2

28 个技能，分四类。

### 工程类（21 个）

#### 流程主干：idea → ship

| # | 技能 | 触发 | 做什么 |
|---|------|------|--------|
| 1 | `ask-matt` | 不知道该用哪个技能 | 路由器——根据你的情况推荐正确的技能 |
| 2 | `grill-with-docs` | 做改动前 | 追问式面试 + 同时产出 ADR 和 Glossary |
| 3 | `domain-modeling` | 建模/术语/写 GLOSSARY.md | 构建领域模型，定义统一语言（DDD bounded context） |
| 4 | `codebase-design` | 设计或重构模块接口 | 深层模块设计方法论（interface、depth、seam、adapter） |
| 5 | `to-spec` | 把对话固化成 spec | 不采访，只综合已有讨论 |
| 6 | `to-tickets` | 把 spec 拆成工单 | 带依赖关系 DAG 的任务图 |
| 7 | `implement-spec` | 按 spec+tickets 实现 | 在集成分支上逐个完成 ticket，每个派子 Agent |
| 8 | `implement` | 单一任务实现 | 按 spec 或 ticket 实现 |
| 9 | `code-review` | review 变更 | 双轴审查：Standards（合规）+ Spec（是否符合） |

#### 辅助流程

| # | 技能 | 触发 | 做什么 |
|---|------|------|--------|
| 10 | `tdd` | 测试先行 | 红-绿-重构，强调测试质量 |
| 11 | `pr` | 写 PR body | 标准化 PR 模板 |
| 12 | `diagnosing-bugs` | "诊断这个 bug" | 严格的诊断流程，分阶段 |
| 13 | `research` | 调查问题 | 后台 Agent 查权威来源，写 Markdown 报告 |
| 14 | `prototype` | 验证设计假设 | 一次性原型，用完就扔 |
| 15 | `wayfinder` | 超大项目 | 把路线拆成"决策工单"逐个解决 |
| 16 | `wizard` | 人工步骤（配密钥等） | 生成交互式 bash 向导 |
| 17 | `triage` | 处理 issue/PR | 状态机式分诊 |
| 18 | `improve-codebase-architecture` | 扫描架构改进机会 | HTML 可视化报告 + grilling |
| 19 | `setup-matt-pocock-skills` | 首次使用 | 配置 issue tracker、标签、文档目录 |
| 20 | `retro` | 回顾 session | 分析并建议改进 AI 环境配置 |
| 21 | `teach` | 学新技能 | 多 session 教学系统 |

### 生产力类（6 个）

| # | 技能 | 触发 | 做什么 |
|---|------|------|--------|
| 1 | `grilling` | 追问 | 反复追问直到理解透彻——"面试式"对话 |
| 2 | `grill-me` | /grill-me | 调用 grilling 的快捷入口 |
| 3 | `handoff` | 交接给另一个 Agent | 压缩当前对话成 handoff 文档 |
| 4 | `to-questionnaire` | 需要别人填问卷 | 把决策转成问卷 |
| 5 | `wait-what` | "没听懂" | 让 AI 重新用简单语言解释 |
| 6 | `writing-for-agents` | 写 AI 文档 | Agent 文档风格指南 |

### 开发中（in-progress，10 个）— 功能可能不完整

| 技能 | 做什么 |
|------|--------|
| `claude-handoff` | 交接给后台 Agent |
| `ea` | 执行助理——记忆型的 handoff |
| `loop-me` | 追问关于 workfllow spec |
| `perfect-docs` | 文档站点完整设计 |
| `software-factory` | 软件工厂设计语言 |
| `writing-beats` | 写作：组合原始素材 |
| `writing-fragments` | 写作：挖掘碎片 |
| `writing-shape` | 写作：塑形段落 |

### 杂项（3 个）

| 技能 | 做什么 |
|------|--------|
| `git-guardrails-claude-code` | 阻止危险的 git 命令（push、reset --hard） |
| `migrate-to-shoehorn` | 迁移测试断言 |
| `scaffold-exercises` | 创建练习目录结构 |

---

## 三、实际使用流程

### 典型开发流程

```
1. /brainstorming          ← 理清要做什么
2. /writing-plans           ← 拆成实现计划
3. /subagent-driven-development ← 按计划逐个 task 执行
   每个 task 内部：
     - /tdd                ← 测试先行
     - /requesting-code-review ← 完成后 review
4. /verification-before-completion ← 最终验证
5. /finishing-a-development-branch ← 合并/PR
```

### 快速修复流程

```
1. /systematic-debugging   ← 找根因
2. /tdd                    ← 写测试 + 修
3. /verification-before-completion
```

### 架构设计流程

```
1. /brainstorming          ← 理清约束和方向
2. /grill-with-docs        ← 追问 + 产出 ADR 和 Glossary
3. /domain-modeling        ← 建立领域模型
4. /writing-plans
```

---

## 四、给其他 Bot 用的调用方式

在 Claude Code 中调用技能：

```
/superpowers:tdd
/superpowers:brainstorming
/mattpocock-skills:code-review
/mattpocock-skills:grilling
```

或在对话中说"用 tdd 方式"、"先 brainstorm 一下"等，技能会自动触发。