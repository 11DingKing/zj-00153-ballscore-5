# 评分系统数据流与状态变迁说明

> 本文档梳理从评委录分到成绩发布锁定的完整链路，标注每个决策分支、关键校验点和门控服务方法，供后续接手维护参考。

---

## 一、核心数据模型与状态字段速查

### 1.1 ScoreRecord（评委打分记录）

| 字段 | 含义 | 触发时机 |
|------|------|----------|
| `score` | 当前有效分数 | 录分/复核改判时写入 |
| `original_score` | 原始分数（留痕） | 分数被修改时首次写入原值 |
| `is_flagged` | 是否标红（离群） | `flag_outlier_scores()` 自动计算 |
| `reviewed` | 是否已复核 | 裁判长复核后置 True |
| `review_note` | 复核备注 | 裁判长填写 |

### 1.2 FinalScore（组合最终成绩）

| 字段 | 含义 | 变迁节点 |
|------|------|----------|
| `is_valid` | 成绩有效（所有评委打完所有维度） | `calculate_team_final_score()` 自动判断 |
| `is_confirmed` | 裁判长已确认 | `confirm_final_score()` |
| `is_published` | 已发布 | `publish_final_score()` |
| `is_locked` | 已锁定（不可再改分） | 与 is_published 同步置 True |
| `is_under_review` | 申诉复议中 | 收到申诉时置 True，申诉全部处理完置 False |
| `rank` / `previous_rank` | 当前排名 / 复议前排名 | `_update_category_rankings()` |
| `appeal_window_end` | 申诉窗口期截止 | 发布时 = 发布时间 + APPEAL_WINDOW_HOURS（默认24h） |

---

## 二、完整数据流图

