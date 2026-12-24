# 闪下载 2.2.1

仿 [xtdowner.com/video](https://www.xtdowner.com/video/) 的 Windows 本地桌面视频解析下载器：原生窗口（pywebview + WebView2）+ 本地服务，只监听 `127.0.0.1`，解析与下载全部在本机完成。

## 功能

- **抖音**：粘贴分享文案 / `v.douyin.com` 短链 / `/video/` 链接。免登录无水印，多档清晰度（最高 2K H.265 60fps / 1080P / 720P / 540P，每档标编码与码率）、原声 320k MP3、封面、图集打包 ZIP。
  - 高画质先走移动端轻量接口（4 秒超时），失败再回退本机 Edge 无头模式（8 秒超时）；都拿不到时自动回退免登录三档，并在结果卡片给出明确失败原因与「重试高画质」。
  - 选中 H.265 / HEVC 档位时显示兼容提示（旧版 Windows 需装 HEVC 视频扩展，或用 PotPlayer / VLC 播放）。
- **B 站**：BV / av / b23.tv 短链，自动识别多 P 合集；1080P 高码率优先（同分辨率按码率排序，显示 fps 与 Mbps）、M4A、320k MP3、封面、弹幕 XML、字幕。
  - **扫码登录**：设置里用哔哩哔哩 App 扫码，cookie 只保存在本机应用数据目录，用于解锁 1080P 高码率 / 4K / 60 帧 / HDR，可随时退出清除。
  - 合集支持单个分 P 查看清晰度，也支持「全部加入队列」按推荐画质批量下载。
- **批量解析**：输入框支持多行，异步解析并显示进度（`正在解析 x/y`），可随时取消；单次链接上限与结果上限可在设置里调整（默认 10 / 24，范围 1–50 / 1–100）。
- **全网 1000+ 站点**：通用站点走 yt-dlp，成功率取决于站点本身。
- **任务队列**：并发数可调（默认 2）、持久化、取消、清除已完成、失败 / 取消任务一键重试；排队任务可提前 / 延后；支持**暂停 / 恢复**，暂停保留 `.part` 临时文件，**退出应用或重启后可继续断点续传**。
- **下载可靠性**：直链下载使用 `.part` 临时文件 + HTTP Range 续传；4xx 失效链接快速报错；支持全局限速（KB/s）与 HTTP/SOCKS 代理（解析、下载、yt-dlp 更新共用）。
- **体验**：任务完成系统通知、最小化到系统托盘（可选，下次启动生效）、监听剪贴板（复制链接后自动填入）、运行日志查看器（设置 → 关于与更新 → 查看运行日志）、应用自身版本更新检查。
- **yt-dlp 在线更新**：设置里可检查最新版 yt-dlp，下载后热加载生效，无需重装应用（镜像源优先华为云 / 清华，再回退 PyPI）。
- **保存目录**：结果卡片底部「更改」或设置弹窗「浏览…」，调用系统文件夹选择框，记住上次选择。
- **本地接口安全**：本地 API 每次启动生成随机访问令牌（`X-SXD-Token` / `?token=`），并校验写请求 Origin 同源，防止网页跨站调用本机下载接口。
- **界面**：2.2 全新浅色工作台设计——暖白纸感背景、左侧导航栏、墨黑主按钮与珊瑚红强调色、卡片化结果区；设置改为「通用 / 账号 / 下载 / 关于与更新」四页标签，任务抽屉与日志弹窗同步重绘，桌面与窄屏自适应；版本号统一从 `version.py` 读取。
- **稳定性**：2.2.1 修复 pywebview 注入 JS API 时递归扫描窗口原生对象导致的启动卡顿 / 窗口「未响应」，并新增注入回归测试；启动底色同步为浅色，避免黑闪。

## 清晰度与码率说明

- 视频选项按「分辨率 → 码率」排序，默认选官方可给的最高画质；选项上直接标出编码格式、帧率、码率。
- B 站同分辨率有多个码率时选最高的一条（如 1080P H.264 ≈ 2.8 Mbps）；未登录通常最高 720P / 1080P 低码率，扫码登录后可拿到账号权限内的高码率 / 4K / 60 帧 / HDR 档位。MP3 统一 320 kbps 转码。
- 抖音码率由服务端按画面复杂度动态给（VBR），不是本地二次压缩。以静态图文/口播为主的视频，官方最高档 2K 60fps HEVC 实测也只有约 515 kbps（1440×2172，15,066,756 字节）；动作多、镜头快的作品码率会明显更高。闪下载原样保存官方最高一档，不转码、不降质。

## 运行与打包

需要 Windows 10/11、Python 3.11+（开发时使用 3.13）、系统自带 WebView2 与 Edge。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 图标二进制未入库，首次克隆后先还原（assets/app.ico、static/logo.png 等）
.\.venv\Scripts\python.exe tools\make_icon.py

# 开发模式打开桌面窗口
.\.venv\Scripts\python.exe app.py
# 只跑本地服务：http://127.0.0.1:8765
.\.venv\Scripts\python.exe server.py --no-browser
# 打包 onedir 版本（产物在 dist\闪下载）
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean 闪下载.spec
```

- 开发模式数据目录：项目下 `data\`（设置、任务记录、B 站登录 cookie、yt-dlp 更新包、无头 Edge 配置）与 `temp\`
- 打包后数据目录：`%LOCALAPPDATA%\ShanXiaZai\data` 与 `%LOCALAPPDATA%\ShanXiaZai\temp`
- 打包产物在 `dist\闪下载\`，可整体复制到任意目录运行（例如 `E:\AppStoreDownload\闪下载\闪下载.exe`），不绑定安装路径

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

当前共 40 个用例，覆盖：直链断点续传 / 重试 / 取消保留 `.part`、运行中暂停与跨重启恢复、多链接批量解析与合集展开、异步批量进度与取消、本地 API 令牌与跨站 Origin 拒绝、设置校验持久化与日志尾行、B 站扫码登录轮询与登出（mock）、应用更新版本比较、抖音移动端快速通道与失败原因；以及 HTTP keep-alive 请求体读取回归、界面 DOM 契约（按钮 ID 完整、无重复 ID、设置四页标签匹配、版本回退与 `version.py` 一致）、pywebview JS API 注入回归（不递归扫描 Window/native 对象图，避免启动卡死）。

## 版本与发布

- 版本号唯一来源：根目录 `version.py` 的 `VERSION`；`server.py`、前端页头页脚、Windows 文件属性（`tools/version_info.txt`）与发布产物统一跟随。
- 发布流程：更新 `version.py` 与 `tools/version_info.txt` 后，修改 `.github/release-trigger` 并推送到 `main`，GitHub Actions 会依次运行全部单测、打包 `ShanXiaZai-<版本>-win-x64.zip`、生成 `.sha256.txt` 并创建 / 更新对应 tag 的 Release。测试失败时不会发布。
- 应用内「检查应用更新」读取 GitHub 最新 Release，与当前版本比较并给下载入口。

## 项目结构

```
app.py                 桌面入口（单实例、端口选择、pywebview 窗口、关闭保护、托盘、通知、文件夹选择 API）
server.py              后端（解析、队列、暂停续传、设置、B 站扫码登录、yt-dlp 热更新、本地 HTTP API）
version.py             版本与仓库信息的单一来源
static/index.html      前端（单文件内联 CSS/JS）
assets/                应用图标（app.ico / icon.png / app_256.png 等）
tests/                 单元测试（unittest）
tools/                 图标生成与版本信息脚本
docs/                  UI 截图
闪下载.spec            PyInstaller 打包配置
.github/               Release 自动构建与测试门禁
```

## 参考思路

交互与功能设计参考了 metube（队列 / 并发 / 保存目录）、cobalt（极简粘贴下载）、Douyin_TikTok_Download_API（分享文案提取、抖音无水印与图集）、BiliDown / Bili23-Downloader（B 站分 P、弹幕、字幕），核心代码为独立实现。

## 免责声明

仅用于个人学习与内容备份，请遵守各平台用户协议与版权规定。