# 查单、操作和验收

前提是已读[通用规则](issues.md)及本人 `Multica.md`。以下命令均为按场景选用的独立示例。`S` 为技能绝对路径，`W` 为本人工作目录，当前路径保持在 `W`。示例名和任务号仅演示格式。脚本参数的文件和对象均应来自实际核实结果。

## 查事实，先决定应不应该做

```sh
python3 -B "$S/scripts/multica.py" projects
python3 -B "$S/scripts/multica.py" tasks --who me --json
python3 -B "$S/scripts/multica.py" scan --index 订单导出 导出明细 筛选结果
python3 -B "$S/scripts/multica.py" detail "$KEY"
python3 -B "$S/scripts/multica.py" relations "$KEY" "$PARENT" "$UPSTREAM"
python3 -B "$S/scripts/multica.py" resolve "$OWNER" --project "$PROJECT"
python3 -B "$S/scripts/multica.py" check-wait "$WAITING" "$UPSTREAM"
```

- `scan` 按页枚举可见任务，补充含已关闭项的全文检索。旧版读取列表正文。新版省略列表正文时，按服务端全文检索结果回读前 12 个候选，依据 coverage 和实际相关性逐项补读其余详情。`--index` 提供其余标题供人工核对。检查 `warnings`、总量、检索截断和相似项。有遗漏就缩小关键词、补查评论后再判断。零命中不能代替语义查重。
- `detail` 查描述、评论、订阅和当前正文版本，`relations` 查父子、项目、进度与两个方向的活跃依赖。只传有关的真实编号。若已明确安排今天执行，额外加 `--today` 检查漏改的状态。`check-wait B A` 在可见关系中检查 B 等 A 能否形成循环，建关系前还要读双方最新详情。多条新边逐条检查刚写入的结果。
- `resolve` 在指定企业和工作区内按准确名称或已核实的用户 ID 查人，返回可执行文件位置、账号配置、工作区 ID、用户 ID 和项目 ID。本人优先使用绑定的 `user_id`。同名先查所在项目与部门，无法唯一确认先问。本地身份 ID 不能从群昵称推导。用 `user_id`，别用成员记录自身的 `id`。
- 编辑前重新查一次同一编号、主责、项目、上下游和版本，确认期间无人改动。查相关项目资料、父单和评论，不遗漏原图或执行链接。已有新内容就比较后保留兼容变更，发生实质冲突先问。

## 准备命令

从核实过的 `resolve` 结果取 `M=cli`、`P=profile`、`WS=workspace_id`、`U=user_id`、`J=project_id`。本例用 Bash 参数数组处理路径和空配置。Windows 用 PowerShell 参数数组，或 Python `subprocess.run([程序,参数…],shell=False)`。不要把工具输出拼成可执行命令。当前工作区的自定义状态以 `issue-status list` 为准，先看本机帮助。旧版缺少子命令时先用平台支持的方式核实，不猜写入结果。

```bash
mc=("$M")
if [[ -n "$P" ]]; then mc+=(--profile "$P"); fi
mc+=(--workspace-id "$WS")
"${mc[@]}" issue-status list --output json
"${mc[@]}" issue get "$KEY" --output json
```

含正文或评论的 UTF-8 文件要放在当前目录之内的本次私有临时子目录。`BODY` 等变量用实际路径。动手前先检查正文，`--name` 可重复，列出已知相关人，提醒只是辅助，人工判断业务描述、可变内容和资料是否恰当。

```sh
python3 -B "$S/scripts/review_body.py" "$BODY" --title "$TITLE" --name "$OWNER"
```

退出 2 表示有需查看的行，0 行代表标题。人名、派工和排期移到字段，过程移到评论。误报如“按订单状态筛选”按真实业务判断。不可忽略隐私信息和临时链接。

## 只执行本次授权的变更

**新建。** 信息确认且查重通过后，按实际参数创建一项。负责人、项目、状态不可缺。父单主责见[分工判断](issues.md)。日期只传明确的字段。重要程度采用已核实的项目默认或当前要求，未指定时不凭空指定高优先级。每张任务重新组装参数。不要强制绕过重复保护。

