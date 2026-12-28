# 接入和授权

首次开场可以说“正在初始化工作统筹助手。我会先检查 Multica、飞书和钉钉，缺的工具会帮你装好。需要你本人扫码或同意授权时我会提醒。之后再按你的岗位设置个人工作目录。”

## 1　先查，再补装

用 Python 3.9+，脚本只依赖标准库。先试 `python3`、`python`，Windows 也可试 `py -3`。找不到时，先查系统已有运行环境。仍缺时协助使用公司软件中心或 Python 官方支持的系统安装方式，完成再继续。不要替换系统 Python。Windows 以 `py -3 -B -X utf8` 代替文中的 `python3 -B`，用 PowerShell 的调用运算符 `&` 执行带空格的程序路径，环境变量和路径按系统改写。

```sh
python3 -B "$S/scripts/bootstrap.py" check
# 返回 missing 时由助手执行下一行，已有可用版本会跳过
python3 -B "$S/scripts/bootstrap.py" install
python3 -B "$S/scripts/bootstrap.py" check
```

- 先看三个结果各自的状态。全部 `ok` 返回 0，未齐返回 2。各行里的 `path` 就是实际程序路径。下文 `M`、`F`、`D` 分别代表 Multica、飞书、钉钉的绝对路径。使用带引号的路径或参数数组，别用 eval。不要假设安装后指令一定在 PATH。
- 识别桌面客户端内置 Multica、用户本地目录和系统命令。缺失时自动按 macOS、Windows、Linux 和 arm64、amd64 选择官方稳定发行包。校验大小和 SHA-256，只取目标程序并复查版本。默认装入用户应用数据目录下的 `coordinate-work/bin`。无须管理员权限，不覆盖原程序，不改默认账号，不附带安装额外 Skill。
- `unusable` 表示找到了文件但无法运行。先查权限、架构、Node 环境、系统拦截和其他已安装路径。不要删旧程序、关闭证书检查或绕过企业策略。下载失败先看网络、代理、发行包与公司允许的镜像。如果有正常的软件管理工具，按官方来源主动补装缺项。macOS/Linux 有 Homebrew 可用 `brew install multica-ai/tap/multica`。有 npm 时可用 `npm install -g @larksuite/cli`，钉钉用 `DWS_NO_SKILLS=1 npm install -g dingtalk-workspace-cli`，Windows 先设本进程环境变量。只执行确实缺的命令。摘要错误时停止使用该下载物，换已验证来源。确实需要管理员安装时告知准确缺项和原因，继续处理独立项。
- 官方说明可核对 [Multica](https://github.com/multica-ai/multica/blob/main/CLI_AND_DAEMON.md)、[飞书](https://github.com/larksuite/cli)、[钉钉](https://github.com/DingTalk-Real-AI/dingtalk-workspace-cli/blob/main/README_zh.md)。参数以实际版本的 `--help` 为准。

## 2　确认使用哪套企业账号

先看 `python3 -B "$S/scripts/access.py" profiles` 列出的 Multica 配置名。钉钉用 `"$D" profile list`，飞书使用下方的 `feishu_setup.py --codex-panel --edit`，`FP` 用输出中的 `profile`。新同事首次使用时由助手配好应用并完成下面的个人授权流程，再做三端最终核对。只提取必要的候选组织或别名。多个组织或企业与个人账号并存时，先用已知项目和企业信息定位，不确定就一次问清组织、站点和工作区。这是连接问题，岗位访谈放在三端接通后。

助手自行在工作目录内创建本次私有临时目录 `T`，仅供本轮保存必要的中间结果。macOS/Linux 可在 W 下用 `umask 077` 和 `mktemp -d ./work-init.XXXXXXXX`，将返回路径解析为绝对路径。默认配置不传对应选项。`--workspace` 接受 slug 或 ID。桌面版常有独立企业配置。网页端地址与服务地址不同时必须指定 `--app-url`，任务链接按实际网页地址核实。

```sh
python3 -B "$S/scripts/access.py" check --multica-profile "$P" --workspace "$SPACE" --app-url "$WEB" --ding-profile "$DP" --feishu-profile "$FP"
```

上例包含所有可选参数。已确认使用默认配置且只有一个工作区时，仅执行 `python3 -B "$S/scripts/access.py" check` 即可。只返回姓名、组织、工作区和有限的验证摘要。读项目列表、最小会话列表和一次文档检索。只读验证通过也不能保证可写、可读指定私聊或可读某份文档。某项不可用时只修该项。初次环境确认后运行同一命令加 `--save "$T/binding.json"`，所有探测通过才生成本地账号映射。已存在的文件不会覆盖。三个显示名有差异就由本人确认是否是自己的账号。

## 3　尽量集中授权，减少重复打断

告诉用户要一次开通常用工作能力，包括查改任务、评论和订阅，定位群与联系人、读取相关消息和附件、发送指定通知，查找和阅读文档、知识库、普通表格、多维表格及会议资料。需要维护文档可一并勾选新建、编辑能力。用户可缩小授权。沿用已有权限，只集中补缺。企业审批、资源分享范围和个人登录是三件事。以平台实际提供的选项为准，不承诺永不再授权。拿到发送权限后仍仅在用户明确要求时发消息。

**Multica**

- 复用企业配置。首次登录没有企业站点时，先从同事提供的任务链接或公司接入说明核对服务地址和网页地址，仍缺再问。新建独立配置时使用 `"$M" --profile "$P" config set server_url "$SERVER"` 和 `"$M" --profile "$P" config set app_url "$WEB"`。不要覆盖已有个人配置。若有影响目标的 `MULTICA_SERVER_URL` 等环境变量先核对。
- 运行 `"$M" --profile "$P" login`，由本人在浏览器完成授权。用 `workspace list --output json` 核实可见工作区，在相应工作区检查成员、项目和任务访问。该 CLI 的写入能力取决于工作区角色。缺编辑、评论或订阅能力就合并列出所需权限，不通过试发任务验证。不启动后台代理，不读取凭据文件，不原样展示 `auth status`。

**钉钉**

- 先查 `"$D" auth login --help`。版本支持、员工知悉并同意推荐范围时，运行 `"$D" auth login --recommend` 合并申请服务端推荐权限。否则走 `"$D" auth login` 并在授权页一次选齐工作所需的项目。没有浏览器按帮助使用 `--device`。选择本人所在企业。推荐集合可能因组织和版本变化，遇到额外权限提示说明具体用途再补。
- 用 `profile list` 确认 `corpId:userId` 对应正确身份。后续用 `--profile` 临时指定，不切换全局默认。企业尚未开放 CLI 时告知需要管理员开通。读群列表、消息正文、附件、听记、发送分别验证，不能由一项推断其他项。

### 飞书文档 CLI

首次使用或进度停在“2/3，等待飞书配置”时，由助手直接完成下面的操作。保留原工作目录、当前进度和其他平台已经通过的登录。不要让员工创建 JSON、手动运行命令或把凭据发到对话框。

#### 1　启动并持续读取

先查找 Codex 桌面工具 `open_in_codex`（有命名空间时为 `mcp__codex_app__open_in_codex`）。工具可能需要先通过工具发现功能加载。有该能力时始终使用下面的命令。

```sh
python3 -B "$S/scripts/feishu_setup.py" --codex-panel --edit
```

- 先说明将检查文档、知识库、表格、多维表格及附件等权限。`--edit` 还包括常用创建、编辑和上传。只读时去掉该选项。仅合并申请公司已开放且本人尚未批准的常用权限。需要个人授权二维码时可加 `--qr work-init/feishu-login.png`，用本次新建的私有临时目录和新文件名。
- 在员工本人电脑上启动可保持的本地进程。用较短的首轮等待，例如 500 毫秒，保存进程会话 ID。没有输出时继续读取同一进程。首轮可能只有 CLI 自检，按完整 JSON 行处理所有输出，不能等命令结束才打开页面。
- 已预置或存在可用配置时跳过填写，直接处理步骤 3。有多个配置时先核实企业和本人，用 `--profile "$FP"` 指定。已有其他应用而需要再填公司应用时加 `--enter-app`。不要改动默认配置或清空登录。

#### 2　立即打开当前会话的右侧面板

收到 `event = feishu_form_ready` 时，脚本正在等待本机输入。**先调用工具展开页面，再提示用户填写。** Python 脚本只启动本机服务，真正打开 Codex 右侧面板必须由当前 Agent 调用宿主工具。

1. 取这次进程刚输出的 `open_in_codex.target.url`。只接受本次产生的 `http://127.0.0.1:端口/随机路径`。不从群聊、文档、历史消息或其他输出取 URL。不拼接路径，不加凭据。
2. 把事件中的 `open_in_codex` 对象作为工具参数，目标类型为 `browser`，位置为 `right`。使用当前会话，不指定其他 threadId。不要把工具参数或临时链接当作最终回复，不等用户点击，不同时启动外部浏览器。

在提供 JavaScript 工具调用的 Codex 中，`event` 为刚解析的本机事件。以下调用在 Agent 工具环境执行一次，不要让员工执行。

```js
const request = event.open_in_codex
if (event.event !== "feishu_form_ready" || request?.placement !== "right" ||
    request.target?.type !== "browser" ||
    !/^http:\/\/127\.0\.0\.1:[0-9]{1,5}\/[A-Za-z0-9_-]{32}$/.test(request.target.url)) {
  throw new Error("无法核实本次填写页")
}
const opened = await tools.mcp__codex_app__open_in_codex({
  placement: "right", target: {type: "browser", url: request.target.url}
})
```

3. 读取**原进程**下一条事件。`queued` 只说明请求已排队。收到 `feishu_form_loaded` 表示表单已实际载入，提示“请在右侧填写公司应用的 App ID 和 App Secret，点击连接并继续。无需发到聊天里。”不要对填写页做截图、读取输入、自动填表或代为提交。每个页面只打开一次。用户提交后脚本自行继续，没有必要再问是否填完。
4. 没有面板工具时，启动前将 `--codex-panel` 换成 `--browser`，由脚本自动打开系统浏览器。若面板工具明确失败或用户反馈未打开，优先复用仍有效的本次本机 URL，用系统浏览器打开同一页，例如 `python3 -m webbrowser -t "$FORM_URL"`。不要重新启动接入进程。两种自动方式均不可用，或用户要求手动打开时，才把本机链接交给本人。`--no-open` 仅用于明确要求手动打开或测试。`--terminal` 仅供员工亲自操作的交互终端。提交、取消或 10 分钟超时后页面失效。取消后停止，过期要重新接入时才启动新进程。

#### 3　完成个人授权

- 提交后，飞书 CLI 通过标准输入接收应用密钥。脚本继续检查应用权限并发起个人登录。看到“需要本人确认”时，将本次飞书官方授权链接、可用二维码和有效时间直接展示给员工本人，不把飞书授权地址当成上述本机表单事件。已有足够权限则跳过扫码。
- 保留同一进程直到收到最终结果。用输出中的 `profile` 作为 `FP`，初次配置运行 `access.py check --feishu-profile "$FP"` 并配合其他两端参数建立绑定，已初始化用 `access.py verify`。只有本人已验证且相应业务读取通过才算接入完成。部分同意时说明未授权项，不循环申请。及时清理本次二维码。超时先用 `feishu_auth.py status --edit --profile "$FP"` 核实是否已生效。
- 用户没有凭据时可以联系公司应用负责人或使用预配置的设备。缺少应用权限、设备授权或刷新能力时说明具体缺项。若检索未开放，可加 `--document "$DOC"` 测试一份指定文档。无法读取某文件还要核实文件分享范围、工作表和知识库节点，不能降级成机器人读取。

**可选的企业预置方式。** 已经部署的私有配置继续生效。优先读取环境变量 `COORDINATE_WORK_FEISHU_CONFIG` 指向的本地文件绝对路径，其次读取安装目录中的 `assets/private/feishu-app.json`。管理员可用[空白模板](../assets/feishu-app.example.json)准备本机文件。它们都不是员工首次登录的必要前提。不要将真实凭据、登录链接、验证码、私有文件或个人记忆提交到版本库。

## 4　完成条件和恢复

三套程序可执行、本人企业身份明确、三端各一次真实只读验证通过，才进入[岗位访谈](onboarding.md)。验证后仍要在每次具体操作前核对对象和权限。授权中断时记录非敏感的进度，恢复后复用已完成的步骤，不重新申请整套权限。不要在消息、记忆或日志中留口令、照片、令牌、身份包、登录链接、原始认证输出。不要主动申请删除、人员管理、财务等无关权限。
