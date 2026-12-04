# ios-agent

让 AI agent 操作这台 **iPhone 12 / iOS 15.4.1**，不越狱。
Windows 全程可用，不需要 Mac。

```
iPhone ──USB──> go-ios ──> WebDriverAgent(8100) ──> agent
                  │
                  └──> 截图 / 开发者镜像 / 装包 / 日志
```

| 组件 | 干什么 |
| --- | --- |
| `go-ios` | 和手机通信的总线：装包、挂镜像、拉起 WDA、转发端口 |
| `WebDriverAgent` | 装在手机上的"手和眼"，听 8100 端口 |
| `pymobiledevice3` | 排障手电筒：不依赖 WDA 的截图、日志、文件 |
| `Sideloadly` | 给 WDA 签名（免费 Apple ID，7 天有效期） |
| `mcp/server.py` | 把这些能力包装成 MCP 工具给 agent 用 |

## 这台机器的实际状态

```
设备      iPhonesgl / iPhone13,2 / iOS 15.4.1 (19E258)
UDID      00008101-000D29C41151003A
WDA id    com.facebook.WebDriverAgentRunner.xctrunner.Q2C9U5CQWJ
```

Sideloadly 会在原 bundle id 后面追加开发者团队 ID，**换机器或重签后这个值会变**，
用 `ios apps` 重新查（见下方"排障"）。

## 日常启动

```powershell
# 起链路：挂镜像 + 拉 WDA + 转发 8100
.\scripts\serve.ps1 -BundleId com.facebook.WebDriverAgentRunner.xctrunner.Q2C9U5CQWJ

# 检查
.\scripts\check.ps1

# 不开 WDA 直接截图（排障用）
.\scripts\shoot.ps1 -Open

# 防止屏幕空闲变暗（可选）
python scripts\keepawake.py            # 每 25 秒在导航栏空点一下
```

`serve.ps1` 打印 `WDA 就绪: http://127.0.0.1:8100` 就成了。

**手机重启后必须重跑 `serve.ps1`**（开发者镜像是会话级的）。

## 接 agent（MCP）

```powershell
python -m pip install -r mcp\requirements.txt
```

在 MCP 客户端里注册（OpenCode 为例，`opencode.json`）：

```json
{
  "mcp": {
    "ios": {
      "type": "local",
      "command": ["python", "D:\\杂物间\\ios-agent\\mcp\\server.py"],
      "enabled": true
    }
  }
}
```

工具一览：

| 工具 | 作用 |
| --- | --- |
| `ios_status` | WDA 是否在线 |
| `ios_restart` | **WDA 卡死时重启整条链路**（杀进程 → 挂镜像 → 起 WDA → 转发端口） |
| `ios_screen` | 截图（图片坐标 = 点击坐标） |
| `ios_elements` | 列出带文字的控件和中心坐标（文字截断到 38 字） |
| `ios_screen_text` | **当前屏幕的完整文字**（不截断、带坐标、可选隐藏元素） |
| `ios_tap` | 按文字或坐标点击（越界坐标会被拒绝） |
| `ios_swipe` | 滑动 |
| `ios_type` | 输入（ASCII） |
| `ios_paste` | 写剪贴板（中文，约 6–20 秒；之后长按目标框选「粘贴」） |
| `ios_paste_into` | **一步把中文粘进输入框**（自己定位 → 粘贴 → 校验），`send=True` 顺手点发送 |
| `ios_send` | **发一条消息（中英自动选路径）并默认等回复**，一条调用搞定 |
| `ios_launch` / `ios_home` / `ios_apps` | App 生命周期 |
| `ios_actions` | **一次调用连做多步**，省掉来回开销 |
| `ios_wait_for` | 等某段文字出现（比 sleep 可靠） |
| `ios_wait_reply` | **等 AI 回复生成完并返回回复正文**（省一次 ios_elements） |
| `ios_toggle` | **读 / 切换「深度思考」「智能搜索」**（元素树没状态，靠图标颜色判断） |
| `ios_policy` | 查看当前访问限制 |

### 访问限制

`mcp/policy.json` 决定 agent 能碰什么，改完立即生效（每次调用重新读）：