```mermaid
flowchart TD
    Start([评委开始打分]) --> Gate1{避嫌校验<br/>check_conflict_of_interest}
    Gate1 -->|同代表队，禁止| Err1[抛出 ConflictOfInterestError]
    Gate1 -->|通过| Gate2{成绩是否锁定<br/>check_score_locked}
    Gate2 -->|已锁定| Err2[抛出 ScoreLockedError]
    Gate2 -->|未锁定| Gate3{分数范围校验<br/>0 ≤ score ≤ max_score}
    Gate3 -->|越界| Err3[抛出 InvalidScoreError]
    Gate3 -->|通过| WriteScore[写入/更新 ScoreRecord<br/>original_score 留痕]

    WriteScore --> FlagOutlier[🔴 触发：flag_outlier_scores<br/>按维度归一化后 Z-score > 1.5 标红]
    FlagOutlier --> CalcFinal[🔴 触发：calculate_team_final_score<br/>去高去低 + 维度加权]

    CalcFinal --> JudgeCount{评委完成度判断}
    JudgeCount -->|所有评委完成| SetValid[FinalScore.is_valid = True]
    JudgeCount -->|部分评委完成（退化模式）| SetInvalid[FinalScore.is_valid = False<br/>仅基于已完成评委计算预览分]

    SetValid --> Review{{离散度标红分支}}
    SetInvalid --> Review

    Review -->|存在 is_flagged=True| ChiefReview[裁判长复核<br/>review_score_record]
    Review -->|无标红| ConfirmGate

    ChiefReview --> Gate4{是否裁判长<br/>Judge.is_chief}
    Gate4 -->|否| Err4[抛出 NotChiefJudgeError]
    Gate4 -->|是| DecideModify{是否改判}
    DecideModify -->|改判| ModifyScore[更新 ScoreRecord.score<br/>写入 ReviewRecord 留痕]
    DecideModify -->|不改判| KeepScore[仅标记 reviewed=True<br/>清除 is_flagged]
    ModifyScore --> ReFlag[重新 flag_outlier_scores]
    KeepScore --> ReFlag
    ReFlag --> ReCalc[重新 calculate_team_final_score]
    ReCalc --> ConfirmGate

    ConfirmGate[进入确认环节] --> Gate5{is_valid = True?}
    Gate5 -->|否| Err5[抛出 InvalidScoreError<br/>所有评委未完成]
    Gate5 -->|是| Gate6{是否裁判长}
    Gate6 -->|否| Err4
    Gate6 -->|是| Confirm[confirm_final_score<br/>is_confirmed=True<br/>记录 confirmed_at]

    Confirm --> PublishGate[进入发布环节]
    PublishGate --> Gate7{is_confirmed = True?}
    Gate7 -->|否| Err6[抛出 InvalidScoreError<br/>未经裁判长确认]
    Gate7 -->|是| Gate8{是否裁判长}
    Gate8 -->|否| Err4
    Gate8 -->|是| Publish[publish_final_score]

    Publish --> Locked[is_published=True<br/>is_locked=True<br/>设置 appeal_window_end]
    Locked --> Rankings[🔴 _update_category_rankings<br/>按 total_score 降序<br/>同分按 artistic_score 降序]
    Rankings --> Published([成绩发布锁定完成])

    Published --> AppealWindow{申诉窗口是否开启<br/>is_appeal_window_open}
    AppealWindow -->|是| SubmitAppeal[代表队提交申诉<br/>create_appeal]
    AppealWindow -->|否（超时）| AutoClose[close_expired_appeals<br/>pending 申诉自动变 expired]

    SubmitAppeal --> Gate9{窗口未关闭 & 成绩已发布}
    Gate9 -->|否| Err7[抛出 AppealWindowClosedError]
    Gate9 -->|是| UnderReview[FinalScore.is_under_review=True<br/>通知所有裁判长]
    UnderReview --> StartReview[start_appeal_review<br/>状态 PENDING→UNDER_REVIEW]
    StartReview --> ResolveOrReject{裁判长处理}

    ResolveOrReject -->|驳回| Reject[reject_appeal<br/>status=REJECTED]
    ResolveOrReject -->|改判/维持| Resolve[resolve_appeal]

    Resolve --> HasAdjust{是否有 score_adjustments}
    HasAdjust -->|有改分| AppealModify[修改 ScoreRecord<br/>写入 AppealReview]
    AppealModify --> AppealReCalc[flag_outlier_scores +<br/>calculate_team_final_score force=True +<br/>_update_category_rankings]
    AppealReCalc --> RecordRankChange[记录 previous_rank<br/>计算 rank_change<br/>保存 rank_changed_teams]
    RecordRankChange --> NotifyChange[通知所有受影响代表队]
    NotifyChange --> AppealDone[status=MODIFIED]

    HasAdjust -->|无改分| AppealUpheld[status=UPHELD]
    Reject --> CheckMoreAppeal{还有未处理申诉?}
    AppealDone --> CheckMoreAppeal
    AppealUpheld --> CheckMoreAppeal
    CheckMoreAppeal -->|是| UnderReview
    CheckMoreAppeal -->|否| ClearReviewFlag[FinalScore.is_under_review=False]

    classDef error fill:#ffcccc,stroke:#cc0000,stroke-width:2px;
    class Err1,Err2,Err3,Err4,Err5,Err6,Err7 error;
    classDef gate fill:#e6f3ff,stroke:#0066cc,stroke-width:2px;
    class Gate1,Gate2,Gate3,Gate4,Gate5,Gate6,Gate7,Gate8,Gate9,AppealWindow,ResolveOrReject,HasAdjust,CheckMoreAppeal,JudgeCount,DecideModify gate;
    classDef trigger fill:#fff0e6,stroke:#cc6600,stroke-width:2px;
    class FlagOutlier,CalcFinal,ReFlag,ReCalc,Rankings,AppealReCalc trigger;
```

---

## 三、关键服务方法与门控清单

