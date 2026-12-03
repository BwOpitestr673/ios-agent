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
| `pymobiledevice3` | 排障手电筒：不依赖 WDA 的截图、syslog、文件 |
| `Sideloadly` | 给 WDA 签名（免费 Apple ID，7 天有效期） |

## 一次性配置

### 1. 编译 ipa（GitHub Actions）

推送到 `main` 后自动跑，或手动：

> 仓库页 → **Actions** → `build-wda` → **Run workflow**

跑完在运行页面底部 **Artifacts** 下载 `WebDriverAgent-ipa`，解压得到
`WebDriverAgentRunner.ipa`，放进本仓库的 `artifacts\` 目录。

### 2. 签名安装（Sideloadly）

1. 打开 `D:\sideloadly\sideloadly.exe`
2. 把 `artifacts\WebDriverAgentRunner.ipa` 拖进窗口
3. 填 Apple ID 和密码 → 输入 6 位验证码
4. **Start**，等手机桌面出现 `WebDriverAgent` 图标

Sideloadly 可能改写 bundle id。装完查一下真实值：

```powershell
D:\tools\ios\ios.exe apps
```

找到 `WebDriverAgent`，把它的 bundle identifier 记下来。

### 3. 验证

```powershell
.\scripts\check.ps1
.\scripts\serve.ps1 -BundleId <上一步的 id>
```

`serve.ps1` 打出 `WDA 就绪: http://127.0.0.1:8100` 就成了。

## 每周重签（证书 7 天到期）

过期表现：`serve.ps1` 起不来，或 `ios apps` 里找不到 WDA。

1. Sideloadly 重新拖入同一个 ipa
2. 再走一遍签名（同一个 Apple ID，验证码会弹到手机上）
3. `.\scripts\serve.ps1 -BundleId <id>`

> 手机本身不受影响，只是 WDA 这个 App 打不开。

## 日常使用

```powershell
# 截图（不需要 WDA，任何时候都能用）
.\scripts\shoot.ps1 -Open

# 起自动化链路
.\scripts\serve.ps1 -BundleId <id>

# 查状态
.\scripts\check.ps1
```

**手机重启后必须重跑 `serve.ps1`**（开发者镜像是会话级的）。

## 排障

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `Starting screenshot service failed ... Developer Disk Image` | 镜像没挂 | `ios image auto`（手机解锁） |
| `WDA 没起来` | bundle id 错 / 签名过期 / 锁屏 | 依次排查，看 `logs\wda.log` |
| `ios apps` 里没有 WDA | 证书过期被系统清掉 | 重新 Sideloadly |
| `No device found` | 锁屏或没信任 | 解锁、拔插一次 |

## 设备信息

```
DeviceName     iPhonesgl
ProductType    iPhone13,2   (iPhone 12)
ProductVersion 15.4.1 (19E258)
UDID           00008101-000D29C41151003A
```

## 边界

- **不能**点系统弹窗之外的东西：控制中心、通知中心、锁屏界面，WDA 都碰不到。
- **不能**在锁屏状态下操作。
- 系统级手势（底部上滑、侧滑返回）需要用 WDA 的 `wda/*` 接口或坐标兜底。
- 中文输入走 HID 键盘时不支持，需要走剪贴板方案（待接入 MCP 时处理）。
