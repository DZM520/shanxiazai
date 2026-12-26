<div align="center">
  <img src="assets/readme/icon.png" width="112" alt="闪下载应用图标">
  <h1>闪下载 · Windows 本地视频解析下载器</h1>
  <p>粘贴链接，原画保存。抖音 / B 站 / 全网 1000+ 站点，解析与下载全部留在这台电脑。</p>
  <p>
    <a href="https://github.com/huuohuo/shanxiazai/releases/latest"><img alt="下载安装" src="https://img.shields.io/badge/下载安装-GitHub%20Release-d94b3d?style=flat-square"></a>
    <a href="https://github.com/huuohuo/shanxiazai/releases/latest"><img alt="最新版本" src="https://img.shields.io/github/v/release/huuohuo/shanxiazai?style=flat-square&label=最新版本"></a>
    <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%2F%2011%2064位-0078d4?style=flat-square">
    <img alt="本地运行" src="https://img.shields.io/badge/本地运行-127.0.0.1-e99043?style=flat-square">
    <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/huuohuo/shanxiazai?style=flat-square&label=License"></a>
  </p>
</div>

---

## 这是什么

**闪下载**是运行在本机的 Windows 桌面视频下载器：原生窗口（pywebview + WebView2）加本地 HTTP 服务，服务只监听 `127.0.0.1`。支持**抖音、快手、B 站与 yt-dlp 全网 1000+ 站点**，可批量解析、抓取作者主页 / 频道 / 合集、队列并发与断点续传；解析、下载、登录态和任务记录都只存在这台电脑，默认保存平台提供的最高码率原画。

## 界面预览

![闪下载工作台首页](assets/readme/preview.jpg)

## 下载安装