| 服务方法 | 所在文件 | 门控作用 | 状态变更 |
|----------|----------|----------|----------|
| `check_conflict_of_interest()` | `services.py:39` | 评委是否给自己代表队打分（避嫌） | - |
| `check_score_locked()` | `services.py:49` | FinalScore.is_locked 为 True 时禁止一切改分/复核 | - |
| `create_score_record()` | `services.py:68` | 单条录分：避嫌+锁定+范围 三重门控 | 写入 ScoreRecord，触发标红+核算 |
| `create_score_records_batch()` | `services.py:114` | 批量录分：同上 | 同上 |
| `flag_outlier_scores()` → `detect_outliers()` | `services.py:187` → `services.py:168` | 按维度归一化后 Z-score > 1.5 自动标红 | ScoreRecord.is_flagged |
| `_remove_highest_lowest()` | `services.py:208` | **评委>3人去高去低，≤3人全部保留（退化规则）** | - |
| `calculate_team_final_score()` | `services.py:215` | 核心核算引擎；force=True 可绕过锁定 | FinalScore 全字段 |
| `review_score_record()` | `services.py:419` | 裁判长门控；锁定门控 | ScoreRecord.reviewed/is_flagged；写入 ReviewRecord |
| `confirm_final_score()` | `services.py:320` | 裁判长门控；is_valid=True；未锁定 | FinalScore.is_confirmed |
| `publish_final_score()` | `services.py:345` | 裁判长门控；is_confirmed=True；未锁定 | is_published/is_locked/appeal_window_end；触发排名 |
| `_update_category_rankings()` | `services.py:374` | 只对 is_published=True 的组合排序 | FinalScore.rank |
| `create_appeal()` | `services.py:581` | 发布状态+窗口未关闭 | Appeal.status=PENDING；FinalScore.is_under_review=True |
| `resolve_appeal()` | `services.py:674` | 裁判长门控；状态合法 | 有改分则 MODIFIED 并重算排名，否则 UPHELD |
| `reject_appeal()` | `services.py:779` | 裁判长门控；状态合法 | Appeal.status=REJECTED |
| `close_expired_appeals()` | `services.py:818` | 定时关闭过申诉期的 pending | Appeal.status=EXPIRED |

---

## 四、三个特殊分支深度解析

### 4.1 评委不足时的核算退化规则

**代码位置**：`services.py:215` `calculate_team_final_score()` 与 `services.py:208` `_remove_highest_lowest()`

**正常流程 vs 退化流程对比**：

| 环节 | 正常流程（所有评委完成 + 评委数 > 3） | 退化流程（评委未全完成 或 评委数 ≤ 3） |
|------|--------------------------------------|----------------------------------------|
| 有效评委集合 | `completed_judges == eligible_judges` | `completed_judges ⊂ eligible_judges` 或整体 ≤ 3 |
| is_valid | `True` | `False`（预览状态，不可确认/发布） |
| 去高去低 | 调用 `_remove_highest_lowest()` → 排序后去掉首尾各 1 个 | `len(values) <= 3` 直接返回原值；或基于部分评委计算 |
| 维度平均 | 去极值后取 mean | 全量或部分取 mean |
| 确认/发布 | 可进入 `confirm_final_score()` → `publish_final_score()` | `confirm_final_score()` 中 Gate5 拦截，抛 InvalidScoreError |

**退化触发的两种独立情形**：

1. **评委人数少**：系统总评委 ≤ 3 或避嫌后可用 ≤ 3 → 去高去低功能自动降级为"全部保留"
2. **打分未齐**：部分评委尚未提交该组合的全维度分数 → 仍会出一个预览 FinalScore 但 `is_valid=False`，无法走确认发布链路

---

### 4.2 离散度按维度分值比例计算

**代码位置**：`services.py:168` `detect_outliers()`

```python
normalized = [s / max_score for s in scores]   # 归一化到 [0,1]
mean = statistics.mean(normalized)
std = statistics.stdev(normalized)               # ≥3 才有标准差
z = abs(s - mean) / std
if z > 1.5: outliers.append(i)
```

**为什么要按维度 max_score 归一化？**

不同维度分值上限不同（如艺术表现 10 分，完成质量 5 分）。若直接用原始分数做 Z-score：
- 高满分维度的 1 分偏差 ≈ 10% 波动
- 低满分维度的 1 分偏差 ≈ 20% 波动
→ 标准差被高满分维度主导，检测灵敏度失真。

归一化后所有维度的波动都映射到 `[0,1]` 区间，Z-score 阈值 `1.5` 对每个维度的判严程度一致。

