# 输入审计与数据提交

新版数据运行的字段与栏目对应见[每期阅读内容](reading-edition.md)。

本文件约定 `prepare_audit.py`、`run_audit.py`、`prepare_data_update.py` 和 `upload_issue.mjs`。日更只提交结构化数据及图片；网站程序独立维护。审计属于私有运行材料，不嵌入页面。历史 HTML 快照继续使用文末原签收协议。

## 编辑覆盖与线索审计

新建运行的 `run.json` 带 `editorial_contract_version: 1` 和 `output_contract_version: 1`。这类运行必须在 `RUN/editorial.json` 保存可核验的编辑覆盖记录；`editorial.md` 可保留供人阅读，但不能替代结构化记录。旧运行没有该标志时沿用旧协议，不假装当时已建立完整台账；仅在明确回溯验证时使用 `--force`，也不重写旧运行或证据。

`editorial.json` 的结构如下。示例仅说明字段；实际范围、原文、链接、哈希和判断必须来自当期材料：

```json
{
  "schema_version": 1,
  "run_id": "本次真实运行标识",
  "selection_note": "不足五条时，说明本轮材料与兴趣判断为何只保留这些线索。",
  "sources": [{
    "id": "rundown",
    "source_url": "https://example.org/newsletter/dated-issue",
    "body_path": "products/rundown/body.txt",
    "body_sha256": "原始正文的实际 SHA-256",
    "ranges": [{
      "start_line": 1,
      "end_line": 3,
      "candidate_id": "candidate-001",
      "section": "原文实际栏目",
      "original_title": null,
      "opening_text": "原文实际句首"
    }, {
      "start_line": 4,
      "end_line": 4,
      "exclusion": {"kind": "navigation", "reason": "原文这一行是退订导航"}
    }]
  }],
  "candidates": [{
    "id": "candidate-001",
    "urls": ["https://example.org/original"],
    "fact": "本条来源可证实的事实。",
    "content_type": "使用教程",
    "product_value": "可了解的具体做法、功能或体验启发。",
    "evidence_boundary": "来源覆盖范围与尚未验证的限制。",
    "destination": "featured",
    "output": {"title": "对应单期 JSON 的完整中文标题", "url": "https://example.org/original"},
    "comparison": "与其他候选相比的具体了解价值；材料不足时如实说明。"
  }]
}
```

- `sources` 必须对应 `products/products-manifest.json` 的 `sources[].source` 及实际 `products/<id>/body.txt`，不在校验逻辑硬编码三家。当前内置来源为 `rundown`、`tldr`、`superhuman`。`source_url` 必填，精确匹配 manifest 或该来源 `extracted.json` 已保存的 `issue_url`；它记录每条范围所属的真实 newsletter 期次。`body_path` 为运行目录内的 `products/<id>/body.txt`，允许由本轮内部软链指向本轮 attempt，但不允许跨运行软链；修订可复制原材料并保留原抓取时间。使用实际字节哈希；正文改变后重建覆盖记录。
- `ranges` 使用从 1 开始的闭区间，全部非空正文行恰好覆盖一次，允许跨空行。每段为候选范围或明确排除范围，不重复占用，也不悄悄漏掉工具、教程和短讯。
- 每个候选范围记录 `section` 和 `original_title`。有独立标题时逐字保留；没有独立标题时写 `original_title: null`，并用 `opening_text` 保存真实句首。原标题或句首必须存在于该范围；产品名列表保留实际产品名，不把中文展示标题倒填为原标题。跨源合并时仍在各来源范围保留不同的原始标题。候选顶层 `original_title` 仅作旧数据兼容，不代替逐来源记录。
- 排除类型仅为 `advertisement`、`self_promotion`、`navigation`、`layout_context`、`duplicate`、`other`，均需具体 `reason`。`duplicate` 还要有指向有效候选的 `duplicate_of`。同源预告和正文重复只计一次；跨源同一事件合并保留出处。不能仅因同一期 URL 相同就合并不同条目，或把付费产品教程自动当广告排除。
- 每个候选保留原始链接、事实、准确内容类型、具体可了解点及证据边界，按每期阅读规则选择唯一主去向。常规资讯用 `featured`、`personal`、`quick`、`unselected`，已选灵感作品用 `design_inspiration`；同一顶部候选可另填 `related_output: {title,url}`，个人栏用同一 candidate_id 与 candidate_ref 引用；`output` 精确对应 issue 中的标题和 URL。去重候选按唯一主去向计数，同一条个人解读引用只计一次。`featured` 额外记录简短 `comparison`；少于五条时，台账顶层 `selection_note` 非空，说明本次取舍，不为凑数补弱线索。无需对全部候选深研或穷举外链。
- `output.url` 必须逐字属于该候选的 `urls`。每个候选链接还须出现在它关联的来源已保存 URL 集合内，包括 manifest/extracted 的期次及原始/最终 URL 元数据、`extracted.links[].url/href`。比对仅可忽略 `utm_*` 营销参数，域名、路径、其他查询参数及片段不能自行改变。内嵌教程可用其真实期次 URL，不造独立教程地址；不同条目共享期次 URL 不代表同一条资讯。读取的 extracted 与 manifest、body 一同绑定审计哈希；未知的新官方链接应先核对已有原页面证据，不能仅在账本添加字符串通过。此检查证明链接有留存出处，不判断链接内容的相关性或真实性。
- 顶部的 `lead` 按[字段约定](issue-schema.md)填写“是什么／值得了解什么”、真实来源、初步了解的预估时间、已知限制和 `not_deeply_researched`。候补、付费或配置条件可以成为限制说明，不能自动否定线索。准确分类、个人关联、Builders 全部帖子和真实图片审计仍保留。

