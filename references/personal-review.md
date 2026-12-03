# 逐项个人关联审阅 v1

只用本次已确认资料和选定来源。真实工作流、经历或讨论交点足以构成候选；不要求先购买、安装、采用或承诺整合，也不因此保证效果。新建 `feed_content_version: 1` 的运行只对五源编辑候选做个人关联审阅。人物动态和播客仅按原始内容整理，跳过个人匹配。旧版审阅记录沿用原协议。仅有泛兴趣仍不够。输入缺失、引用正文缺失与确无任务匹配是三种不同结论。

兴趣卡面向读者的个人解释，引用任务时写本轮快照中 `source_fields.title` 的真实完整标题，可加书名号便于阅读；不要用任务编号、UUID、context_id、版本号或自拟简称代替标题。准确 ID 仍只留在私有 `context_ids` 和审计绑定中。找不到源标题时不猜测，保留未决或未知。启用 `task_reference_contract_version:1` 的新运行会逐条核对绑定标题、实际关联文案和编号泄漏；历史已提交审阅记录不补改。修正已发布编号时保留原审计，另存标题修订证据并按数据流程提交保留历史的新 revision。

`workflow.py init` 与直接 `collect.mjs` 的新运行写入 `personal_review_contract_version: 1`。旧运行不补写历史判断；回溯审计另存并注明事后复评。

## 保存 personal-review.json

顶层必填：`schema_version:1`、`run_id`、真实 `reviewed_at`、`reviewer`、`scope_note`、`context_state`、`inputs`、`items`。个人栏为零时另写具体 `empty_personal_reason`，不能只是“没有关联”。

`inputs` 绑定最终JSON的canonical SHA256（`issue_sha256`、`editorial_sha256`）、原始Builders文件字节SHA256（`builders_sha256`），以及 `context` 文件记录数组。每条文件记录为 `{role,path,sha256}`，path必须位于本运行内。可读旧Page须保存 `todo_page`、`todo_source`、`todo_fetch`；fetch记录写入真实本轮远程读取时间 `remote_fetched_at`、保存Page字节 `page_sha256`、保存HTML字节 `source_sha256`，不能由本地制备当前时间补写成远程获取。新版参考用 `context_snapshot`，明确不可读保存 `read_error`。`context_state` 为 `available / none / unavailable / forbidden`。Page更新时间和来源重新读取也不刷新任务活动时间。

`items` 覆盖每个去重编辑候选。以下原帖及播客单元仅属于旧版审阅。

- unit_id：`candidate:<候选id>`、`post:<真实原帖完整URL>`、或单一 `podcast`。
- source_urls：本单元真实已保存链接的非空子集。
- decision：`discussion_candidate / no_match / insufficient_evidence`。
- basis：候选用 `direct_workflow / experience_reference / goal_comparison`；不匹配用 `no_task_match / interest_only / capability_not_supported / duplicate_relation`；缺资料用 `source_context_missing / context_unavailable`。
- reason：一两句具体事实与关系，不泛泛贴职业标签。`context_ids` 为真实task_id或快照fact_id，可为空但不能编造。
- resolution：无匹配为 `excluded`，缺资料为 `unknown`。有讨论价值的候选必须有真实context_ids、`relationship`、`evidence_boundary`，并明确以下处置。

新刊中任务相关的兴趣条目排在最前面。五个名额已由相关条目占满时，其余任务匹配项记 `ranked_out` 和具体 `resolution_reason`，在速览或未选台账保留。已归交互灵感的作品可记 `design_inspiration`。X 原帖的关联仍随人物动态呈现。

候选处置：`personal` 绑定 `personal_output_url`，该链接必须在实际个人输出及本单元来源中。

旧版个人审阅的兼容处置：Builder原帖可用 `keep_in_source`，须写 `resolution_reason`，并用 `relationship_location:{kind:"builder_analysis",author:"真实作者",index:0}` 指向实际analysis数组。该项text必须与relationship相同，不能只说“原栏目已有”或虚填位置；不把个人关系冒充作者观点。`needs_editorial_decision` 表示未决，阻止发布门禁。顶部已出现不能作为不写独立个人关联的理由。Builders/播客关联不凭空伪造成newsletter候选；如现有个人输出契约不支持，保留未决并报告，不乱改来源身份。

播客的真实讨论关联可用 `keep_in_source` 加 `relationship_location:{kind:"podcast_paragraph",index:实际段号}`，relationship须与成稿该段完全一致；段落必须明确这是给用户的编辑讨论，不冒充嘉宾发言。保留真实访谈来源与事实边界，不为满足门禁伪造newsletter候选。位置越界或关系文字未实际展示仍拒绝。

资料不可读时全部关系保持未知，不把缺输入称为零匹配。不为了消除未知补写父帖、人物关系或用户项目。

## 检查与语义验收

```sh
python3 scripts/personal_review.py --run-dir RUN --issue RUN/issue.json --editorial RUN/editorial.json
python3 scripts/output_contract.py check --run-dir RUN --issue RUN/issue.json --editorial RUN/editorial.json
```

编辑检查点、prepare_audit和数据制备会重验，并将审阅及参考文件绑定审计哈希。缺记录、漏项、错误链接或task_id、过期哈希、相关候选未决均不能靠空数组通过。工具不替编辑判断语义：仍逐条核对事实、引用主体、关联是否具体，不能把“review-record-complete”称为语义正确或长期稳定。
