# YSUNetLogin

燕山大学校园网自动登录与无人值守助手（v1.2.2），基于 **WebView2 + Python + PyInstaller** 的单文件 Windows 桌面工具。

> 本项目基于 [KamijoToma/YSUNetLoginv2](https://github.com/KamijoToma/YSUNetLoginv2) 的核心认证逻辑扩展开发；仓库早期 v1.0 的 customtkinter 界面已升级为 WebView2 界面与完整无人值守 / 流量用量能力。详细归属与许可见文末。

## 功能特性

- **登录中心**：校园网 / 中国联通 / 中国电信 / 中国移动登录，统一身份认证跳转、验证码输入；在线状态自动识别（无需本程序登录过也能识别已连接）。
- **多账号与离线保存**：记住密码后使用 Windows DPAPI 加密保存，最多保留最近 20 个账号；支持离线保存、已保存账号自定义下拉快速切换、手动输入新账号。
- **在线设备**：查看本机与其他在线设备，支持下线单台 / 批量下线其他设备，并保护本机不被误下线。
- **账户信息**：姓名、账号、运营商、套餐与用量、加油包数量、剩余流量等。
- **流量用量（全部来自学校官方自助服务）**：
  - 流量总览卡：套餐、计费周期与剩余天数、剩余 / 已用 / 套餐总量、已用比例环、账户余额、分项与套餐外流量；剩余用尽 / 不足 10% 状态徽标。
  - 官方用量明细：今日每小时、本周每天、本月每天；按会话起止时间分摊；**仅统计校园网流量且仅国内下行流量**，不显示运营商宽带流量。
  - 流量加油包：二次确认后调用官方接口使用（余额不足 / 次数用完时禁用）；结果不确定时不当作成功并自动刷新总览供核对，避免重复扣费。
  - 本地阶梯预警：支持剩余百分比与绝对值混用阈值；仅界面提示 / 托盘气泡 / 日志，不对外发送。
- **后台自动重连（无人值守，可选，需管理员安装）**：
  - 安装后添加两个开机启动任务：`YSUNetLogin-Daemon` 开机自动运行、失败自动重启；`YSUNetLogin-Watchdog` 每 5 分钟检查后台服务是否正常，异常时自动重启。
  - 自动判断网络状态（可以上网 / 能打开登录页但尚未登录 / 没有网络），以实际访问外网的结果为准；优先使用网线，没有网线时自动连接任意已保存的 WiFi（不限定热点名称），连接失败自动换下一个热点，连上但没拿到 IP 时自动重新获取一次地址。
  - 失败后逐步延长重试间隔（5 秒 → 30 秒 → 2 分钟 → 10 分钟）；账号密码被拒后 10 / 30 / 60 分钟后再试；遇到验证码暂停 30 / 60 分钟；没有可用账号密码时 10 分钟后再试。
  - 掉线前后加密检测：默认时间点 00:00、05:00、08:00、11:50、14:00、17:30、18:30、23:59，前后范围和检查间隔可自定义；不在范围内时也会在下一个时间点前提前开始。
  - 后台保存的账号密码使用 Windows 系统加密，只有系统账户、管理员和安装时的当前用户能访问；安装 / 卸载会弹出管理员确认窗口并回传结果，卸载时确认开机任务已删除并清理后台目录。
- **托盘常驻**：最小化 / 关闭到托盘；左键恢复；右键抬头显示连接状态、账号（姓名（学号））、运营商、校园网剩余流量；菜单「显示主界面 / 立即检测并重连 / 退出」。
- **代理兼容**：开启系统代理（如 Clash 等）时，登录、状态查询、下线 / 设备管理、官方流量查询和外网检测都会绕过代理直连校园网；程序内不再提供会把校园网请求转给代理的手动代理设置。
- **状态显示与易懂文案**：启动时的多个状态查询会合并为一次，不会短暂出现“已连接但账号 / IP / 运营商为空”的状态，信息未同步好时显示“正在同步连接信息…”并自动补查；界面、弹窗和提示中不再使用“三态探针、守护自愈、高频检测、SSID、凭据”等内部术语。
- **界面与性能**：WebView2 + 极光玻璃风格；深色 / 浅色 / 跟随系统与 6 种主题色；隐藏到托盘暂停装饰动画；单实例互斥；空闲本地端口避免新旧版本串版。
- **账号安全**：账号密码使用 Windows 系统加密保存在本机；保存文件读写加锁，修改前备份为 `credentials.dat.bak`，损坏时自动改用备份；配置文件不保存明文密码。
- **不包含**：任何 Webhook / 邮件 / 外部心跳等对外通知；远程软件自检；绕过认证、远程命令、文件传输、内网穿透。

## 下载与运行

从 [Releases](https://github.com/lhp12816/YSUNetLogin/releases) 下载：

- `YSUNetLogin.exe`：单文件便携版，双击运行，无需 Python 环境。
- `YSUNetLogin_v1.2.2.zip`：完整发布包，包含 `YSUNetLogin.exe`、`使用说明.txt`、`redist` 与构建源码。

### 运行要求

1. 64 位 Windows 10（1809 及以上）或 Windows 11。
2. .NET Framework 4.7.2+（Windows 10 1809+ / 11 通常已自带；缺失时程序会启动预检并给出提示）。
3. Microsoft Edge WebView2 运行时（Windows 11 一般自带）。若目标电脑缺少，程序会调用内置的微软官方引导安装器自动安装，**该步骤需要联网**（校园网未登录时可先连手机热点）。
4. 开启系统代理（HTTP 代理模式）不影响本程序；若使用 TUN / 全局透明代理，请把学校登录页面 `222.30.148.40` 与校园内网网段设为直连（DIRECT），否则任何客户端都无法完成登录。
5. 安装 / 卸载后台守护需要管理员权限；不安装守护时无需管理员权限。
6. 登录、在线设备、流量与加油包依赖燕山大学校园网认证门户与官方自助服务可达，且需要有效的校园网账号。

> 管理员安装守护的真实 UAC 流程、重启后无人登录连入与物理断网恢复时延建议在目标机器上实机验收；流量加油包的真实扣费接口请自行核对官方页面后再确认使用。

## 从源码运行

```bash
git clone https://github.com/lhp12816/YSUNetLogin.git
cd YSUNetLogin

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

python run_web.py
```

要求 Python 3.12 x64；运行源码同样需要 .NET Framework 4.7.2+ 与 WebView2 运行时。

## 构建 EXE

```bash
.venv\Scripts\python.exe tools\build_exe.py
```

输出：`dist\YSUNetLogin.exe`（PyInstaller 单文件，约 15 MB）。

- 构建会打包 `web/`、`assets/icon.ico` 与 `redist/MicrosoftEdgeWebview2Setup.exe`；缺少 `redist` 安装器时打包脚本会给出警告。
- 显式打包 `ffi-8.dll`、`libssl-3-x64.dll`、`libcrypto-3-x64.dll`、`libexpat.dll`、`liblzma.dll`（与 `requirements.txt` 对应的 conda 环境）；PyInstaller 同时打入 `VCRUNTIME140.dll` / `VCRUNTIME140_1.dll` 与 `ucrtbase.dll`。扫描未发现内置模块依赖未打包的 `msvcp140.dll`。
- 打包后可用 `python tools/scan_bundle.py` 扫描 exe 内原生依赖是否缺失。

## 测试

```bash
# 离线 / 模拟测试
python tools/test_core.py
python tools/test_v111.py
python tools/test_v112.py
python tools/test_v113.py
python tools/test_v114.py
python tools/test_v115.py
python tools/test_v118.py
python tools/test_v119.py
python tools/test_v120.py
python tools/test_v123.py
python tools/test_v124.py
python tools/test_v125.py
python tools/test_v126.py
python tools/test_v127.py

# 需要当前已连接校园网 / 访问真实门户的集成测试
python tools/test_api.py
python tools/test_v11.py
```

测试数据均为合成账号、姓名与 SSID（如 `202500000010`、`王小明`、`CampusWiFi` / `BackupWiFi`），不包含真实个人凭据。`test_v125.py` 覆盖断线重连与掉线高频检测加固：离线退避提前唤醒、失败 SSID 轮换、登录后状态复核异常回退、GUI 验证码暂停与凭据变更重排期、监控线程唤醒清除与守护停止接管。`test_v126.py` 覆盖代理兼容：门户 / 流量查询 / 网络检测均禁用系统与环境代理，程序内代理设置项已清理，旧配置残留 `proxy` 字段无影响。`test_v127.py` 覆盖状态显示修复：不完整在线信息不误判、并发状态查询合并与快照一致、前端同步中提示。

## 目录结构

```
app/                 后端：自动化重连、调度、网络探针、配置与凭据、守护、流量聚合、托盘、WebView API
vendor/ysu_net_login/ 认证客户端（ruijie_client）与官方自助服务客户端（self_service）
web/                 前端：index.html / styles.css / app.js（WebView2）
assets/              图标与校徽素材
redist/              Microsoft Edge WebView2 官方引导安装器
tools/               打包、依赖扫描、图标生成与测试脚本
run_web.py           入口：GUI 与 CLI 维护模式（--daemon / --watchdog / --install-service 等）
version_info.txt     Windows 版本资源（1.2.2.0）
使用说明.txt          面向最终用户的完整使用手册
```

## 配置与数据位置

- 用户配置：`%USERPROFILE%\.ysunetlogin\gui_config.json`
- 加密凭据：`%USERPROFILE%\.ysunetlogin\credentials.dat`（备份 `credentials.dat.bak`，不在配置文件中保存明文密码）
- 后台守护：`C:\ProgramData\YSUNetLogin`（机器作用域 DPAPI 加密，ACL 仅 SYSTEM / Administrators / 安装调用者 SID）
- 后台守护不发送任何外部通知；流量阶梯预警仅在本程序运行期间本地提示与托盘气泡。

## 流量口径说明

- 校园网套餐按**国内下行流量**计费，官方自助服务不提供上行与运营商宽带用量，本程序不显示宽带流量与上行流量。
- 官方业务明细仅包含**已结算**记录（最多读取最近 600 条，超过会标记截断）；总览「已用」为官方实时累计（包含当前未结算会话），因此明细与总览存在差额时以页面脚注说明为准。
- 跨天 / 跨小时会话按官方会话起止时间分摊到对应小时 / 天，属于估算分布，不是逐小时计费明细。
- 流量与加油包完全依赖官方自助服务接口；如学校调整接口，可能出现查询失败并给出中文提示。

## 已知限制

- 仅支持 Windows 64 位（Windows 10 1809+ / Windows 11）。
- 未做代码签名，SmartScreen 或杀毒软件可能提示风险。
- 尚未包含：会话到期前主动续期、冷启动自检页、门户基址跟随、L3/L4 深度恢复、诊断包导出、每日 / 每周摘要推送、4G 备路、定时重启、运营商宽带用量查询。
- 真实管理员 UAC 安装 / 卸载、重启后无人登录远程连入、物理拔网线现场恢复、真实加油包扣费购买与长时间浸泡测试未作为自动化测试执行，建议在目标环境验收。

## 项目来源与归属

本项目基于 [KamijoToma/YSUNetLoginv2](https://github.com/KamijoToma/YSUNetLoginv2)（原 YSUNetLoginv2）扩展开发。

- 核心认证逻辑参考 / 延展自上游 `ruijie_client.py`（统一身份认证、锐捷 V2 认证流程）。
- 图形界面（WebView2）、无人值守守护与计划任务、流量用量与官方自助服务客户端、托盘、凭据加固、构建脚本与测试均为本项目新增 / 重写。
- 图形界面、守护、流量模块与构建脚本等由 AI 辅助开发。
- 感谢原作者 [KamijoToma](https://github.com/KamijoToma) 提供的核心认证实现。

## 许可

[MIT License](LICENSE)

## 免责声明

本项目仅供学习和个人使用，不保证网络认证的稳定性；请遵守燕山大学网络使用相关规定，不使用本程序进行任何违规操作。
