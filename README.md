<div align="center">
  <img src="assets/readme/icon.png" width="112" alt="闪下载应用图标">
  <h1>闪下载 · Windows 本地视频解析下载器</h1>
  <p>粘贴链接，原画保存。抖音 / B 站 / 全网 1000+ 站点，解析与下载全部在本机完成。</p>
  <p>
    <a href="https://github.com/DZM520/shanxiazai/releases/latest"><img alt="下载安装" src="https://img.shields.io/badge/下载安装-GitHub%20Release-d94b3d?style=flat-square"></a>
    <a href="https://github.com/DZM520/shanxiazai/releases/latest"><img alt="最新版本" src="https://img.shields.io/github/v/release/DZM520/shanxiazai?style=flat-square&label=最新版本"></a>
    <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%2F%2011%2064位-0078d4?style=flat-square">
    <img alt="本地运行" src="https://img.shields.io/badge/本地运行-127.0.0.1-e99043?style=flat-square">
    <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/DZM520/shanxiazai?style=flat-square&label=License"></a>
  </p>
</div>

---

## 界面预览

![闪下载工作台首页](assets/readme/preview.jpg)

## 下载安装

| 端 | 安装包 | 适用 | 说明 |
| --- | --- | --- | --- |
| Windows | [ShanXiaZai-2.3.0-win-x64.zip](https://github.com/DZM520/shanxiazai/releases/download/v2.3.0/ShanXiaZai-2.3.0-win-x64.zip) | Windows 10 / 11 64 位 | 免安装 onedir 压缩包，解压后运行 `闪下载.exe`；保存目录可在应用内自选 |

- **校验文件**：<https://github.com/DZM520/shanxiazai/releases/download/v2.3.0/ShanXiaZai-2.3.0-win-x64.zip.sha256.txt>
- **全部版本**：<https://github.com/DZM520/shanxiazai/releases>
- 需要 Windows 10 / 11、WebView2 Runtime 与 Edge；未签名压缩包若被系统拦截，点「更多信息 → 仍要运行」。

## 快速开始

1. 解压 zip，双击 `闪下载.exe`。
2. 粘贴视频 / 主页 / 合集链接或分享文案；每行一条可批量解析。
3. 选择清晰度，或点「全部加入队列（推荐画质）」。保存目录可点「更改」自选。
4. 在「任务中心」查看进度、暂停 / 继续、重试或打开所在文件夹。

> B 站高码率 / UP 主主页需在「设置 → 账号」扫码登录；小红书 / 抖音主页先在「设置 → 账号 → 主页批量抓取登录」打开对应浏览器登录一次。

## 支持范围

| 平台 | 输入 | 说明 |
| --- | --- | --- |
| 抖音 | 分享文案 / 短链 / 视频链接；`/user/` 主页（实验性） | 单条免登录无水印，最高 2K H.265 60fps，支持 MP3 / 封面 / 图集；主页登录后抓取前 50 个作品 |
| B 站 | BV / av / `b23.tv`；UP 主、合集 / 系列 / 收藏夹 | 1080P 高码率优先，4K / 60 帧 / HDR 需登录；主页走投稿接口，风控时先扫码登录 |
| 小红书 | 单条分享链接；`/user/profile/…` 主页（实验性） | 主页登录后抓取前 50 个作品，遇验证码或改版可能失败 |
| YouTube / 其他列表 | 频道、播放列表等 yt-dlp 原生列表 | 按 yt-dlp 支持范围解析并批量入队 |
| 全网 1000+ 站点 | 视频页面链接 | 走 yt-dlp，成功率取决于站点 |
| 快手主页 | — | 暂不支持 |

## 功能

- **高码率优先**：按分辨率、码率排序，标出编码 / 帧率 / 码率；MP3 统一 320 kbps。
- **队列与续传**：并发 1–4，支持暂停 / 恢复，退出或重启后继续断点续传。
- **批量**：多链接异步解析、主页 / 合集一次入队、全局限速与代理。
- **体验**：系统通知、托盘、剪贴板监听、运行日志、应用更新检查、yt-dlp 热更新。
- **安全**：只监听 `127.0.0.1`，本地 API 使用随机令牌与 Origin 校验；设置与任务只存本机。

## 清晰度与码率

- 默认选官方最高画质；同分辨率选最高码率。
- 抖音码率为服务端动态 VBR；闪下载原样保存，不二次压缩或转码。
- B 站未登录通常最高 720P / 1080P 低码率；登录后可取账号权限内的高码率 / 4K / 60 帧 / HDR。

## 数据与接口

| 路径 | 说明 |
| --- | --- |
| `%LOCALAPPDATA%\ShanXiaZai\data` | `settings.json`、`jobs.json`、B 站 Cookie、yt-dlp 更新、主页抓取浏览器配置 |
| `%LOCALAPPDATA%\ShanXiaZai\temp` | 临时文件 |

- 保存目录可自行选择，默认系统下载目录；重名自动加序号，不覆盖原文件。
- 常用接口：`GET /api/health`、`POST /api/parse`、`POST /api/parse-batch`、`GET|POST /api/settings`、`GET|POST /api/jobs`、`POST /api/playlist-jobs`、`POST /api/homepage/login`。

## 本地运行与打包

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools\make_icon.py
.\.venv\Scripts\python.exe app.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean 闪下载.spec
```

- 产物在 `dist\闪下载`，可整体复制到任意目录运行。
- 发布：更新 `version.py` 与 `tools\version_info.txt`，修改 `.github\release-trigger` 并推送 `main`；Actions 测试通过后自动打包并发布 Release。

## 目录结构

```text
video-downloader\
├─ app.py              桌面入口
├─ server.py           本地服务与下载队列
├─ homepages.py        主页 / 列表识别与作品整理
├─ static\index.html   前端界面
├─ version.py          版本唯一来源
├─ tests\              53 个单测
├─ assets\ docs\ tools\
├─ 闪下载.spec
└─ .github\            测试门禁与 Release 工作流
```

## 参考与声明

- 交互参考 metube、cobalt、Douyin_TikTok_Download_API、BiliDown / Bili23-Downloader，核心代码独立实现。
- 仅用于个人学习与内容备份，遵守各平台协议与版权规定；设置、Cookie 与日志不要外传。