**限制条件**：`len(scores) < 3` 直接返回空列表 → 评委 < 3 人时不会触发任何标红。

---

### 4.3 复核后重核算重排名（与正常流程的区别）

复核有两处入口，差异如下：

| 对比项 | 正常打分后自动核算 | 裁判长日常复核<br/>`review_score_record()` | 申诉复议<br/>`resolve_appeal()` |
|--------|------------------|-------------------------------------------|---------------------------------|
| 触发方 | 评委本人打分 | 裁判长主动处理标红记录 | 代表队申诉 → 裁判长处理 |
| 绕过锁定？ | ❌ check_score_locked 拦截 | ⚠️ 默认不绕；`force=True` 才绕 | ✅ 强制 force=True 绕过 |
| 调用的核算方法 | `calculate_team_final_score(db, team_id)` | `calculate_team_final_score(db, team_id, force=force)` | `calculate_team_final_score(db, team_id, force=True)` |
| 重算排名？ | ❌ 只更新该队 FinalScore，不排名（未发布） | ❌ 同上 | ✅ `_update_category_rankings()` 整个类别重排 |
| 排名留痕？ | - | - | ✅ 保存 `previous_rank`、`rank_change`、`rank_changed_teams`（JSON） |
| 复核记录 | - | 写入 `ReviewRecord` | 写入 `AppealReview` |
| 通知 | - | - | 所有受影响代表队收到 `rank_changed` 通知 |
| 状态门控 | is_locked=False 即可 | is_locked=False（或 force） | is_published=True + 申诉窗口内 + 状态合法 |

**申诉改判后的重排名流程**（`services.py:701-747`）：
1. 保存 `old_rank = final_score.rank` 和旧排名映射 `old_rankings`
2. 调 `flag_outlier_scores()` → `calculate_team_final_score(force=True)` 重算
3. 调 `_update_category_rankings()` 对整组 is_published 的组合重新排名
4. 取 `new_rank = final_score.rank`，计算 `rank_change = old - new`
5. 比对新旧排名映射，找出所有名次变动的 team_id 存 JSON
6. 逐个发 `rank_changed` 通知

---

## 五、状态机汇总：FinalScore 字段变迁时间轴

```
时间轴 ──────────────────────────────────────────────────────────────────►

阶段:   [评委打分] ──► [核算] ──► [复核] ──► [确认] ──► [发布+锁定] ──► [申诉期] ──► [申诉关闭]

is_valid:   F→T(打齐时)    T          T         T            T               T             T
is_confirmed: F            F          F       F→T            T               T             T
is_published: F            F          F         F          F→T               T             T
is_locked:   F             F          F         F          F→T               T             T
is_under_rev: F            F          F         F            F            T↔F(申诉波动)    F
rank:        null         null       null       null       数字(发布时算)   可能变动        最终
previous_rank: null       null       null       null           null      改判时记录       保留
```

---

## 六、排查常见问题的快速定位

| 现象 | 可能原因 | 检查代码/字段 |
|------|----------|---------------|
| 评委无法打分，提示 403 | 该评委与组合同属一个代表队 | `check_conflict_of_interest()`、`Judge.delegation_id`、`Team.delegation_id` |
| 已打满分但 is_valid=False | 部分评委尚未提交该组合所有维度 | `get_team_scores_status()`、`eligible_judge_ids` 与 `completed_judges` |
| 某条分数未标红但看起来明显偏离 | 评委 < 3 人 → 不计算 Z-score；或该分数已复核 reviewed=True | `detect_outliers()` 前置条件、`ScoreRecord.reviewed` |
| 裁判长改分后排名没变 | 只有 `is_published=True` 的组合才参与排名；日常复核不触发排名 | `_update_category_rankings()` 过滤条件 |
| 申诉被驳回提示"窗口期已过" | `appeal_window_end` < 当前时间 | `is_appeal_window_open()`、`AppealWindowClosedError` |
| 强制改分后 is_under_review 一直 True | 存在其他 PENDING/UNDER_REVIEW 状态的申诉 | `resolve_appeal()` 末尾计数判断 |