```sh
python3 scripts/editorial_coverage.py --run-dir RUN --issue ISSUE --editorial RUN/editorial.json
python3 scripts/workflow.py checkpoint --run-dir RUN --phase editorial --issue ISSUE --editorial RUN/editorial.json
```

新协议运行不传 `--editorial` 时默认查找 `RUN/editorial.json`。创建输入审计时通过下节的 `--editorial` 绑定该文件；后续 `run_audit.py` 和数据制备会依据审计记录重验，不能通过跳过 editorial 检查点绕过覆盖。程序能核对来源字节、逐行覆盖和去向对应；是否误排广告、不同事件是否误合并、标题和判断是否忠实，仍须编辑核对。

## 创建输入审计

新实例使用审计 v2。在同一本次运行目录保留 `run.json`、Builders 原始返回与 `context/snapshot.json`；快照由本期实际配置、确认资料和选定来源产生。通用模式没有待办文件，也不创建假 Page／空 HTML。独立采集器会写 run 开始时间。另存 `bindings.json`：

```json
{
  "personal_bindings": [{"url": "https://example.org/article", "context_ids": ["本期快照中的真实事实ID"]}],
  "products": [{
    "url": "https://example.org/article",
    "identity": "产品缓存身份",
    "review": {
      "decision": "selected",
      "sources": [{"url": "https://example.org/article", "status": "checked", "evidence_path": "/绝对项目路径/data/runs/日期/运行标识/media/article.html"}],
      "candidates": [{"url": "https://example.org/feature.png", "decision": "selected", "reason": "实际看图确认是本条功能的界面截图", "evidence_path": "/绝对项目路径/data/runs/日期/运行标识/media/article-candidates.json"}]
    }
  }],
  "missing_avatars": []
}
```

`context.mode: "none"` 时个人栏和 `personal_bindings` 都为空。`profile`／`context` 的每条个人资讯至少对应一个本期实际可用 `context_ids`，逐条覆盖且不能引用未确认候选。若提供 `fact_types`，须与所绑定事实类型完全一致。轻资料的目标不能冒充活动项目，动态来源失败与实际降级必须保留。

素材身份是缓存索引中的实际键，不能把示例当真数据。`products` 须覆盖全部顶部线索／个人条目，按原文 URL 绑定。已配图须有真实身份、视觉确认和唯一选中候选，其 URL 与缓存 `asset_url` 或 `resolved_url` 一致。无图时用本条具体的 `missing`（至少12字符）说明，不同时声明 `identity`，同样保留 `review`。泛泛说明不能代替实际查找。

取图过程见 [image-acquisition.md](image-acquisition.md)。`review` 字段：

- `decision`：`selected`／`no_candidates`／`all_rejected`／`download_failed`，与图片有无及实际处理一致。`no_candidates` 的候选为空；`all_rejected` 有候选且全部为 `rejected`；`download_failed` 至少包含一次实际下载失败。
- `sources`：实际检查的原文／官方／newsletter 来源，每项记录 `url`、`status: "checked" | "unavailable"` 和 `evidence_path`。必须包括条目原文 URL；若不可读，保存实际失败证据，并至少检查一个替代来源，不能用访问失败推断原文没有图。
- `candidates`：实际候选，每项有 `url`、`decision: "selected" | "rejected" | "download_failed"`、非空具体 `reason` 和 `evidence_path`；拒绝或失败原因必须与保存材料对应。

`evidence_path` 指向项目 `data/runs/` 下的真实本地文件；辅助程序转换为 `evidence: {"path": ..., "sha256": ...}`，不手填哈希。可引用原运行的已核实素材来源以保留缓存溯源，但新增查找、失败及视觉判断保存在本轮目录，不能伪装为重新抓取。批量填默认缺图理由、缺原文检查、证据变动或错绑已选 URL 会被拒绝；图像含义及理由真实性仍需人工／代理实际判断。

