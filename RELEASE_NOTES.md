# YSUNetLogin v1.2.1

燕山大学校园网自动登录与无人值守助手 v1.2.1 发布说明（缺陷修复版本）。

## 修复内容

- **修复开启系统代理后无法连接校园网**：`RuijieClient`（门户登录、状态查询、下线、在线设备管理、账户信息）与 `SelfServiceClient`（官方自助服务 / 流量查询）改用 `trust_env = False` 的会话，忽略 Windows 系统代理（注册表 `ProxyEnable` / `ProxyServer`）与 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` 环境变量，所有校园网相关请求始终直连。
- **移除程序内 HTTP 代理设置**：原「偏好设置 → 网络 → HTTP 代理」只会把门户认证与官方流量请求转发给代理，导致代理开启时认证失败或来源 IP 变化；已删除该输入项、配置项、`apply_proxy` 接口及 `proxies` 参数透传。旧配置中残留的 `proxy` 字段会被忽略，不影响启动。
- 三态网络探针与外网连通检测继续使用直连会话，确保判定结果不受代理影响。
- 版本号升级为 `1.2.1`（文件版本 `1.2.1.0`）。

## 验证

- 新增 `tools/test_v126.py`：验证门户客户端、自助服务会话、三态探针与外网检测均禁用系统 / 环境代理，且程序内代理设置与参数链路已清理、旧配置 `proxy` 残留无副作用。
- 全部 15 项回归测试在开发源码与发布包源码中通过；`node --check web/app.js` 通过。
- 在模拟系统代理（`HTTP_PROXY` / `HTTPS_PROXY` 指向不可达端口）环境中实测：门户状态查询返回在线（当前在线的校园网账号），官方流量查询成功返回剩余流量，均直连不走代理。
- 在带中文与空格路径、仅 `System32` 最小 PATH、并设置不可达代理环境变量的隔离环境中运行新 exe：`--daemon --once` 退出码 0，三态探测 `authenticated`，GUI 正常启动；`scan_bundle.py` 扫描 146 个内置二进制无缺失依赖。

## 兼容与升级

- 沿用 `%USERPROFILE%\.ysunetlogin` 与 `C:\ProgramData\YSUNetLogin`；已保存账号与凭据继续可用。
- 旧版程序内保存的 `proxy` 配置会被忽略，无需手动清理。
- 若使用 TUN / 全局透明代理模式，需在代理规则中将 `222.30.148.40` 与校园内网网段（如 `10.0.0.0/8`）设为直连（DIRECT）；普通 HTTP 系统代理模式无需额外设置。

## 下载

- `YSUNetLogin.exe`：单文件便携版（Windows，15,801,073 B）
  - SHA-256：`09d8c36497f555f6660d4e75a2d4c98924ad20594b8ed3550279821513406592`
- `YSUNetLogin_v1.2.1.zip`：完整发布包（exe、使用说明、redist 与构建源码，19,723,259 B）
  - SHA-256：`e9accefd5de42ef4ac18a412ffbbb29acec6031380b8c1c26ce1c0e43ae69b64`

> 校验示例（PowerShell）：`Get-FileHash .\YSUNetLogin.exe -Algorithm SHA256`

## 运行要求

- 64 位 Windows 10（1809+）或 Windows 11；.NET Framework 4.7.2+；Microsoft Edge WebView2 运行时。
- 安装 / 卸载后台守护需要管理员权限；便携使用无需管理员权限。
- 登录、在线设备、流量与加油包依赖燕山大学校园网认证门户与官方自助服务可达。

## 已知限制

- 仅支持 Windows；未做代码签名，首次运行可能触发 SmartScreen 提示。
- 不包含任何外部通知（Webhook / 邮件 / 外部心跳已按要求移除）、远程软件自检、绕过认证、远程命令与文件传输。
- 未包含：会话到期前主动续期、冷启动自检页、门户基址跟随、L3/L4 深度恢复、诊断包导出、每日 / 每周摘要推送、4G 备路、定时重启、运营商宽带用量查询。
- 完整功能与 v1.2.0 相同，详见 v1.2.0 Release 说明与 `使用说明.txt`。

## 项目来源与许可

- 基于 [KamijoToma/YSUNetLoginv2](https://github.com/KamijoToma/YSUNetLoginv2) 核心认证逻辑扩展开发；图形界面、无人值守、流量与构建脚本等为本项目新增 / 重写，部分由 AI 辅助开发。
- MIT License。