| 端 | 安装包 | 适用 | 说明 |
| --- | --- | --- | --- |
| Windows | [ShanXiaZai-2.6.0-win-x64.zip](https://github.com/huuohuo/shanxiazai/releases/download/v2.6.0/ShanXiaZai-2.6.0-win-x64.zip) | Windows 10 / 11 64 位 | 免安装 onedir 压缩包，解压到任意目录后运行 `闪下载.exe`，自带运行环境，保存目录可在应用内自选 |

- **SHA-256 校验**：<https://github.com/huuohuo/shanxiazai/releases/download/v2.6.0/ShanXiaZai-2.6.0-win-x64.zip.sha256.txt>
- **全部版本**：<https://github.com/huuohuo/shanxiazai/releases>
- 系统需要 Windows 10 / 11 64 位、WebView2 Runtime 与 Edge（Windows 11 自带；Windows 10 通常已随系统或 Edge 安装）；源码运行另需 Python 3.11+（开发使用 3.13）。
- 覆盖升级时保留 `%LOCALAPPDATA%\ShanXiaZai\data` 里的设置、任务与 B 站登录态。
- 压缩包未签名：Windows 若提示「已保护你的电脑」，点「更多信息」→「仍要运行」。

## 快速开始

1. 下载 zip 并解压到任意目录，双击 `闪下载.exe` 打开本机工作台。
2. 粘贴视频链接、作者主页 / 频道 / 合集链接或 App 分享文案；支持多行输入（每行一条）与直接拖入 TXT / 纯文本链接文件。
3. 在解析结果里选择清晰度 / 音轨 / 封面 / 弹幕 / 字幕，点「下载所选」；主页或合集清单可逐条勾选、全选 / 取消全选，点「加入所选」批量下载，失败项可重试。
4. 「保存到」处点「更改」，或在「设置 → 通用 → 保存目录 → 浏览…」选择任意文件夹（不存在会自动创建）；合集 / 主页可自动按标题建子文件夹，也可在设置里填写文件名模板。
5. 在「任务中心」查看进度，可暂停 / 继续、调整队列顺序、重试失败任务；退出或重启应用后可继续断点续传。

> B 站 1080P 高码率 / 4K / 60 帧 / HDR 与 UP 主主页列表需要登录：到「设置 → 账号」用哔哩哔哩 App 扫码，Cookie 只保存在本机。其他 yt-dlp 站点可直接选择本机 Edge / Chrome / Firefox 登录态（优先使用 cookies.txt）。小红书 / 抖音主页批量属于实验性功能，需先在「设置 → 账号 → 小红书 / 抖音主页」打开对应浏览器登录一次。

## 支持平台

| 平台 | 支持输入 | 能下什么 |
| --- | --- | --- |
| 抖音 | 分享文案 / `v.douyin.com` 短链 / `/video/` 链接；`/user/` 主页（实验性） | 单条免登录无水印；最高 2K H.265 60fps / 1080P / 720P / 540P 多档清晰度（标注编码与码率）；原声 320 kbps MP3、封面、图集打包 ZIP；主页需登录后抓取前 50 个作品 |
| B 站 | BV / av / `b23.tv` 短链；UP 主 `space.bilibili.com/…`、合集 / 系列 / 收藏夹 | 单条与多 P 合集：1080P 高码率优先（同分辨率按码率排序，显示 fps 与 Mbps）、M4A、320 kbps MP3、封面、弹幕 XML、字幕；主页列表走投稿接口，受风控时需先扫码登录 |
| 小红书 | 单条分享链接；`/user/profile/…` 主页（实验性） | 带视频笔记走 yt-dlp（多档清晰度与封面）；纯图文笔记暂不支持；主页需登录后抓取前 50 个作品，遇到验证码 / 改版可能失败 |
| 快手 | 作品分享链接、`v.kuaishou.com` 短链、`/short-video/…` | 直读移动作品页，按分辨率保留最高码率档（最多 6 档，标注编码 / 码率 / 帧率）、原声 320 kbps MP3、封面图；图集与主页批量暂不支持 |
| YouTube / 其他列表 | 频道、播放列表、`watch?...&list=…` 等 yt-dlp 原生列表 | 以 yt-dlp 实际支持为准，解析后批量加入队列 |
| 全网 1000+ 站点 | 普通视频页面链接 | 通用站点走 yt-dlp，成功率取决于站点本身 |

## 功能一览

| 模块 | 说明 |
| --- | --- |
| 主页批量 | 粘贴作者主页 / 频道 / 合集链接解析作品列表。B 站、YouTube 等走 yt-dlp 原生列表；小红书、抖音走登录后的无头 Edge 滚动抓取（实验性，单平台最多 50 条）；快手暂不支持。异步抓取，显示进度、可取消。 |
| 合集入队 | 清单逐条勾选、全选 / 取消全选，已下载项默认不勾选；异步解析并按批量默认画质入队，显示 `正在加入 x/y`，可取消；完成后取消成功项勾选、保留失败项供「重试失败项」，并汇总跳过数量。 |
| 批量与画质 | 单次批量解析默认上限 10 条链接 / 24 条结果（可调 1–50 / 1–100）；批量默认画质可选最高 / 1080P 及以下 / 720P 及以下，单条手动选择不受影响；主页抓取上限默认 30（可调 1–100，小红书 / 抖音最多 50）。 |
| 登录态 | B 站扫码登录（1080P 高码率 / 4K / 60 帧 / HDR 与 UP 主列表）；yt-dlp 站点可选 Edge / Chrome / Firefox 浏览器 Cookie；优先级为 cookies.txt > 浏览器 Cookie > B 站扫码 Cookie。 |
| 已下载档案 | 按 B 站 BV+分 P、抖音 / 小红书 / 快手作品 ID 或 URL 记录完成项；单条、批量与合集结果均显示「已下载」标签，批量与合集默认跳过；可在设置中清除记录（只清标记，不影响已保存文件）。 |
| 任务与续传 | 并发 1–4（默认 2）；任务持久化、取消、清除已完成、失败 / 取消重试、排队任务提前 / 延后；暂停保留 `.part`，退出或重启后断点续传；支持全局 KB/s 限速与 HTTP / SOCKS 代理（解析、下载、yt-dlp 更新共用）。 |
| 文件名与目录 | 保存目录可在设置或结果卡片自选，默认系统下载目录，重名文件自动加序号；合集 / 主页可自动按标题建子文件夹；文件名模板支持 `{title}` `{author}` `{platform}` `{quality}` `{date}` `{index}`。 |
| 抖音高画质 | 先走移动端轻量接口（4 秒超时），失败再回退本机 Edge 无头模式（8 秒超时），仍失败则回退免登录三档并提示原因，可点「重试高画质」。H.265 / HEVC 会提示旧版 Windows 需装 HEVC 视频扩展，或用 PotPlayer / VLC 播放。 |
| 缓存清理 | 设置 → 下载显示临时文件 / 缩略图 / 更新包占用，可一键清理无主临时目录、无主缩略图与旧更新包；保留暂停 / 失败任务的 `.part`、当前更新包与日志；另可一键打开数据目录。 |
| 更新 | 安装版应用内检查 / 下载 / SHA256 校验 / 重启并替换更新；yt-dlp 可在设置中在线检查并热加载更新（华为云 / 清华镜像优先，回退 PyPI）。 |
| 桌面体验 | 单实例、关闭保护、任务完成系统通知、可选最小化到系统托盘（下次启动生效）、剪贴板监听自动填入链接、运行日志查看器（设置 → 关于与更新 → 查看 / 复制日志）。 |

## 清晰度与码率

- 视频选项按「分辨率 → 码率」排序，默认选平台可给的最高画质；选项上直接标出编码格式、帧率与码率。
- B 站同分辨率有多个码率时选最高的一条（如 1080P H.264 ≈ 2.8 Mbps）；未登录通常最高 720P / 1080P 低码率，扫码登录后可拿到账号权限内的高码率 / 4K / 60 帧 / HDR 档位。MP3 统一 320 kbps 转码。
- 抖音码率由服务端按画面复杂度动态给（VBR），不是本地二次压缩。以静态图文 / 口播为主的视频，官方最高档 2K 60fps HEVC 实测也可能只有约 515 kbps（1440×2172，15,066,756 字节）；动作多、镜头快的作品码率会明显更高。闪下载原样保存官方最高一档，不转码、不降质。

## 内存与功耗

以下为 Windows 11、i7-13700HX（16 核 24 线程）、32 GB 内存下，v2.6.0 安装版启动后空闲约 2 分钟时的实测数据（统计「闪下载.exe + 5 个 WebView2 子进程」共 6 个进程）：

| 指标 | 空闲实测 |
| --- | --- |
| 内存工作集合计 | 约 474 MB（12 秒采样均值 474.4 MB，波动 474.1–474.5 MB） |
| 私有内存合计 | 约 295 MB（均值 295.2 MB，波动 294.9–295.3 MB） |
| 进程拆分 | `闪下载.exe` 约 130 MB 工作集 / 85 MB 私有；WebView2 子进程合计约 344 MB 工作集 / 210 MB 私有 |
| CPU（14 秒采样） | 平均 0.05%（24 逻辑核口径，约 0.012 个逻辑核） |
| GPU（8 秒采样） | 平均约 0.03%（各 GPU Engine 实例合计），静止在首页时无持续图形计算 |
| 整机功耗 | 空闲时 CPU / GPU 接近 0，按系统空闲基线运行；未接外置功率计，不标具体瓦数 |

- 解析、抓取主页、批量下载与 MP3 转码时，CPU、网络和磁盘会短时上升，停止操作后回落；空闲占用主要来自 WebView2 与本地 Python 服务。
- 长时间运行或打开大量任务、日志时，内存会随 WebView2 页面状态波动；批量下载建议接通电源，避免休眠中断任务。

## 版本更新

| 版本 | 主要更新 |
| --- | --- |
| v2.6.0 | 运行日志弹窗新增「复制日志」按钮；更新首页预览图与空闲内存 / CPU / GPU 实测数据；补充首次克隆后静态资源还原说明（83 个单测） |
| v2.5.0 | 合集 / 主页清单逐条勾选、全选与入队后自动去勾；批量默认画质预设（最高 / 1080P / 720P）；Edge / Chrome / Firefox 浏览器 Cookie 登录态；缓存占用统计与安全清理 |
| v2.4.0 | 快手单条无水印解析；合集 / 主页自动子文件夹与文件名模板；已下载档案与重复下载提示；主页抓取与合集入队异步进度、取消与失败重试；拖入 TXT 批量导入；安装版应用内更新与 SHA256 校验 |
| v2.3.0 | 主页批量：B 站 UP 主 / 合集 / 收藏夹、YouTube 频道 / 播放列表等 yt-dlp 原生列表，以及登录后无头 Edge 抓取小红书 / 抖音主页（实验性，前 50 条）；B 站风控、未登录等情况给出中文提示与登录入口 |
| v2.2.1 | 修复 pywebview 注入 JS API 时递归扫描窗口原生对象导致的启动卡顿 / 窗口「未响应」；启动底色同步为浅色 |

完整版本与安装包见 [Releases](https://github.com/huuohuo/shanxiazai/releases)。

## 数据与本地接口

| 场景 | 数据目录 | 说明 |
| --- | --- | --- |
| 桌面安装版 | `%LOCALAPPDATA%\ShanXiaZai\data` | 设置 `settings.json`、任务 `jobs.json`、下载档案 `download_archive.json`、应用更新包 `updates\`、B 站登录 Cookie、yt-dlp 更新包、无头 Edge 配置（小红书 / 抖音主页登录态在 `browser_profile\homepage\<平台>`）；临时文件在 `%LOCALAPPDATA%\ShanXiaZai\temp` |
| 开发模式 | 项目下 `data\` 与 `temp\` | 仅本机开发运行使用，不随仓库提交 |

- 保存目录由用户在设置或结果卡片自选，默认使用系统下载文件夹；重名文件自动加序号，不覆盖原文件。
- 本地 API 每次启动生成随机访问令牌（`X-SXD-Token` / `?token=`），并校验写请求 Origin 同源，防止网页跨站调用本机下载接口；`GET /api/health` 免令牌。

常用接口：

| 接口 | 用途 |
| --- | --- |
| `GET /api/health` | 健康检查 |
| `POST /api/parse` / `POST /api/parse-batch` | 单条 / 多链接批量解析 |
| `GET /api/jobs` / `POST /api/jobs` | 查询任务 / 创建下载任务 |
| `POST /api/jobs/reorder` | 调整队列顺序 |
| `GET /api/settings` / `POST /api/settings` | 读取 / 保存设置 |
| `POST /api/pick-dir` | 打开系统文件夹选择框 |
| `/api/bili/qr/start`、`/api/bili/qr/poll`、`/api/bili/logout` | B 站扫码登录 / 轮询 / 退出 |
| `POST /api/homepage/login` | 打开小红书 / 抖音主页抓取登录浏览器（独立配置目录） |
| `/api/homepage/start`、`/api/homepage/status`、`/api/homepage/cancel` | 主页抓取异步任务：启动 / 查询进度 / 取消 |
| `/api/playlist-jobs/start`、`/api/playlist-jobs/status`、`/api/playlist-jobs/cancel` | 合集 / 主页批量入队异步任务：进度、取消与失败明细（兼容旧的同步 `POST /api/playlist-jobs`） |
| `POST /api/archive/clear` | 清除已下载档案（不影响已保存文件） |
| `GET /api/storage`、`POST /api/storage/clean`、`POST /api/open-data-dir` | 缓存占用统计 / 安全清理临时文件与旧更新包 / 打开数据目录 |
| `GET /api/app-update/status`、`POST /api/app-update/download`、`/api/app-update/cancel`、`/api/app-update/apply` | 应用内更新：下载进度 / 取消 / 重启安装（安装版） |
| `POST /api/update-ytdlp` | 检查并更新 yt-dlp |
| `GET /api/logs` | 查看运行日志 |

## 运行与打包

```powershell
# 1) 安装依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2) 图标与静态图片二进制未入库，首次克隆后先还原（assets/app.ico、static/logo.png 等）
.\.venv\Scripts\python.exe tools\make_icon.py

# 3) 开发模式打开桌面窗口
.\.venv\Scripts\python.exe app.py

# 只跑本地服务：http://127.0.0.1:8765
.\.venv\Scripts\python.exe server.py --no-browser

# 4) 运行全部单测（当前 83 个）
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 5) 打包 onedir 版本（产物在 dist\闪下载）
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean 闪下载.spec
```

- 打包产物在 `dist\闪下载\`，可整体复制到任意目录运行（例如 `E:\AppStoreDownload\闪下载\闪下载.exe`），不绑定安装路径。
- 发布流程：更新 `version.py` 与 `tools\version_info.txt` 后，修改 `.github\release-trigger` 并推送到 `main`；GitHub Actions 会运行全部单测、打包 `ShanXiaZai-<版本>-win-x64.zip`、生成 `.sha256.txt`，并创建 / 更新对应 tag 的 Release。测试失败时不会发布。
- 版本号唯一来源：根目录 `version.py` 的 `VERSION`；`server.py`、前端页头页脚、Windows 文件属性（`tools\version_info.txt`）与发布产物统一跟随。
- 测试：`tests\` 当前 83 个用例，覆盖续传 / 批量 / 合集 / Cookie / 缓存清理 / 日志复制 / 静态资源 / 更新与桌面 API 契约等，发布前由 CI 全量执行。
- 应用内「检查应用更新」读取 GitHub 最新 Release，与当前版本比较；安装版支持下载更新、SHA256 校验与重启替换，开发模式提供 GitHub 下载入口。

## 目录结构

```text
video-downloader\
├─ app.py              桌面入口（单实例、端口选择、pywebview 窗口、关闭保护、托盘、通知、文件夹选择 API）
├─ server.py           后端（解析、队列、暂停续传、设置、B 站扫码登录、yt-dlp 热更新、主页批量、本地 HTTP API）
├─ homepages.py        主页 / 频道 / 播放列表链接识别、作品条目整理与结果构造
├─ version.py          版本与仓库信息的单一来源
├─ static\index.html   前端（单文件内联 CSS / JS；静态图片由 make_icon.py 从 b64 还原）
├─ assets\             应用图标、静态资源 b64 源文件与 README 预览图（assets\readme\）
├─ tests\              单元测试（unittest，83 个用例）
├─ tools\              图标生成与 Windows 版本信息脚本
├─ 闪下载.spec         PyInstaller 打包配置
└─ .github\            GitHub Actions 测试门禁与 Release 自动构建
```

## 参考思路

交互与功能设计参考了 metube（队列 / 并发 / 保存目录）、cobalt（极简粘贴下载）、Douyin_TikTok_Download_API（分享文案提取、抖音无水印与图集）、BiliDown / Bili23-Downloader（B 站分 P、弹幕、字幕）、KS-Downloader（快手无水印解析、已下载记录与按作者归档）、Tartube（下载档案防重复）、Open Video Downloader（合集独立子文件夹、清单逐条勾选、浏览器 Cookie 与 TXT 链接导入）、YTDLnis（任务进度 / 取消 / 失败重试、批量画质预设与缓存清理），核心代码为独立实现。

## 安全与声明

- 本地服务只监听 `127.0.0.1`，每次启动生成随机访问令牌并校验写请求 Origin 同源；不要把服务端口转发到公网。
- 设置、任务记录、B 站 Cookie 与日志只写本机数据目录；不要提交或外传 `settings.json`、Cookie 与日志。
- 安装包通过 GitHub Release 直链分发，下载后可用 `.sha256.txt` 校验；不要从非官方第三方来源下载。
- 本项目仅用于个人学习与内容备份，请遵守各平台用户协议与版权规定。