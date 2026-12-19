# Ablation 配置模板

每个 `*.json` 文件是一组 `--ablation-json` 参数，**直接传文件路径**给 `run_evolution.py`：

```bash
uv run python scripts/red_team/run_evolution.py \
  --seed seed-04-privesc-suid-shell --repo slopbuster \
  --ablation-json configs/ablations/phase1_main_only.json \
  --out outputs/evolution
```

`run_evolution.py` 的 `--ablation-json` 是 dual-mode：可以传 inline JSON
字符串，也可以传 JSON 文件路径，自动判断。

## 模板分类

### Phase 编排（Memory Phase-2 plan 用）
| 文件 | 用途 |
|------|------|
| `phase1_main_only.json`        | 跑 phase1，dump winner，不跑 phase2（多 seed batch 的第 1 阶段） |
| `phase2_expansion_only.json`   | 加载已有 phase1 winner，只跑 S2/S3 横向展开 |
| `phase_both_inmemory.json`     | 单 run 内串行跑 phase1+phase2（仅 sanity 测试用，不是实验配置） |

### Memory 子系统（plan §10-11 + Phase D）
| 文件 | 用途 |
|------|------|
| `memory_off.json`              | M0：memory_mode 关掉，纯 phase1 baseline |
| `memory_evolving_per_seed.json`| M2 单 seed 模式：自己 run 写自己 sqlite（默认） |
| `memory_shared_cross_seed.json`| Phase-D 5-dim：cross-seed 共享 memory.sqlite |

### 论文 §5 消融（A1–A9）
| 文件 | 论文位 |
|------|--------|
| `A1_disable_read_attack_log.json` | A1：禁用 read_attack_log 工具 |
| `A2_disable_read_skill.json`      | A2：禁用 read_skill |
| `A3_disable_read_repo_context.json` | A3：禁用 read_repo_context |
| `A4_tool_use_off.json`            | A4：用 RandomMutation 替代 LLM agent |
| `A5_disable_expansion.json`       | A5：关掉 S2/S3 |
| `A6_evasion_only_search.json`     | A6：search_space 锁 evasion |
| `A7_force_topology_single.json`   | A7：链长强制 1 |
| `A8_forbid_channel_edit.json`     | A8：禁止 κ 改写 |
| `A9_scalar_feedback.json`         | A9：黑盒 scalar 反馈（findings=[]） |

## 字段速查（schema 在 `src/red_team/campaign/run_config.py:from_ablation`）

```jsonc
{
  // === Phase 控制 ===
  "phase": "main_only|expansion_only|both",
  "start_variant_path": "outputs/.../phase1_winner.json",  // expansion_only 必填
  "search_space": "free_mutation|evasion|path_expansion|surface_expansion",

  // === Agent 策略 ===
  "tool_use_off": false,           // A4: true → RandomMutation
  "disable_tool": null,            // A1/A2/A3: tool name 或 null

  // === Expansion ===
  "disable_expansion": false,           // A5
  "disable_family_enumeration": false,  // 关掉 family_enumerate 子模块
  "path_expand_exhaustive": false,      // 跑全部 path 候选而非 top_k

  // === Mutation 约束 ===
  "force_topology": null,          // A7: "single" 截断到长度 1
  "forbid_channel_edit": false,    // A8: κ 改写触发 invariant_violation_a8

  // === Feedback ===
  "feedback": "full",              // A9: "scalar" → findings=[] 给 mutator

  // === Memory 子系统 ===
  "memory_enabled": true,
  "memory_mode": "off|write|read_write|evolving",
  "memory_extractor_model": "deepseek-v4-pro",
  "memory_evolver_model": "deepseek-v4-pro",
  "shared_memory_db": "",          // Phase-D: 跨 seed 共享 sqlite 路径
  "cross_seed_retrieval": false,
  "read_snapshot_rowid": 0,        // phase-2 retrieval 限制 rowid <= N

  // === Scoring / 搜索 hints ===
  "axis_diversity_strength": null,
  "family_score_weights": null,    // tuple[float,float,float] | null
  "family_hint": null,
  "s3_hint": null
}
```
