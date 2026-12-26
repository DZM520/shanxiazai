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

**闪下载**是一个跑在本机的 Windows 桌面视频解析下载器：原生窗口（pywebview + WebView2）加本地 HTTP 服务，服务只监听 `127.0.0.1`，解析、下载、登录态和任务记录都只存在这台电脑。支持**抖音、快手、B 站与全网 1000+ 站点**，可多链接批量解析、拖入 TXT 链接、粘贴作者主页 / 频道 / 合集链接批量抓取作品、任务队列并发、暂停与跨重启断点续传，优先保存平台给出的最高码率原画。

## 界面预览

![闪下载工作台首页](assets/readme/preview.jpg)

## 下载安装

| 端 | 安装包 | 适用 | 说明 |
| --- | --- | --- | --- |
| Windows | [ShanXiaZai-2.5.0-win-x64.zip](https://github.com/huuohuo/shanxiazai/releases/download/v2.5.0/ShanXiaZai-2.5.0-win-x64.zip) | Windows 10 / 11 64 位 | 免安装 onedir 压缩包，解压到任意目录后运行 `闪下载.exe`；自带运行环境，保存目录可在应用内自选 |

- **校验文件**：<https://github.com/huuohuo/shanxiazai/releases/download/v2.5.0/ShanXiaZai-2.5.0-win-x64.zip.sha256.txt>
- **全部版本**：<https://github.com/huuohuo/shanxiazai/releases>
- 压缩包未签名：Windows 若提示「已保护你的电脑」，点「更多信息」→「仍要运行」即可。
- 解压路径不绑定安装位置；覆盖升级时保留 `%LOCALAPPDATA%\ShanXiaZai\data` 里的设置、任务与 B 站登录态。
- 系统需要 Windows 10 / 11、WebView2 Runtime 与 Edge（Windows 11 自带；Windows 10 通常已随系统或 Edge 安装）。源码运行另需 Python 3.11+（开发使用 3.13）。

## 快速开始

1. 下载 zip 并解压到任意目录，双击 `闪下载.exe`，应用会直接打开本机工作台。
2. 在首页粘贴视频链接、作者主页 / 频道 / 合集链接或 App 分享文案；支持多行输入，每行一条，也可以把 TXT / 纯文本链接文件直接拖入输入框，批量解析并可随时取消。
3. 在解析结果里选择清晰度 / 音轨 / 封面 / 弹幕 / 字幕，点「下载所选」；主页或合集结果可逐条勾选、全选 / 取消全选，点「加入所选」批量下载（默认勾选未下载作品，可在设置里把批量默认画质限制为最高 / 1080P / 720P，可随时取消并重试失败项）。
4. 「保存到」处点「更改」，或在「设置 → 通用 → 保存目录 → 浏览…」里选择任意文件夹，目录不存在会自动创建；合集 / 主页可自动按标题建子文件夹，也可在设置里填写文件名模板。
5. 在「任务中心」查看进度，可暂停 / 继续、调整队列顺序、重试失败任务；退出应用或重启后可继续断点续传。

> B 站 1080P 高码率 / 4K / 60 帧 / HDR 与 UP 主主页列表需要登录：到「设置 → 账号」用哔哩哔哩 App 扫码，Cookie 只保存在本机应用数据目录，可随时退出清除。其他 yt-dlp 站点可在「设置 → 账号」直接选择从本机 Edge / Chrome / Firefox 读取登录态（优先使用 cookies.txt），无需手动导出 Cookie。小红书 / 抖音主页批量属于实验性功能，需先在「设置 → 账号 → 小红书 / 抖音主页」打开对应浏览器登录一次。

## 支持平台

| 平台 | 支持输入 | 能下什么 |
| --- | --- | --- |
| 抖音 | 分享文案 / `v.douyin.com` 短链 / `/video/` 链接；`/user/` 主页（实验性） | 单条免登录无水印；最高 2K H.265 60fps / 1080P / 720P / 540P 多档清晰度（标注编码与码率）；原声 320k MP3、封面、图集打包 ZIP；主页需在「设置 → 账号」登录后抓取前 50 个作品 |
| B 站 | BV / av / `b23.tv` 短链；UP 主 `space.bilibili.com/…`、合集 / 系列 / 收藏夹 | 单条与多 P 合集：1080P 高码率优先（同分辨率按码率排序，显示 fps 与 Mbps）、M4A、320k MP3、封面、弹幕 XML、字幕；主页列表通过投稿接口获取，受风控时需先扫码登录 B 站 |
| 小红书 | 单条分享链接；`/user/profile/…` 主页（实验性） | 带视频笔记走 yt-dlp（多档清晰度与封面）；纯图文笔记暂不支持；主页需在「设置 → 账号」登录后抓取前 50 个作品，遇到验证码 / 改版可能失败 |
| 快手 | 作品分享链接、`v.kuaishou.com` 短链、`/short-video/…` | 直读移动作品页，按分辨率保留最高码率档（最多 6 档，标注编码 / 码率 / 帧率）、原声 MP3（320 kbps 转码）、封面图；图集作品暂不支持，主页批量暂不支持 |
| YouTube / 其他列表 | 频道、播放列表、`watch?...&list=…` 等 yt-dlp 原生列表 | 以 yt-dlp 实际支持为准，解析后批量加入队列 |
| 全网 1000+ 站点 | 普通视频页面链接 | 通用站点走 yt-dlp，成功率取决于站点本身 |

其他能力：

- **主页批量**：粘贴作者主页 / 频道 / 合集链接即可解析出作品列表，再一键批量入队；B 站 / YouTube 等走 yt-dlp 原生列表，速度快、稳定；小红书 / 抖音走登录后的无头 Edge 滚动抓取，属于实验性能力，单次最多 50 条；快手主页暂不支持（解析引擎无可用快手提取器）。主页抓取异步执行，实时显示已发现数量与进度，可随时取消。
- **合集入队**：合集 / 主页清单支持逐条勾选、全选 / 取消全选，已下载项默认不勾选；入队时异步逐个解析并按批量默认画质（最高 / 1080P 及以下 / 720P 及以下）入队，显示 `正在加入 x/y` 进度条与当前标题，可取消；结束后自动取消成功项的勾选、保留失败项供「重试失败项」，并汇总跳过数量。开启子文件夹后，合集 / 主页任务自动保存到以合集或作者标题命名的目录。
- **批量默认画质**：设置 → 下载可限制批量解析与合集 / 主页入队的默认档位（最高画质 / 1080P 及以下 / 720P 及以下），单条结果和手动选择不受影响。
- **浏览器 Cookie**：设置 → 账号支持选择 Edge / Chrome / Firefox 作为 yt-dlp 的 Cookie 来源；优先级为 cookies.txt > 浏览器 Cookie > B 站扫码登录 Cookie，B 站扫码登录态仍用于 B 站直连接口。
- **缓存与临时文件**：设置 → 下载显示临时文件 / 缩略图 / 更新包占用，可一键清理无主临时目录、无主缩略图与旧更新包；暂停 / 失败任务的 `.part`、当前更新包与日志会保留，另可一键打开数据目录。
- **已下载档案**：按 B 站 BV+分 P、抖音作品 ID、小红书笔记 ID、快手作品 ID 或站点 ID / 规整 URL 记录已完成的下载；单条结果、批量结果与主页 / 合集列表都会显示「已下载」标记，批量解析不再默认勾选已下载项，合集入队默认跳过已下载作品；单条仍可手动再次下载。设置 → 下载里可清除记录（只清标记，不影响已保存文件）。
- **文件名模板**：设置 → 通用可开启 / 关闭「合集 / 主页按标题建子文件夹」，并填写文件名模板（留空保持原标题），支持 `{title}` `{author}` `{platform}` `{quality}` `{date}` `{index}` 占位符。
- **批量解析**：异步执行并显示 `正在解析 x/y`，可随时取消；单次链接上限与结果上限可在设置里调整（默认 10 / 24，范围 1–50 / 1–100）；主页批量抓取上限默认 30，可在「设置 → 下载」调整（范围 1–100，小红书 / 抖音最多 50）。输入框支持拖入 TXT / 纯文本链接文件。
- **任务队列**：并发数可调（默认 2，范围 1–4）；任务持久化、取消、清除已完成、失败 / 取消一键重试；排队任务可提前 / 延后；支持暂停 / 恢复，暂停保留 `.part` 临时文件，退出应用或重启后继续断点续传。
- **下载可靠性**：直链下载使用 `.part` 临时文件 + HTTP Range 续传；4xx 失效链接快速报错；支持全局限速（KB/s）与 HTTP / SOCKS 代理（解析、下载、yt-dlp 更新共用）。
- **抖音高画质通道**：先走移动端轻量接口（4 秒超时），失败再回退本机 Edge 无头模式（8 秒超时）；都拿不到时自动回退免登录三档，并在结果卡片给出失败原因与「重试高画质」。选中 H.265 / HEVC 会提示旧版 Windows 需装 HEVC 视频扩展，或用 PotPlayer / VLC 播放。
- **体验**：任务完成系统通知、最小化到系统托盘（可选，下次启动生效）、监听剪贴板自动填入链接、运行日志查看器（设置 → 关于与更新 → 查看日志）、应用自身版本更新检查。
- **应用内更新**：安装版检查到新版本后可点「下载更新」，显示下载百分比、速度与校验状态；下载完成后按 Release 的 SHA256 校验安装包，点「重启并安装」会退出当前进程、覆盖替换并自动重启（需先结束排队 / 下载中的任务）；校验失败会删除安装包并报错，开发模式仅提供 GitHub 下载入口。
- **yt-dlp 在线更新**：设置里检查最新版并热加载生效，无需重装应用（镜像源优先华为云 / 清华，再回退 PyPI）。
- **界面**：2.2 浅色工作台设计——暖白纸感背景、左侧导航栏、墨黑主按钮与珊瑚红强调色、卡片化结果区；设置分为「通用 / 账号 / 下载 / 关于与更新」四页标签，任务抽屉与日志弹窗同步重绘，桌面与窄屏自适应；版本号统一从 `version.py` 读取。2.3.1 精简首页宣传卡片、常见问题与设置项说明文字，只保留必要控件与提示。2.4.0 沿用同一版式，新增模板 / 子文件夹 / 下载记录设置项、已下载标签、批量进度条与更新下载进度条。2.5.0 合集清单改为可勾选列表，设置页新增浏览器登录态、批量默认画质与缓存清理，沿用同一套浅色工作台版式。
- **稳定性**：2.2.1 修复 pywebview 注入 JS API 时递归扫描窗口原生对象导致的启动卡顿 / 窗口「未响应」，新增注入回归测试；启动底色同步为浅色，避免黑闪。
- **2.3.0 主页批量**：首页与设置新增主页批量入口——支持 B 站 UP 主 / 合集 / 收藏夹、YouTube 频道 / 播放列表、微博等 yt-dlp 原生列表，以及登录后的无头 Edge 抓取小红书 / 抖音主页（实验性，前 50 条）；结果复用合集卡片，支持单个查看清晰度或全部按推荐画质入队；B 站风控、未登录、快手不支持等情况给出中文提示与登录入口。
- **2.4.0 优化**：补齐快手单条无水印解析（按分辨率保留最高码率）；合集 / 主页自动子文件夹与文件名模板；已下载档案与重复下载提示；主页抓取与合集入队异步进度、取消与失败重试；拖入 TXT 批量导入；安装版应用内下载、SHA256 校验与重启安装更新。
- **2.5.0 优化**：合集 / 主页清单逐条勾选、全选 / 取消全选与入队后自动去勾；批量默认画质预设（最高 / 1080P / 720P）；支持 Edge / Chrome / Firefox 浏览器 Cookie 登录态；设置页显示缓存占用并可安全清理临时文件、缩略图与旧更新包。

## 清晰度与码率

- 视频选项按「分辨率 → 码率」排序，默认选官方可给的最高画质；选项上直接标出编码格式、帧率、码率。
- B 站同分辨率有多个码率时选最高的一条（如 1080P H.264 ≈ 2.8 Mbps）；未登录通常最高 720P / 1080P 低码率，扫码登录后可拿到账号权限内的高码率 / 4K / 60 帧 / HDR 档位。MP3 统一 320 kbps 转码。
- 抖音码率由服务端按画面复杂度动态给（VBR），不是本地二次压缩。以静态图文 / 口播为主的视频，官方最高档 2K 60fps HEVC 实测也可能只有约 515 kbps（1440×2172，15,066,756 字节）；动作多、镜头快的作品码率会明显更高。闪下载原样保存官方最高一档，不转码、不降质。

## 数据与本地接口

| 场景 | 数据目录 | 说明 |
| --- | --- | --- |
| 桌面安装版 | `%LOCALAPPDATA%\ShanXiaZai\data` | 设置 `settings.json`、任务 `jobs.json`、下载档案 `download_archive.json`、应用更新包 `updates\`、B 站登录 Cookie、yt-dlp 更新包、无头 Edge 配置（小红书 / 抖音主页登录态在 `browser_profile\homepage\<平台>`）；临时文件在 `%LOCALAPPDATA%\ShanXiaZai\temp` |
| 开发模式 | 项目下 `data\` 与 `temp\` | 仅本机开发运行使用，不随仓库提交 |

- 保存目录由用户在设置或结果卡片里自选，默认使用系统下载文件夹；重名文件自动加序号，不覆盖原文件。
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

# 2) 图标二进制未入库，首次克隆后先还原（assets/app.ico、static/logo.png 等）
.\.venv\Scripts\python.exe tools\make_icon.py

# 3) 开发模式打开桌面窗口
.\.venv\Scripts\python.exe app.py

# 只跑本地服务：http://127.0.0.1:8765
.\.venv\Scripts\python.exe server.py --no-browser

# 4) 运行全部单测（当前 78 个）
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 5) 打包 onedir 版本（产物在 dist\闪下载）
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean 闪下载.spec
```

- 打包产物在 `dist\闪下载\`，可整体复制到任意目录运行（例如 `E:\AppStoreDownload\闪下载\闪下载.exe`），不绑定安装路径。
- 发布流程：更新 `version.py` 与 `tools\version_info.txt` 后，修改 `.github\release-trigger` 并推送到 `main`；GitHub Actions 会依次运行全部单测、打包 `ShanXiaZai-<版本>-win-x64.zip`、生成 `.sha256.txt`，并创建 / 更新对应 tag 的 Release。测试失败时不会发布。
- 版本号唯一来源：根目录 `version.py` 的 `VERSION`；`server.py`、前端页头页脚、Windows 文件属性（`tools\version_info.txt`）与发布产物统一跟随。
- 应用内「检查应用更新」读取 GitHub 最新 Release，与当前版本比较；安装版支持下载更新、SHA256 校验与重启替换，开发模式提供 GitHub 下载入口。
- 当前 78 个单测覆盖：直链断点续传 / 重试 / 取消保留 `.part`、运行中暂停与跨重启恢复、多链接批量解析与合集展开、异步批量进度与取消、主页链接识别与短链路由、小红书 / 抖音锚点整理与无头 Edge 合成页抓取、yt-dlp 主页列表参数与 B 站风控提示、快手单条解析与最高码率档选择、下载档案去重与已下载标记、子文件夹与文件名模板、主页抓取与合集入队的异步进度 / 取消 / 失败重试、批量默认画质预设与合集入队选档、浏览器 Cookie 优先级与设置校验、缓存安全清理（保留续传与当前更新包）、应用内更新下载 / SHA256 校验 / 替换脚本、本地 API 令牌与跨站 Origin 拒绝、设置校验持久化与日志尾行、B 站扫码登录轮询与登出（mock）、应用更新版本比较、抖音移动端快速通道与失败原因、HTTP keep-alive 请求体读取回归、界面 DOM 契约、pywebview JS API 注入回归。

## 目录结构

```text
video-downloader\
├─ app.py              桌面入口（单实例、端口选择、pywebview 窗口、关闭保护、托盘、通知、文件夹选择 API）
├─ server.py           后端（解析、队列、暂停续传、设置、B 站扫码登录、yt-dlp 热更新、主页批量、本地 HTTP API）
├─ homepages.py        主页 / 频道 / 播放列表链接识别、作品条目整理与结果构造
├─ version.py          版本与仓库信息的单一来源
├─ static\index.html   前端（单文件内联 CSS / JS）
├─ assets\             应用图标与 README 预览图（assets\readme\）
├─ tests\              单元测试（unittest，78 个用例）
├─ tools\              图标生成与 Windows 版本信息脚本
├─ docs\               UI 验收截图（本地保留，不随仓库发布）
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