| 字段 | 作用 |
| --- | --- |
| `mode` | `allowlist`（只放行白名单）或 `denylist` |
| `allowed_bundle_patterns` | 白名单，只在 allowlist 模式下生效 |
| `blocked_bundle_patterns` | 按正则禁 App（`bank` 会匹配所有银行类） |
| `blocked_bundle_exact` | 精确禁用某个 bundle id |
| `dangerous_action_texts` | 点击目标含这些词就拒绝（转账、支付、抹掉…） |
| `blocked_screen_phrases` | 界面出现这些词时拒绝一切操作（放破坏性内容） |
| `sensitive_input_phrases` | 界面出现这些词时只禁止自动输入（验证码/密码） |
| `allow_secure_text_input` | 是否允许往密码框输入，默认 `false` |
| `alert_safe_buttons` | 系统弹窗里只允许点这些否定项 |
| `app_rules` | 按 App 的单独规则（`only` 白名单词 / `blocked_texts` 子串 / `blocked_exact_texts` 精确） |
| `aliases` | 好记的名字 → 真实元素名（收藏表情是哈希文件名） |

被拦截时工具会返回 `⛔ 已拦截：...`，agent 能看懂但做不到。
临时自己调试可以 `$env:IOS_ALLOW_UNSAFE="1"` 整体关闭（别长期开着）。

### 看课脚本

```powershell
python scripts\watch_course.py --lesson 3.1
```

流程：启动知到 → 进课节 → 处理流量确认 → 盯进度 → 卡住自动点播放 → 播完退出。

退出码：`0` 播完 / `2` 遇到答题（脚本不猜，交给 agent）/ `3` 超时。

实测限制：播放器**没有倍速**；切后台会暂停；播放键只在暂停态出现。

### 联系人规则

`policy.json` 的 `contact_rules` 定义了每个联系人怎么对待：

| 联系人 | 规则 |
| --- | --- |
| 🐟145†0r / Pitestr | 主人本人，随时可发 |
| 忏 | 朋友，优先级低于主人任务；**只在当前任务完成后回复**；可发文字和表情；隐私/原则问题礼貌拒绝；请求不明确先问主人 |

这条是行为约定，代码只能保证"能发给谁"，"什么时候该发"要靠 agent 自己判断。

### 回复额度（非主人联系人）

`mcp/budget.py` 按"**每个联系人每天最多回复 N 次**"限流，默认 **80 次/人/天**，0 点重置。

```powershell
ios_budget                        → 今天各联系人的次数
ios_budget("忏2.0...")           → 单个人
```

**计数是自动的**：在非主人会话里按回车发送（或点「发送」）时，
`ios_type` / `ios_tap` 会自动 +1，并在返回里带上 `（今日 3/80 次）`。
不需要再手动记账（`ios_budget_charge` 只用于人工补录）。

到 80 次后，`ios_type` 在**该联系人的会话**里直接返回：

```
⛔ 「忏2.0之妈妈你忘记我了吗」今天已回复 80 次，达到每日上限 80，不再回复。
```

主人会话不受限制。上限可用环境变量改：

```jsonc
"environment": { "IOS_REPLY_LIMIT": "80" }
```

### 自动巡检

`QQ 私人消息巡检` 自动化每 20 分钟跑一次，**发到独立的子会话**（不是这个长会话），
避免每次都重读几十万 token 的上下文。

无未读直接退出；有「忏」的消息才进会话，按联系人规则回复，额度满了则只读不回。

成本对比（deepseek-v4.1-flash 实测）：

| 方式 | 每次巡检 | 72 次/天 |
| --- | --- | --- |
| 发到主会话（旧） | ~¥0.08 | ~¥5.6 |
| 独立子会话（现在） | ~¥0.01–0.03 | ~¥1–2 |

主会话上下文已经到 60 万 token，每步都要重读一遍缓存，这是旧方案贵的原因。

### 宏（常用流程一键回放）

`macros/*.json` 里存步骤，`ios_macro` 一次执行完：

```python
ios_macros()                                  # 列出
ios_macro("settings-about")                   # 设置 → 通用 → 关于本机
ios_macro("qq-chan-send", text="到点提醒你")   # @@TEXT@@ 会被替换
```

实测 `settings-about`（6 步）6.6 秒跑完，省掉 5 次模型往返。

步骤语法和 `ios_actions` 一致：`launch / tap / type / swipe / home / wait`。
新增宏只要往 `macros/` 丢一个 json，不用重启。

