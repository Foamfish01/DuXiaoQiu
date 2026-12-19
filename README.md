# 笃小球 · DuXiaoQiu

一只会眨眼、会看向你、还会跟着对话变换表情的开源圆屏桌宠。用电脑或 Android 连接一块 ESP32-S3，也可以直接在浏览器里玩。

**[打开在线体验](https://foamfish01.github.io/DuXiaoQiu/)** · [电脑控制台](#电脑控制台) · [圆屏固件](#圆屏固件) · [安卓遥控器](#安卓遥控器)

[![笃小球在线演示](docs/share.png)](https://foamfish01.github.io/DuXiaoQiu/)

## 先玩一分钟

1. 在展示页点「模拟连接」，选择找到的虚拟设备 DeskPet。网页不使用真实蓝牙或麦克风。
2. 拖动小球，让它看向手指。方向键也可以控制，Home 键回正。点击表情栏右侧的箭头，切到第二组。
3. 选「聊一句」，试试「我今天拿奖了！」。它会侧头听、抬眼思考，再换成喜欢的表情。展示站用三段预设台词，真实语音在电脑控制台中配置。

`docs/` 是完整静态站。用 `python -m http.server 8080 --bind 127.0.0.1 --directory docs` 即可在 http://127.0.0.1:8080 预览。

## 电脑控制台

推荐 Python 3.12 和较新的 Edge 或 Chrome。在仓库根目录使用独立虚拟环境。

```sh
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS 或 Linux 使用 source .venv/bin/activate
python -m pip install -r requirements.txt
python server/server.py --fake --open
```

打开 http://127.0.0.1:8000 。`--fake` 可在无硬件时体验完整控制台。连接真实桌宠时，先停止演示服务，再运行 `python server/server.py --ble --open`。控制台只供本机使用，请保留默认回环地址。使用摄像头跟随时可额外安装 `opencv-python==4.10.0.84`。电脑与手机轮流连接，切换前在设备页断开蓝牙。

### 语音对话

在「对话 → 配置 API」填入兼容 Chat Completions 的 HTTPS 根地址、模型名和密钥。支持增量回复、朗读、重播和停止。默认只在本次后台运行期间保留配置。Windows 用户可选择当前账户加密保存。不要把密钥提交到仓库、贴到 issue 或放入公开页面。

- 先用文字提问。点「说一句」直接听写，或点「连续唤醒」，说「笃小球，今天做点什么」。换页或停止可退出持续听写。
- 浏览器听写与朗读可能使用浏览器厂商的在线服务。也可以配置同一服务商的转写模型、语音合成模型与音色。转写在判断唤醒词之前进行，启用转写接口后，每段有效语音会发送给该服务商。请在合适的场所使用。
- 最近六轮对话可能随新问题发送至模型。接口用量可能产生费用。网页不会自动安装模型，浏览器支持程度和模型能力取决于所选服务。
- 蓝牙只传递动作与控制命令。声音由电脑采集和播放。浏览器朗读时模拟说话节奏，使用语音合成接口时从播放音频提取音量。

## 圆屏固件

硬件目标为 [微雪 ESP32-S3-LCD-2.8C](https://www.waveshare.com/wiki/ESP32-S3-LCD-2.8C)，480 × 480 ST7701 圆屏。本仓库提供固件、表情渲染与板级适配，外壳和磁悬浮底座需要另行准备。只使用 BLE 或 USB 串口，公开固件已移除备用热点。

在厂商页面下载 `ESP32-S3-LCD-2.8C-Demo.zip`。适配脚本在本机读取其中的 `Arduino/examples/LVGL_Arduino`，对照原文件摘要，应用本项目的双缓冲和背光等修改。若厂商包已更新，脚本会中止，避免把差异应用到不兼容的版本。

```sh
python prepare_board.py ESP32-S3-LCD-2.8C-Demo.zip
arduino-cli compile --fqbn esp32:esp32:waveshare_esp32_s3_touch_lcd_28 --build-path build DeskPetFirmware
```

使用已安装 ESP32 Arduino Core 3.3.10 的 Arduino CLI，建议英文构建路径。此 FQBN 是本项目使用的开发板配置。首次上传前请核对板型、分区和串口。后续升级可在控制台「设备」页选择本机编译的应用固件。使用可信固件，升级中请保持供电。

串口调试波特率为 2000000，每个命令以换行结束。可用 `PING`、`STATUS`、`EXPR:happy`、`GAZE:30:-25`、`GAZE:CENTER`。依次发送 `ACT:L`、`ACT:T`、`ACT:S:love`、`ACT:V:75`、`ACT:OFF` 可体验倾听、思考、回应、口型和恢复。

## 安卓遥控器

使用 JDK 17 或更高版本、Android SDK Platform 34 和 Build Tools 35.0.0。设置 `ANDROID_HOME` 后运行 `python build_android.py`。产物为 `android/deskpet-unsigned.apk`，需使用自己的证书签名后安装。升级请保持同一签名。此仓库不含私人签名材料。

## 修改与测试

- `python -m unittest discover -s server -v` 使用模拟设备和模拟 API 运行回归测试。
- `artwork/generate.cjs` 生成 PNG 图层、安卓图标与 `Artwork.h`。已附生成结果。修改后在 artwork 目录执行 `npm ci` 和 `npm run generate`。
- `server/static/face.js` 是预览渲染器。修改后同步更新 `docs/static/face.js` 和站点使用的图层。公开体验页独立于本机服务。

项目原创代码和表情图层采用 [MIT 许可](LICENSE)。第三方库与厂商示例由各自的权利人提供，适用各自的许可。
