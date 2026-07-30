# Karaoke Lite

一个面向飞牛 NAS / fnOS 的家庭 KTV 轻量后台，用来管理本地 MV、伴奏、人声文件，并适配安卓 TV 点歌端接口。

项目目标很简单：把 NAS 当作家庭 KTV 媒体库和点歌后台。媒体文件放到指定目录后，系统可以扫描入库、识别歌名歌手、管理歌单、记录点歌数据，并提供兼容安卓 TV 客户端的接口。

## 功能特性
![img.png](img.png)
![img_1.png](img_1.png)
- 飞牛 NAS 原生应用打包，依赖 `python312`，不需要 Docker。
- SQLite 本地数据库，适合轻量部署和家庭局域网使用。
- 支持注册、登录、管理员和普通用户角色。
- 歌单管理：管理已解析目录中 MV、伴奏、人声齐全的歌曲，并支持编辑歌名、歌手和媒体试听。
- 歌手管理：维护歌手资料，内置一批常见歌手测试数据。
- 点歌记录：记录用户点歌行为，用于热门统计和常点分析。
- 首页统计：歌曲数、可点歌曲、累计点歌、队列歌曲、解析任务、用户数量。
- 热门统计：热门歌曲、热门歌手、区间点歌热度。
- 系统配置：媒体目录、解析配置、Demucs 依赖安装、PyPI 镜像配置。
- 解析管理：扫描待解析目录，按队列解析 MV，支持暂停、继续、重新解析覆盖。
- 媒体试听：管理页面可试看 MV、试听伴奏、试听人声。
- 安卓端接口兼容：提供 `/captchaImage`、`/login`、`/karaoke/client/mv/list`、`/karaoke/client/song/list` 等接口。

## 使用方式：
1. 下载[karaoke-lite.fpk](karaoke-lite.fpk)，上传到飞牛安装服务端
2. 下载[app-debug.apk](app-debug.apk)，上传到安卓或TV电视端，进行安装
3. 资源安装和处理（两种方式）
   1. 寻找mv资源放到对应目录下进行解析（先在配置页面安装Demucs）
   2. 直接找到对于的无声mv文件+伴奏文件+人声文件放到已解析目录进行识别
4. 安卓端输入ip+端口 输入账号密码开始K歌

## 项目结构

```text
nas-karaoke/
├── README.md
├── fnpack-1.2.3-darwin-arm64
├── karaoke-lite.fpk
└── karaoke-lite/
    ├── manifest
    ├── config/
    │   ├── privilege
    │   └── resource
    ├── cmd/
    │   ├── main
    │   ├── install_init
    │   ├── install_callback
    │   ├── upgrade_init
    │   ├── upgrade_callback
    │   ├── uninstall_init
    │   └── uninstall_callback
    └── app/
        ├── server/
        │   ├── server.py
        │   └── public/index.html
        └── ui/
            ├── config
            └── images/
```

## 媒体目录规范

应用默认使用飞牛应用共享目录中的 `karaoke-lite/media`，并分成两个子目录：

```text
karaoke-lite/media/
├── pending/   # 待解析目录，放原始 MV
└── parsed/    # 已解析目录，放可点播的 MV / 伴奏 / 人声
```

推荐文件命名格式：

```text
歌名-歌手-mv.mp4
歌名-歌手-伴奏.mp3 / wav
歌名-歌手-人声.mp3 / wav
```

示例：

```text
晴天-周杰伦-mv.mp4
晴天-周杰伦-伴奏.mp3
晴天-周杰伦-人声.mp3
```

待解析目录中只需要放原始 MV。解析模块只负责生成无声 MV、伴奏和人声，并按上述格式覆盖写入已解析目录；文件全部落盘后，系统会自动调用已解析目录识别，统一增删更新歌单数据库。

待解析目录不会直接写入歌单数据库，解析任务也不依赖歌曲记录。歌单数据始终以已解析目录的识别结果为准，手动点击“识别已解析目录”也会执行同样的同步逻辑。

## 安装使用

### 方式一：安装 FPK

1. 打包生成 `karaoke-lite.fpk`。
2. 在飞牛应用中心中选择手动安装。
3. 安装完成后打开「家庭KTV轻量后台」。
4. 使用默认管理员登录。

默认账号：

```text
用户名：admin
密码：admin123
```

首次登录后建议在「用户管理」中创建新管理员账号，并修改或停用默认账号。

### 方式二：本地开发运行

进入服务端目录：

```bash
cd karaoke-lite/app/server
```

启动服务：

```bash
PORT=18081 \
DATA_DIR=./data \
MEDIA_DIR=./media \
PENDING_DIR=./media/pending \
PARSED_DIR=./media/parsed \
ALLOW_REGISTER=true \
SCAN_ON_STARTUP=true \
python3 server.py
```

访问：

```text
http://127.0.0.1:18081
```

## 打包

在仓库根目录执行：

```bash
./fnpack-1.2.3-darwin-arm64 build -d ./karaoke-lite
```

打包成功后会生成：

```text
karaoke-lite.fpk
```

## 解析能力

系统只使用 Demucs 进行人声 / 伴奏分离，不再提供 ffmpeg 轻量分离或自定义外部分离命令。生成 MV 时仅使用 FFmpeg 复制视频流并移除原音轨，不参与人声分离。