### 元素优先

MCP 启动时会带一段 instructions，提示模型：

- 先 `ios_elements` 拿文字和坐标，再 `ios_tap(text=...)`
- 截图只在元素树为空或纯图形界面时用
- 连续步骤用 `ios_actions`，等待用 `ios_wait_for`

原因是截图一张约 1000–1500 token，元素树只有它的 1/2，而且不会有"看图猜坐标"的误差。

### 怎么“看到”屏幕上的字

不是截图识别，是读 **iOS 无障碍树**（`GET /session/{id}/source` 拿整棵 XML）。
WDA 一连上，Flutter 也会把文字填进语义树，所以 DeepSeek 的正文、按钮、键盘都能读到。

```python
ios_elements()                        # 扫一眼：文字截断到 38 字，跳过隐藏元素
ios_screen_text()                     # 读全文：不截断、带坐标、从上到下
ios_screen_text(include_hidden=True)  # 连滚出屏幕但还在树里的内容
```

两者区别：

| | `ios_elements` | `ios_screen_text` |
| --- | --- | --- |
| 文字长度 | 38 字截断 | 完整 |
| 隐藏元素 | 默认跳过 | 可选包含 |
| 只看 `name`/`label` | 是 | 否，`value` 也读 |
| 用途 | 找按钮、拿坐标 | 读正文、核对内容 |

坑：滚出屏幕的内容在树里标 `visible="false"`，正文和坐标都还在，
`ios_elements` 默认会把它过滤掉——翻页后看不到内容就是这个原因。

### 一条命令发消息：`ios_send`

```python
ios_send("用一句话说说清晨的街道。")     # 中文：粘贴 → 发送 → 等回复
ios_send("One short sentence about the sea.")  # 英文：键盘 → 发送 → 等回复
ios_send("...", wait=False)                # 只发不等
```

内部按内容自动选路径（纯 ASCII 走 HID，含中文走剪贴板），并做这些事：

- 定位输入框 → 点开 → **确认键盘真的起来了**（没起来就重试，绝不盲目发 HID）
- 框里有残留文字先**清掉**，否则新消息会接在旧的后面
- 打字 → 找「发送」→ 点掉 → **确认框已空**才算成功
- 失败时只报错，**不重试发送**（重试可能把同一条发两遍）
- 默认接着 `wait_reply`，把回复正文一起返回

实测：

| 消息 | 总耗时 |
| --- | --- |
| 英文 "one short sentence about the sea" | 21.3s（含等回复 6.7s） |
| 中文 "用一句话说说清晨的街道" | 26.8s（含等回复 7.2s） |
| 主屏（没有输入框） | 立刻返回「没找到输入框」，不会乱点 |

**残留自愈**：先在框里打 `LEFTOVER SHOULD BE CLEARED` 不发送，再 `ios_send("One word: morning or evening?")`，
结果对话里只有后一句，残留被清掉了。

### 发消息与等回复

英文走 HID（快），中文走粘贴（唯一可行）：

```python
ios_tap(text="发消息")          # 先点输入框，确认键盘起来
ios_type("One sentence about rain.")
ios_tap(text="发送")

ios_wait_reply()               # 等回复，直接把内容返回
```

`ios_wait_reply` 的判断依据：生成时 DeepSeek 会显示一个 **「正在思考」** 按钮，
结束就变成「已思考（用时 N 秒）」；没开深度思考的回复没有这个按钮，
再看文字是否连续两次快照完全一致。

返回值里带回复正文和字数，所以不用再 `ios_elements` 读一遍：

```
已回复（6.8s，62 字）：Snow is silence made visible, falling slowly over everything.
```

长回复也照常返回，默认最多 4000 字（`max_chars` 可调），超了会注明总长度：

```
已回复（28.8s，2276 字）：**The 11:47** …
```

实测（英文会话，开了深度思考）：

| 请求 | 回复长度 | 等待 |
| --- | --- | --- |
| one sentence about snow | 62 字 | 6.8s |
| one sentence about the moon | 71 字 | 8.0s |
| 250 词灯塔故事 | 1244 字 | 14.6s |
| 400 词夜车故事 | 2276 字 | 28.8s |
| 300 词夜间图书馆 | 1647 字 | 14.7s |
| 中文 800 字《雨天修伞人》 | 988 字 | 44.6s |