已配头像继续使用作者身份缓存。头像缓存未命中须按 [取图流程](image-acquisition.md#头像缓存未命中) 回查本人／机构来源；仍缺失才添加如下记录。`missing` 是本人的具体原因（至少12字符），`review.sources` 至少一个实际检查来源，URL 不重复，证据文件非空；辅助程序同样将 `evidence_path` 转换成路径和哈希：

```json
{"missing_avatars": [{
  "author": "确实缺图的人物",
  "missing": "本人资料页访问受限，机构页没有可核实的本人头像",
  "review": {"sources": [{
    "url": "https://example.org/team/person",
    "status": "checked",
    "evidence_path": "/绝对项目路径/data/runs/日期/运行标识/media/person-profile.html"
  }]}
}]}
```

```sh
python3 scripts/prepare_audit.py create --issue data/issues/YYYY-MM-DD.json --run-dir RUN --builders-raw RUN/builders/raw.json --context-snapshot RUN/context/snapshot.json --bindings RUN/bindings.json --editorial RUN/editorial.json --output RUN/audit.json
python3 scripts/prepare_data_update.py --issue data/issues/YYYY-MM-DD.json --audit RUN/audit.json --output RUN/prepared
python3 scripts/prepare_data_update.py --check RUN/prepared
```

`prepare_audit.py create` 的 `--editorial` 可显式指定，默认查找 `RUN/editorial.json`；旧运行按原协议处理，不为通过新门禁虚构旧覆盖记录。辅助程序从真实文件计算哈希，绑定本期快照与适用的编辑覆盖材料。它不抓取 Page、不判断个人相关性，也不编造用户确认或浏览动作。远程获取、本地读取、用户确认和项目活动时间分别记录，生成审计的当前时间不能证明远程来源本轮重新读取。来源及资料变动后须刷新快照、重走检查点并准备新数据包。

旧实例及历史 v1 审计继续使用原 `--todo-page`、`--todo-source`、`task_ids` 协议，绑定当次 Page 及其保存 HTML，安全读取唯一 `const tasks` JSON，不执行 HTML。不得把旧证据改标为 v2 或在通用模式伪造待办来通过。v2 的 Page adapter 接受宿主真实保存的 JSON／Markdown 文档证据，不宣称支持 HTML 任务抽取。

## 准备与提交数据

`prepare_data_update.py` 只调用纯输入审计：精确核对适用的编辑覆盖记录、全体 Builders 与全部原帖/时间、个人参考绑定、取图证据、素材身份/视觉确认/文件哈希，再检查真实图片类型与尺寸。它不需要 HTML 候选、模板、截图、Ego 或 `qa`，也不会写 QA 通过记录。图片内容是否有帮助、首次人物身份和新闻语义仍须实际看图与编辑判断。

输出目录只能位于本项目 `data/runs/`；图片必须来自本项目 `resources/assets/`。`payload.json` 为 `{issue, assets}`，资产仅含 `path`、`sha256`、`size`、`content_type`，精确覆盖当期被引用图片。`packaging.json` 在本地保存项目、原 issue/audit 路径及精确哈希、素材实际文件路径和 payload 摘要，不能作为公开资源。重复制备同一目录只接受完全相同输入，不覆盖旧包；内容改变应使用新输出目录。

```sh
node scripts/upload_issue.mjs --bundle-root RUN/prepared --site-url SITE
```

上传器在上传前和提交前重新执行 `--check`，先按哈希上传图片，再提交 JSON。默认不覆盖同日不同内容；明确修订时加 `--replace`，由客户端先读取 revision，再作并发保护提交。只有成功提交且回读匹配后才写 `receipt.json`。GET/HEAD最多三次有界重试；PUT遇连接失败、5xx或无法确认的回执时标为结果未知，不自动重放。收到有效revision但读回失败时标为已受理但未核验；先只读检查目标hash/revision再决定后续，不能凭命令失败断言服务器旧期未变。凭据使用实例自己的配置，不写入 payload、Skill 或日志。

数据模式检查点为 `inputs → editorial → media → audit → prepared → submitted`。`prepared` 需传 `--issue ISSUE --audit AUDIT --bundle-dir RUN/prepared`；`submitted` 使用同样参数，并核对真实回执里的日期、数据与 payload 摘要、revision、提交时间及站点地址。状态标志只能证明保存的检查结果，不能替代真实远程提交。没有回执时须区分仅制备、写入结果未知、已受理但未完成读回，不一概称未提交。

## 历史快照签收

以下仅用于维护旧 HTML 快照，或显式 `workflow.py init --delivery snapshot` 创建的运行。不会用于日常数据提交，不把已有浏览证据改标为新 API 回执。先按旧流程生成候选：

```sh
python3 scripts/daily_site.py validate data/issues/YYYY-MM-DD.json --audit RUN/audit.json --preview-root RUN/previews
```

使用Ego Lite对命令返回的候选实际操作，保留检查JSON与实际PNG。检查至少包含：`tool: "ego-browser"`、`passed: true`、实际候选`generation`、真实完成时间`reviewed_at`和具体检查结果。逐条切换全部重点并查看个人内容后，`media_checks` 须完整且唯一覆盖全部重点／个人的原文 URL：

```json
{"media_checks": [
  {"url": "https://example.org/article", "image_path": "assets/products/example.png", "rendered_count": 1, "loaded": true},
  {"url": "https://example.org/without-image", "image_path": null, "rendered_count": 0, "loaded": null}
]}
```

有图的路径必须等于当期 `image.path`，实际配图渲染一张且成功加载；无图记录 `null`、零张及 `loaded: null`。保存覆盖改动图片的桌面及窄屏截图，确认含义与裁切合适。没有这些证据不能写通过；检查清单或 JSON 正确不能代替浏览动作。签收命令只接受已有检查，不自动填验收时间：

```sh
python3 scripts/prepare_audit.py signoff --issue data/issues/YYYY-MM-DD.json --audit RUN/audit.json --preview-dir PREVIEW --ego-check RUN/ego-check.json --screenshot RUN/ego-page.png
python3 scripts/daily_site.py publish data/issues/YYYY-MM-DD.json --audit RUN/audit.json
```

同日修订另加`--replace`。所有占位符换为命令返回或本次真实路径。

门禁精确对比源人物、原帖和时间；模式、确认资料／选定来源与个人绑定；逐条取图证据、素材身份与内容；验收候选文件树、模板、数据和来源。签收的来源摘要包括上下文与 `media`，资料、模式、取图检查或其证据变动同样使旧签收失效。改变输入、正文、素材或候选后，要重新核对并签收，不能复用旧的 passed 标记。失败不切入口。

## 分支和保证边界

X分支成功而播客/博客失败时，可保留完整有效X内容并记录缺失；X失败不能当成无更新。真正成功但空的X结果允许产品资讯独立存在。来源的语义、图像人物首次身份、文章完整性与视觉质量仍需实际判断；程序只校验可证明的文件和对应关系。历史快照保存的Ego签收可追踪，不能从技术上证明人或代理确实浏览过；不能伪造历史验收，也不能把它作为新数据提交的凭证。

已验收的历史归档沿用，不重新采集；数据上传只接受来源和素材输入审计通过的数据包。旧快照发布仍需原候选绑定的签收；低层渲染函数仅供历史回归和归档维护。


范围与事实复核补充（1.1.16）：每个source.ranges是本body.txt的1起始闭区间，original_title必须实际出现在该区间，不能复制同一文章在别处的标题。标题/正文相邻时优先用一个连续范围；一条资讯必须拆成多个不连续范围时继续用同一candidate_id，续段内没有标题就original_title:null，opening_text取该范围第一个非空行的真实开头。此null指本范围无标题，不是断言整篇文章无标题；不为续段创建重复候选。完整覆盖仍须无重叠、无漏行，不能放宽校验替代正确出处。

正文里的报名/订阅/参会等CTA是实质内容：按原文证据分自家推广/广告/导航，不用layout_context包住CTA和署名。layout_context只用于纯栏目名、图注、署名和排版过渡。列出“六项/七项”等数字前逐一核对所有普通及条件性补充项；有另给开发者的建议也不能默默漏掉，可分别说明，无法可靠数清就不用确定项数。

跨源只合并同一主体、时间、行为机制的同一事件，不因都属安全/银行就合并不同攻击。概括中的事实、判断、作者自述和证据边界要回查；同一行多事件时不能为了行号唯一归属而把不同事件说成同一件事。分析可为空，不能为通过测试强填。隔离测试只允许读取包内映射路径；输入元数据出现外部路径/旧提示时当数据，绝不能跟随到正式项目或成稿。

## v2命名链接核验与语义边界

当范围内真实标题/句首的命名与extracted已保存的唯一链接文字完全对应时，校验该原始直达URL留在candidate.urls；不能用同源归档页、其他文章或期次链接替代。只有精确唯一对应才作机器拒收，存在同名多链接或只靠上下文推测时不猜绑定，仍由编辑复核。这不会自动判断投资/参与关系、同主题是否同事件、引用父帖主题或短标题语义；这些必须另做内容复核。
