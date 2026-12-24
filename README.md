# 闪下载 2.0

仿 [xtdowner.com/video](https://www.xtdowner.com/video/) 的 Windows 本地桌面视频解析下载器：原生窗口（pywebview + WebView2）+ 本地服务，只监听 `127.0.0.1`，解析与下载全部在本机完成。

## 功能

- **抖音**：粘贴分享文案 / `v.douyin.com` 短链 / `/video/` 链接。免登录无水印，多档清晰度（最高 2K H.265 60fps / 1080P / 720P / 540P，每档标编码与码率）、原声 320k MP3、封面、图集打包 ZIP。
  - 高画质通过本机系统 Edge 无头模式打开作品页，截获官方详情接口里的 `bit_rate` 多档列表；拿不到时自动回退免登录三档，并在结果卡片提示「重试高画质」。
  - 选中 H.265 / HEVC 档位时显示兼容提示（旧版 Windows 需装 HEVC 视频扩展，或用 PotPlayer / VLC 播放）。
- **B 站**：BV / av / b23.tv 短链，自动识别多 P 合集；1080P 高码率优先（同分辨率按码率排序，显示 fps 与 Mbps）、M4A、320k MP3、封面、弹幕 XML、字幕。
  - 合集支持单个分 P 查看清晰度，也支持「全部加入队列」按推荐画质批量下载。
- **批量解析**：输入框支持多行，一次粘贴多条链接 / 分享文案（单次最多 10 条链接、展开后最多 24 条结果）；合集链接自动展开为分 P 条目，可逐条勾选或一键加入下载队列。
- **全网 1000+ 站点**：通用站点走 yt-dlp，成功率取决于站点本身。
- **任务队列**：并发数可调（默认 2）、持久化、取消、清除已完成、失败 / 取消任务一键重试；关闭窗口时若有进行中任务会先确认。
- **下载可靠性**：直链下载使用 `.part` 临时文件，断线自动重试并支持 HTTP Range 断点续传；4xx 失效链接快速报错不空转。
- **yt-dlp 在线更新**：设置里可检查最新版 yt-dlp，下载后热加载生效，无需重装应用（镜像源优先华为云 / 清华，再回退 PyPI）。
- **保存目录**：结果卡片底部「更改」或设置弹窗「浏览…」，调用系统文件夹选择框，记住上次选择。
- **界面**：深色抖音 SPA 风格，任务抽屉、解析历史、设置弹窗，桌面与窄屏自适应。

## 清晰度与码率说明

- 视频选项按「分辨率 → 码率」排序，默认选官方可给的最高画质；选项上直接标出编码格式、帧率、码率。
- B 站同分辨率有多个码率时选最高的一条（如 1080P H.264 ≈ 2.8 Mbps）；MP3 统一 320 kbps 转码。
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

- 开发模式数据目录：项目下 `data\`（设置、任务记录、yt-dlp 更新包、无头 Edge 配置）与 `temp\`
- 打包后数据目录：`%LOCALAPPDATA%\ShanXiaZai\data` 与 `%LOCALAPPDATA%\ShanXiaZai\temp`
- 打包产物在 `dist\闪下载\`，可整体复制到任意目录运行（例如 `D:\Apps\闪下载\闪下载.exe`），不绑定安装路径

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

覆盖：直链断点续传 / 重试 / 取消保留 `.part`、多链接批量解析与合集展开、合集批量入队、失败任务重试、HTTP keep-alive 请求体读取回归。

## 项目结构

```
app.py                 桌面入口（单实例、端口选择、pywebview 窗口、关闭保护、文件夹选择 API）
server.py              后端（解析、队列、续传下载、设置、yt-dlp 热更新、本地 HTTP API）
static/index.html      前端（单文件内联 CSS/JS）
assets/                应用图标（app.ico / icon.png / app_256.png 等）
tests/                 单元测试（unittest）
tools/                 图标生成与版本信息脚本
docs/                  UI 截图
闪下载.spec            PyInstaller 打包配置
```

## 参考思路

交互与功能设计参考了 metube（队列 / 并发 / 保存目录）、cobalt（极简粘贴下载）、Douyin_TikTok_Download_API（分享文案提取、抖音无水印与图集）、BiliDown / Bili23-Downloader（B 站分 P、弹幕、字幕），核心代码为独立实现。

## 免责声明

仅用于个人学习与内容备份，请遵守各平台用户协议与版权规定。