长回复的正文**逐字一致**（比对过开头和结尾），没有截断也没有提前返回。
中文长回复同样可以（988 字的故事一次读全）。

**基线的坑**（踩过两次）：判断“有没有新回复”要和**发送前**的指纹比。
如果基线是在回复已经出现之后才取的，就会永远认为“没有新回复”，一直等到超时。
所以：

- `ios_send` / `ios_paste_into(send=True)` 在点「发送」**之前**记下指纹（`_last_send_base`）
- 随后 5 分钟内调用 `ios_wait_reply` 会自动用它（且只用一次）
- 万一基线还是不对，最多 40 秒就返回「没检测到新回复」+ 当前最新一条，不会干等到 120 秒

**单字回复**：回复只有一个字（比如问"晴还是多云"答「晴」）也算正文，
筛选时不能按"长度 ≥2"过滤——之前就是因为这个把回复漏掉了。

发下一条之前一定要等这个，否则「发送」按钮还是「停止」，点了没反应。

**回复正文怎么认出来的**（不这么做会张冠李戴）：

| 元素 | 位置特征 |
| --- | --- |
| 用户消息 | 右对齐窄气泡，`x≈89–135`，宽 219–297 |
| AI 回复 | 左对齐，`x≈24`，**宽≈342** |
| 深度思考的推理 | 宽 0、高 0（不可见） |
| 输入框 / 免责声明 | `y>690` 或 `x=0, w=390` |

只要按「`x≤30` 且 `300≤宽≤350`」筛，并且要求签名**和发送前不一样**（避免返回上一条回复），
就不会把用户自己说的话、推理过程当成回答。

### 开关（深度思考 / 智能搜索）

这两个开关在元素树里**没有任何状态属性**，只能看图标颜色（开=蓝 `≈(206,220,250)`，关=灰 `≈(210,210,210)`）：

```python
ios_toggle("深度思考")          # 只读 → 「深度思考」当前是 关
ios_toggle("深度思考", True)    # 关→开
ios_toggle("智能搜索", False)   # 开→关
```

已经是目标状态就不点；点完会再截一次图复查。

实测两个都能自由开关，且真实生效：开深度思考后问概率题，回复里出现「已思考」，
答案 `9/14` 正确；关掉后再问就不带思考过程了。

### 坐标与焦点（两个会把 WDA 弄挂的坑）

**① 坐标是逻辑点，不是截图像素**

iPhone 12 的逻辑尺寸是 **390×844**，截图是 **1170×2532**（3 倍）。
照着截图填 `(432, 1699)` 这种数，点其实落在屏幕外——**不报错、也不生效**。

现在 `ios_tap` / `ios_longpress` / `ios_swipe` 都会先查边界：

```
⛔ 坐标 (432, 1699) 超出屏幕 390×844，点了也不会生效。
WDA 用的是逻辑点；截图是 3 倍像素（1170×2532），照截图填的数要除以 3。
```

**② 没有焦点就发 HID 按键，会把 WDA 拖死**

点偏之后输入框没拿到焦点，这时 `ios_type` 发按键，WDA 会一直等，最后整体无响应
（表现是所有调用 `Read timed out`，重启才能救）。

所以 `ios_type` 现在先验焦点：**软键盘在**，或**有 focused 的文本控件**。都没有就直接拒绝：

```
⛔ 当前没有输入焦点（软键盘没弹、也没有 focused 控件）。
   这时候发 HID 按键会一直等，最后把 WDA 拖死。
   先 ios_tap(text="发消息或按住说话") ... 确认键盘弹起来再输入。
```

**③ 真挂了怎么办**

```
ios_restart
```

杀 `ios.exe` → 重挂开发者镜像 → 拉起 WDA → 转发 8100，约 20–60 秒，等到 `ready` 才返回。

> 踩坑一：`scripts/serve.ps1` 之前是 UTF-8 **无 BOM**，用 Windows PowerShell 5.1
> （`powershell.exe`）调用会把中文读成乱码，直接语法报错；`pwsh` 没这个问题。
> 已经改成带 BOM，两种 PowerShell 都能跑。
>
> 踩坑二：**不要在 Python 里 `subprocess.run(serve.ps1, capture_output=True)`**。
> `ios runwda` / `ios forward` 是常驻进程，会继承父进程的管道句柄，
> `capture_output` 要等管道 EOF 才返回，等于永久挂住（实测卡死 5 分钟以上）。
> 所以 `ios_restart` 现在直接调 go-ios：`Popen` + `CREATE_NO_WINDOW` + 日志文件重定向。

