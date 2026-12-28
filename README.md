# 工作统筹助手 · coordinate-work

面向个人和团队负责人的 Codex Skill。用 Multica 管理任务，用钉钉核对讨论和发送通知，用飞书查阅需求和排期。可以先问“今天我该做什么”，也可以让助手把群里的一条需求整理成可分工、可验收的任务。

## 安装

在 Codex 里发送以下内容即可安装。

> 请从 https://github.com/ZeWu-Tao/coordinate-work-skills 安装子目录 `skills/coordinate-work` 里的 Skill。已有同名版本时先保留本地私有配置和工作记忆，检查完成后告诉我。

也可以克隆仓库，把 `skills/` 下的 [coordinate-work](skills/coordinate-work/) 文件夹完整复制到个人 Skills 目录，保留里面的文件结构。默认路径是 `~/.codex/skills/coordinate-work/SKILL.md`。旧版本的 `assets/private/` 不在仓库中，更新时注意保留。

### 首次使用

在本机创建一个单独的个人工作目录，在 Codex 中打开它，再新开会话发送下面这句话。

> 使用 $coordinate-work 初始化工作统筹。检查三套工具，缺的帮我装好。完成后看看我今天有哪些任务，先不改任务、不发消息。

脚本需要 Python 3.9 或更高版本。助手会检查三套命令行工具，缺失时尝试下载安装。首次登录时，用本人的企业账号在官方界面确认授权。如果企业限制软件安装或访问，需要管理员开放对应能力。

接着说明自己的岗位、负责范围、常用群和联系人。重点关注的群或同事可以不设。助手会按产品、研发、测试等不同岗位询问相关问题。以后从同一工作目录继续，个人偏好由本地 `AGENTS.md` 索引管理。

### 飞书应用怎么接入

**公开仓库不包含企业应用凭据。** 如果电脑上已经配置过公司的飞书 CLI，可以直接复用。存在多个配置时，先确认要使用哪一个。

首次接入的电脑可由管理员单独部署应用配置。按[空白配置模板](skills/coordinate-work/assets/feishu-app.example.json)在仓库外创建仅本人可读的文件，填写应用信息，将环境变量 `COORDINATE_WORK_FEISHU_CONFIG` 设为该文件的绝对路径。也支持在已安装的技能目录内配置 `assets/private/feishu-app.json`。不要把密钥或含密钥的安装包上传到 GitHub。

配置就绪后，助手会准备应用、检查缺少的权限并生成个人授权链接或二维码。文档操作使用员工本人身份，新建或上传后可核对所有者。详见[接入和授权](skills/coordinate-work/references/access.md)。

## 常用说法

| 可以这样说 | 助手会做什么 |
| --- | --- |
| 今天我有哪些事要跟进？ | 查看本人任务、截止时间和卡点 |
| 这个需求给谁做合适？ | 对照同期工作和依赖给出建议，等待派单指令 |
| 把刚才交付群说的需求和飞书原型对一下，帮我建任务 | 先查重。需要多人参与时先核实各端分工 |
| 接口已经自测通过，帮我在原单下更新一下 | 核实相关任务和已有记录，把进展写到评论 |
| 以后不再关注这个群，任务按项目展示 | 更新本地偏好，保持平台群聊和订阅不变 |

任务正文只写需求和验收，人员、排期、优先级、状态和依赖使用对应字段。助手会区分草稿、建议、执行和通知，明确要求发送后才对外发消息。

## 规则和验证

- [技能入口](skills/coordinate-work/SKILL.md) · [岗位和本地记忆](skills/coordinate-work/references/onboarding.md)
- [任务规范](skills/coordinate-work/references/issues.md) · [操作与验收](skills/coordinate-work/references/operations.md)
- [群聊与文档](skills/coordinate-work/references/channels.md) · [个人与团队汇报](skills/coordinate-work/references/reports.md) · [只读卡片](skills/coordinate-work/references/cards.md)

在仓库根目录运行离线测试。测试使用虚构数据，不需要真实账号，不会创建任务或发送消息。

```sh
python3 -B -m unittest discover -s tests -v
```