```bash
args=(issue create --title "$TITLE" --description-file "$BODY" --assignee-id "$U" --project "$J" --status "$STATUS")
# 仅把本单已经核实的选项加进 args。没有值的选项整对省略。
# args+=(--priority "$PRIORITY" --start-date "$START" --due-date "$DUE")
# args+=(--parent "$PARENT" --blocked-by "$UPSTREAM")
"${mc[@]}" "${args[@]}" --output json
```

从结果的 `identifier` 或 `issue.identifier` 取得真实编号。无编号、超时或平台报重先查创建时间、创建者和内容，不再发一遍。先确认主责和父项关联再考虑下一步。

**父单订阅及拆单提醒。** 先读评论和子任务查重，确认父单由本人主责。`--watch` 只加订阅，`--ask` 只在同一条评论里真实提及并请对方建相应子单，两个动作可同时给同一个人。参数可重复。仅订阅时可以用于本人负责以外的任务，依然要确认有权操作。不能拿通讯录中的同名人顶替。

```sh
python3 -B "$S/scripts/handoff.py" "$KEY" --watch "$FRONT" --watch "$BACK" --watch "$REVIEWER" --ask "前端=$FRONT" --ask "后端=$BACK"
```

先检查预览里的人员与内容。用户已明确要求这些动作时在同一命令末尾加 `--apply` 执行，已经确认过的不再追问。未授权则只展示草稿。助手直接代建的部分不得再次请人拆。脚本按用户 ID 检查订阅、合并多端提及、核对原单、使用同一幂等键并回读。已有相关评论时先排除重复。部分成功或中断时重新查订阅和评论，仅补尚缺项。评论中正确链接格式为 `[@姓名](mention://member/真实用户ID)`。纯文字 @、订阅、读到消息和建好子任务不能互相替代。

**改现有任务。** 每行仅针对一个独立示例。仅改属性不带描述。正文变更用最新 `description_revision`，不能拿 `revision` 代替。发生冲突就重读并合并，不强刷版本号。不要用更新任务的操作意外启动智能体。

```bash
"${mc[@]}" issue update "$KEY" --assignee-id "$U" --project "$J" --no-start --output json
"${mc[@]}" issue update "$KEY" --status "$STATUS" --no-start --output json
"${mc[@]}" issue update "$KEY" --description-base-revision "$REV" --description-file "$BODY" --no-start --output json
"${mc[@]}" issue update "$CHILD" --parent "$PARENT" --no-start --output json
"${mc[@]}" issue update "$WAITING" --blocked-by "$UPSTREAM" --no-start --output json
"${mc[@]}" issue update "$WAITING" --remove-blocked-by "$UPSTREAM" --no-start --output json
"${mc[@]}" issue update "$KEY" --due-date "" --no-start --output json
```

前置真实阻塞整单时一并调整状态，等待未来步骤时可只设关系。最后一行只适用明确取消截止日。不要批量改掉子单时间或父单目标。

**进度。** 只记有依据的新事实。例如“12 月 28 日｜导出接口已合并，测试环境可以按状态导出。大文件下载还没验证。”以实际日期、环境和可核实证据为准。需要 @ 时先解析平台真实成员。每条独立评论生成唯一 `NONCE`，核查重试沿用原键。

```bash
"${mc[@]}" issue comment list "$KEY" --full --output json
"${mc[@]}" issue comment add "$KEY" --content-file "$NOTE" --idempotency-key "$NONCE" --output json
"${mc[@]}" issue subscriber list "$KEY" --output json
```

## 回读才算完成

用 `issue get`、`detail`、`relations`、`tasks --who` 等与操作前逐项对照。确认返回的工作区、编号、主责 ID、项目、标题、正文、资料、状态、优先级、可选日期、订阅实际生效、评论作者与提及、子单出现在正确父项、等待方的前置和上游的下游一致。原评论、附件和未要求变更的字段保持原样。调整属性时正文版本应保持不变。批量任务按单号保留短期处理清单，超时不重放。只对已经回读核实的部分回复“已创建、已更新或已提及”。