### 中文输入（Flutter / DeepSeek）

结论：**DeepSeek 这类输入框写不进去，但能"粘贴"进去。**

| 路 | 结果 | 原因 |
| --- | --- | --- |
| `setValue` 写中文 | ❌ 卡死 WDA | 自定义输入框不接受程序化赋值，调用永久阻塞 |
| `/wda/keys` 打拼音 | ❌ 字面进去 | WDA 是文本注入，不经过输入法，`nihao` 就是五个字母 |
| `/wda/keys` 发 ⌘V | ❌ 字面进去 | 修饰键被当普通字符插进输入框 |
| `setPasteboard` | ❌ 无效 | 返回 200 但剪贴板没变（iOS 15 实测，`getPasteboard` 永远空） |
| **系统「粘贴」菜单** | ✅ | 长按输入框会弹 `粘贴 / 换行`，Flutter 也吃这个 |

所以走"先塞剪贴板，再粘贴"：

```python
ios_paste_into("这句是中文")             # 自己找输入框（推荐）
ios_paste_into("这句是中文", send=True)  # 粘完直接点「发送」
ios_paste_into("这句是中文", 195, 413)   # 知道坐标就直接给
```

不给坐标时会**先切回目标 App 再定位**：切 App 过程中键盘会弹起，输入框上下移动约 200pt，
提前量的坐标必然点空（这是"长按错位置、要重来一次"的真正原因）。
定位规则两条：先看有没有「发消息 / 说点什么」这类占位符，没有就取**最靠下、
高度不像整页正文**的那个输入控件。

`send=True` 会在校验通过后，**复用同一次读树的结**果找「发送」按钮点掉，
省掉"模型再想一下、再发一次 tap"的 2–4 秒。QQ 里会自动计入每日额度。

内部是：备忘录写入 → 全选 → 拷贝 → 回原 App → 点一下 → 长按 → 点「粘贴」→ 读回校验。
拷贝完会顺手清空那条中转笔记，所以下一轮只用做一次「全选」。

实测耗时（含校验和失败重试）：

| 正文长度 | 耗时 |
| --- | --- |
| 4–50 字 | ~15 秒 |
| 4–50 字 + 直接发送 | ~19 秒 |
| 235 字 | ~23 秒 |
| 470 字 | ~32 秒 |

规律是 **固定开销 ~14 秒 + 每字约 35 毫秒**。后者是 WDA 往备忘录里写字的速度
（`setValue` 在文本视图上是逐字打的，换成 TextField 也一样慢，实测 26ms/字）。
固定开销里 WDA 读一次界面树就要 1.4 秒，一条消息要读 3–4 次，这是硬成本。

只想先备好剪贴板（比如后面要粘贴到好几个地方）用 `ios_paste(text)`，之后自己长按点「粘贴」。

**踩坑记录**：

- 之前长按不出菜单，是坐标错了（按在 y=714，实际输入框在 y≈390~413），不是 Flutter 不支持
- 全是文字时，长按会选中一个词，菜单只有「剪切 / 拷贝」，**没有「全选」**；
  要按在**右侧页边距**（文字右边、输入框右边界的空隙），才会弹「选择 / 全选 / 粘贴」，而且跟文本多长无关
- iOS 会**吞掉第一次长按**——根因是 W3C `/actions` 手搓的按压在这个 WDA 版本上不可靠。
  改用 WDA 自带的 `/wda/touchAndHold` 后，实测每次都生效，这个坑就没了
- **坐标必须在切回目标 App 之后再量**：切 App 时键盘会弹起，输入框从 y≈727 移到 y≈413，
  用切换前的坐标长按会落在空白处，菜单根本不出来。原来的实现就是提前量的，所以"一半概率失败"
- 键盘是"点下去才弹"的情况，点击后要重新量一次位置（键盘弹出会把输入框顶上去）
- **收起的侧边栏还留在元素树里**，坐标在屏幕外（比如 x=507），自动定位会把隐藏控件当成输入框。
  现在定位器只接受落在 390×844 里的控件