解析时会优先尝试可用的 GPU 加速，例如 NVIDIA CUDA、AMD ROCm、Apple Metal；如果不可用或执行失败，会自动切换到 CPU。Demucs 分离后的伴奏和人声默认保存为 WAV 文件。

默认解析队列是暂停状态，避免安装后自动占用 NAS 资源。你可以进入「解析管理」查看待解析 MV，然后手动开始队列。

在「系统配置」中可以配置：

- Demucs 安装包和 PyPI 镜像
- 扫描后是否自动加入解析任务

### Demucs 说明

Demucs 依赖 PyTorch / Torchaudio，首次安装会占用一定时间和磁盘空间。低内存设备建议减少同时解析任务，避免系统内存压力过大。

如果 NAS 无法使用 GPU，系统会尝试 CPU 方案。CPU 分离速度较慢，这是正常现象。

## 安卓 TV 接口兼容

为了适配现有安卓 TV 客户端，服务端提供若干兼容接口：

```text
GET  /captchaImage
POST /login
POST /register
GET  /karaoke/client/mv/list
GET  /karaoke/client/song/list
POST /karaoke/client/song/add
POST /karaoke/client/song/remove
POST /karaoke/client/song/top
POST /karaoke/client/song/cut
POST /karaoke/client/heartbeat
GET  /media/{id}/mv
GET  /media/{id}/accompaniment
GET  /media/{id}/vocals
```

安卓端只需要把服务器地址配置为后台地址即可，例如：

```text
http://NAS_IP:18081
```

如果通过反向代理或公网域名访问，请确保代理支持大文件 Range 请求，否则视频拖动和播放可能不稳定。

## 管理页面

后台页面包含：

- 首页统计
- 歌单管理
- 解析管理
- 歌手管理
- 点歌记录
- 系统配置
- 用户管理

其中「歌单管理」用于维护歌曲资料和试听媒体，「解析管理」用于处理待解析 MV，「系统配置」用于维护目录和分离器参数。

## 常见问题

### 1. 伴奏和人声没有分开？

请优先确认已经安装 Demucs，并且模型缓存目录、运行缓存目录对应用运行用户可写。当前版本不再提供 ffmpeg 轻量解析或自定义外部分离命令。

### 2. 解析很慢？

人声分离本身比较吃 CPU / GPU。NAS 如果没有可用 GPU，CPU 解析可能需要较长时间。建议一次只解析少量任务。

### 3. 页面能打开，但安卓端无法播放？

检查以下几项：

- 安卓端服务器地址是否正确。
- 登录账号密码是否正确。
- 歌曲是否有 MV、伴奏、人声路径。
- 反向代理是否支持 Range 请求。
- NAS 防火墙是否放行服务端口。

### 4. 安装 Demucs 报权限问题？

应用会把 Python 包和模型缓存放在应用数据目录中。如果出现权限问题，请确认应用数据目录归属和运行用户权限正确。

## 开发说明

服务端使用 Python 标准库实现 HTTP 服务，尽量减少第三方依赖：

- `http.server` 提供 Web 服务。
- `sqlite3` 存储用户、歌曲、歌手、队列、日志和配置。
- `subprocess` 调用 Demucs 处理人声 / 伴奏分离。
- `ThreadingHTTPServer` 和后台线程处理解析队列。

核心文件：

```text
karaoke-lite/app/server/server.py
karaoke-lite/app/server/public/index.html
karaoke-lite/cmd/main
karaoke-lite/manifest
```

## 免责声明

本项目仅用于个人学习、技术研究和家庭私有环境使用，项目本身不提供、不内置、不分发任何 MV、音乐、歌词、伴奏、人声、模型权重或其他受版权保护的媒体资源。

使用者通过本项目扫描、管理、解析、播放的所有媒体文件，均应由使用者自行确认来源合法性，并确保已经取得相应授权或符合所在地法律法规允许的使用范围。因使用者上传、下载、转换、解析、传播或公开播放相关内容而产生的版权、邻接权、肖像权、隐私权、网络传播权等纠纷，均由使用者自行承担。

项目中的人声 / 伴奏分离能力依赖 Demucs。分离结果可能存在音质损失、识别错误、伴奏残留、人声残留等情况，不保证解析效果满足商业使用、公开演出、内容分发或其他高可靠场景。

请勿将本项目用于盗版传播、商业曲库分发、未经授权的公开点播、规避版权保护、批量下载侵权资源或其他违反法律法规及平台规则的用途。开发者不对任何因不当使用本项目造成的直接或间接损失承担责任。

本项目以现状提供，不承诺持续维护、兼容所有设备或保证数据绝对安全。部署前请自行备份数据库和媒体文件，并根据实际网络环境做好账号、端口、反向代理和访问权限控制。

如果你计划将本项目用于公开场所、商业经营、线上服务或多人共享服务，请提前咨询专业法律意见，并自行取得所需授权。

如您下载任何相关任何内容，代表您认可上述条约

## 赞助 coffee
ps:赞助可得群主十年研发功力传功
![img_2.png](img_2.png)

## 赞助名单：


|  渠道   |  用户   |  金额   |
| --- | --- |--- |
|  微信   |  1234 |   10元  |


## 交流群
![img_4.png](img_4.png)

## 狗群主微信
![img_3.png](img_3.png)
