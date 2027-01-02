# 骁龙 SM8975 裸机驱动库

[![Check](https://github.com/JohnsonGee/UniXNU-sm8975-common/actions/workflows/check.yml/badge.svg)](https://github.com/JohnsonGee/UniXNU-sm8975-common/actions/workflows/check.yml)
[![MPL-2.0](https://img.shields.io/badge/license-MPL--2.0-blue)](LICENSE)

中文 | [English](README.en.md)

Snapdragon 8 Elite Extreme Gen 6（SM8975，代号 Art）的裸机驱动库，给在这颗芯片上移植 XNU 的设备使用。它负责打开供电、时钟和总线，启动各个控制器，并和芯片里的其他处理器通信。

**目前只在模拟硬件上测试过，还没有在真机上运行。**

## 能做什么

| 目录 | 内容 | 说明 |
| --- | --- | --- |
| [`kits/ArtCore`](docs/kits/core.md) | 引脚、安全世界调用、签名固件解析 | 其他目录的基础 |
| [`kits/ArtPower`](docs/kits/power.md) | 供电和带宽投票、时钟、电源域、复位、电源管理芯片的引脚和温度 | 85 个时钟、17 个电源域、29 条带宽路径 |
| [`kits/ArtLinks`](docs/kits/links.md) | I²C、UFS 存储、USB、PCIe、Wi-Fi 固件装载 | 含各自的 PHY 启动 |
| [`kits/ArtRemote`](docs/kits/remote.md) | 共享内存、处理器间中断、GLINK 通道、QRTR 消息和服务发现、ADSP 启停、给 ADSP 读的文件 | 音频、传感器和基带都要用到 |
| [`kits/ArtAudio`](docs/kits/audio.md) | 经 ADSP 播放和录音（AudioReach），转换采样率和声道 | 不含音量、校准和扬声器保护 |
| [`kits/ArtSensor`](docs/kits/sensor.md) | 经 ADSP 查找传感器、开关和读数 | 加速度、陀螺仪、光线、接近等 |
| [`kits/ArtGpu`](docs/kits/gpu.md) | Adreno 850 v2 的电源处理器、初始化和命令提交 | 不含 Metal 前端 |
| [`kits/ArtDisplay`](docs/kits/display.md) | 两块屏幕：面板描述、开关、送帧，显示协处理器启停 | 屏幕硬件由显示固件控制，这里和它通信 |
| [`kits/ArtCamera`](docs/kits/camera.md) | CSI PHY、RAW 图像接收、测试图案 | 不含图像处理 |

[`patches/`](docs/native-metal.md) 让 UniXNU 的 Metal 驱动 NativeMetal 和它用的 Mesa 编译器认识 Adreno 850，改动约 200 行。

`dts/`、`soc.toml` 和 `configs/` 是 UniXNU 读取的芯片描述，包括处理器、中断控制器和计时器。

视频编解码和基带协议还没有做，顺序见[路线图](docs/roadmap.md)。

## 设计

- **不认识具体手机。** 引脚、电压范围、内存地址由设备仓库传进来。
- **不依赖任何东西。** 纯 C11，没有内存分配，连 `memset` 都不需要，可以直接链接进内核。
- **出错就停。** 每一步都确认硬件的回应。结果不明时不再碰这块硬件，直到确认停下。
- **一个主人。** 同一块硬件只由一处代码控制，调用者负责排队。

细节见[架构](docs/architecture.md)。

## 使用

在设备仓库的 `feeds.toml` 里固定一个提交：

```toml
[[source]]
name = "sm8975"
kind = "soc"
git = "https://github.com/JohnsonGee/UniXNU-sm8975-common"
commit = "<40 位提交号>"
```

把 `kits/` 加进头文件路径，然后按目录引用：

```c
#include "ArtPower/Clock.h"
```

现成的例子是 [UniXNU-madrid](https://github.com/JohnsonGee/UniXNU-madrid)（小米 18 Pro Max）。

## 检查

需要 Python 3.11、clang、LLVM 和 dtc，Linux、macOS 和 Windows 都可以：

```sh
python3 tools/check.py          # 全部
python3 tools/check.py ufs usb  # 只跑这两项
```

测试用模拟硬件检查每一次寄存器访问，并逐次注入故障，见[测试](docs/testing.md)。

## 参与

先看[贡献指南](CONTRIBUTING.md)。最有帮助的是真机读数和对照记录。

## 许可

[MPL-2.0](LICENSE)，版权归 JohnsonGee 所有。可以自由使用，包括商用。修改过的文件在分发时要以同样的许可公开，并保留版权声明。

寄存器资料来自公开的内核源码，以及对原厂固件的核对，没有复制其中的代码。本仓库不含任何固件。与高通、小米和苹果没有关系。