- Flutter 里一个「文字」往往只是行里的标签，`/element/{id}/click` 有时不触发父级手势
  （侧边栏点会话标题会"点了没反应"）。现在按文字点会**改成按元素中心做真实触摸**，
  坐标越界时才退回元素 click
- 侧边栏展开时，它自己的「今天」分组名也符合回复的几何特征，会被 `_ai_texts` 当成回复；
  现在检测到侧边栏（有「关闭侧边栏」按钮）就直接返回空
- 想用「快捷指令」接管剪贴板：不行。WDA 的 `POST /session/:id/url` 在这台机器上唤出的是 **Siri**
  （返回 200，但 `https://` 和 `shortcuts://` 都弹 Siri 说"没听明白"），打不开 URL
- 先「全选」再 `setValue` 会**覆盖**选中内容，不用先删
- WDA 读超过 512 字的输入框会截断，粘贴后的内容校验对超长文本只能放宽
- 中转笔记拷完就清空，不会越积越多
- 主流方案里（Appium / idb / go-ios）都没有"发组合键"的接口，`mobile: keys` 只支持 iPad 17+，iPhone 上无法模拟 ⌘V
- 真·硬件键盘（BLE HID）确实能打中文、按 ⌘V，但那是给人按的，程序控制不了

### 并发与租约

多个会话共用一个 WDA 会话时，并发拉界面树会把 WDA 顶死（不报错，直接不响应）。
所以每个动作类工具都会先拿"手机租约"：

```java
phone.lease   {"owner": "pid1234", "expires": ts}
```

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `IOS_LEASE_TTL` | 90 秒 | 每次操作自动续租，进程被杀最多占用这么久 |
| `IOS_LEASE_WAIT` | 10 秒 | 拿不到时最多等这么久，然后报错 |

- 持有者进程**已退出**时立即接管（不等 TTL）
- 只读工具（`ios_status` / `ios_budget` / `ios_policy` / `ios_pause`）不占租约
- 拿不到时返回：`手机正被另一个会话使用（剩 N 秒），稍后再试`

所以同时开两个会话操作手机不会再把 WDA 弄挂，后到的那个会等 10 秒然后失败。

### 3 分钟追问窗口

回复完之后如果对方 3 分钟内又回，就继续在聊天框里接，而不是等 20 分钟巡检。

```powershell
python scripts\qq_follow.py --seconds 180
```

只读监听：每 6 秒数一次聊天气泡元素，数量变了就退出。

| 退出码 | 含义 | 下一步 |
| --- | --- | --- |
| `0` | 有新消息 | 截图读内容，回一条，**重新**等 3 分钟 |
| `1` | 3 分钟没动静 | 结束，交给 20 分钟巡检 |
| `2` | 不在聊天页 | 先回到会话 |

只要对方一直回，窗口就一直续；一旦安静 3 分钟就收工。

### QQ 只允许发消息

`app_rules` 里对 QQ 用了 `mode: "only"`，只放行：

```
🐟145†0r · Pitestr · 忏 · 发送 · 返回 · 消息 · 取消 · 表情 · 发消息 · 添加到表情
```

坐标点击在 QQ 里直接禁用（防止误触底部标签），频道/联系人/动态/钱包/通话全部拦。

发消息的完整流程（实测可用）：

```python
ios_actions([
  {"launch": "com.tencent.mqq"}, {"wait": 3},
  {"tap": "🐟145†0r"}, {"wait": 2.5},   # 从消息列表点联系人会先进资料卡
  {"tap": "发消息"}, {"wait": 1.5},      # 资料卡 → 聊天
  {"tap": "消息"}, {"wait": 1},          # 聚焦输入框
  {"type": "要发的内容"}, {"wait": 1},
  {"type": "\n"},                       # 回车 = 发送
])
```

注意：QQ 的发送键是**键盘上的 send**，不在元素树里，所以用回车发，不要去找"发送"按钮。
中文走 `setValue`，回车走 HID，两步分开调用才稳。

发 emoji 有两种方式：

```python
# 1) 直接当字符发（推荐，一步到位）
ios_actions([{"type": "收到啦 😊🌹👍"}, {"type": "\n"}])

# 2) 用 QQ 自带表情面板（面板打开时右下角会出现「发送」按钮）
ios_actions([
  {"tap": "表情"}, {"wait": 1.5},
  {"tap": "微笑"}, {"tap": "玫瑰"}, {"wait": 0.6},
  {"tap": "发送"},
])
```

面板打开时，`panel_markers`（最近使用/超级表情/收藏表情管理入口/群聊表情入口）命中后放行面板里的格子，
但 `panel_block_texts` 里的入口（语音/照片/拍摄/红包/更多功能）仍然拦。
用完记得再点一次「表情」收起面板，否则输入框不会弹出键盘。

**收藏表情（爱心 tab）**：自己"添加到表情"的图都在这里，元素名是哈希文件名
（如 `BB671D09E113CB8E71EBA62A4D938DF3.png`），不能靠文字找。两种用法：

```python
# 1) 在 policy.json 的 aliases 里登记，之后按别名点
ios_actions([{"tap": "表情"}, {"wait": 1.5},
             {"tap": "收藏"}, {"wait": 1},
             {"tap": "橘色狗"}])          # 别名 -> 哈希名

# 2) 直接 ios_elements 看位置，按坐标点
```

点收藏格子会**直接发送**，不需要再点「发送」。

**长按限制**：QQ 表情卡片的"添加到表情"用 WDA 合成长按触发不了（自定义手势），
需要用户手动加一次，之后 agent 就能从收藏里发。

### 性能基线（iPhone 12 / USB）

| 操作 | 耗时 |
| --- | --- |
| 坐标点击 | ~160 ms |
| 按文字点击（页内） | ~255 ms |
| 拉界面树（冷） | ~700 ms，1.5 秒内复用缓存 |
| 截图 | ~430 ms |
| 启动 App | 2–5 s（等 App 起来，不是点击慢） |

所以 agent 循环里**先 `ios_elements` 再批量 `ios_actions`** 最省时间；
每一步单独调用的开销主要在模型来回，不在手机端。

## 每周重签（证书 7 天到期）

症状：`serve.ps1` 起不来，或 `ios apps` 里找不到 WDA。

1. 打开 `D:\sideloadly\sideloadly.exe`（管理员）
2. 拖入 `artifacts\WebDriverAgentRunner-goios.ipa`
3. Apple ID + 密码 + 验证码 → Start
4. 如果提示证书数量到上限，选 **Yes** 撤销旧证书
5. 装完去 **设置 → 通用 → VPN 与设备管理 → 信任** 你的 Apple ID
6. `ios apps` 查新的 bundle id → 更新 `serve.ps1` 参数

> 第一次安装必须手动信任开发者，否则 XCTest 拉不起来，
> 报错是 `Request to launch ... failed (Error code: 2)`。

## 排障

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `InvalidHostID` | 配对记录坏了 | 手机：设置→通用→传输或还原→还原→还原位置与隐私；然后管理员删 `C:\ProgramData\Apple\Lockdown\00008101-*.plist`，重启 Apple Mobile Device Service，拔插线信任一次 |
| `Device not found: 00008101...` | UDID 格式变了 | 用 `ios list` 看实际格式（带不带横线） |
| `Developer Disk Image must be mounted` | 镜像没挂 | `ios image auto`（手机解锁） |
| `Error code: 2` 拉不起 WDA | 没信任开发者 / bundle id 错 | 设置里信任；`ios apps` 查 id |
| `No device found` | 锁屏或没信任 | 解锁、拔插一次 |

### 踩过的坑（值得记住）

- **同时开多个工具会互相踢配对**：Sideloadly、爱思、AltServer 都会写配对记录，
  只能留一个。爱思的 `i4ToolsService` 是常驻服务，必须卸载或禁用。
- **iTunes 和 Sideloadly 的驱动不能混装**：`Apple Mobile Device Support 20.x`
  是"Apple 设备"App 的版本，iTunes 12.13 只认 4.2.x，混装会报"未安装必需的软件"。
- **`mcp` 包必须 `<2`**：2.x 把 FastMCP 改名成 MCPServer 了。

## 边界

- 点不到控制中心、通知中心、锁屏界面（WDA 在应用层）
- 锁屏状态不能操作
- 中文输入走剪贴板，不能直接 `type`

