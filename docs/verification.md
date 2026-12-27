# 验证记录

本机测试环境为 Apple 芯片 Mac，macOS 26.5.1、Python 3.12。音频测试使用合成定频音、离线合成讲话和自行生成的 MP4。测试资产由脚本生成，无需上次会话的音乐文件。

## 复测入口

在完整源码目录执行。下列开发命令使用 [uv](https://docs.astral.sh/uv/getting-started/installation/)，Mac 也可直接使用已准备好的 `.venv/bin/python`。Windows 的解释器位置是 `.venv\Scripts\python.exe`。

```bash
uv run --locked --inexact python scripts/check.py
uv run --locked --inexact python -m studio --prepare
uv run --locked --inexact python -m studio --doctor
uv run --locked --inexact --group browser python scripts/check.py --engine --browser --windows
```

第一条运行结构检查、契约快照、普通功能和故障测试。准备命令会按需访问上游下载工具与模型。最后一条额外启动真实引擎、隔离浏览器和 Windows x64 依赖解析。浏览器默认在 Mac 选 Chrome，在 Windows 选 Edge。可用 `STUDIO_TEST_BROWSER` 指定另一条 Playwright 浏览器通道。测试不会从个人配置读取 Cookie。

要额外验证 Windows 的安装材料，可运行 `uv run --locked --inexact python scripts/check_windows.py --stage`。命令在独立临时目录按锁文件哈希安装 Windows x64 依赖，逐项对比包名与版本，检查 FFmpeg、PyTorch CPU、libsndfile 及两个 Windows 进程组件的 PE 文件头。它会重新联网获取依赖，临时目录需要数 GB 空间，结束后自动清理。该步骤不会启动 Windows 程序。

在 Apple 芯片 Mac 上额外对照 CPU 路径，可运行以下命令。第三方库可能报告旧接口或矩形窗警告，更换窗函数会影响模型结果，修改前应重新做声部和数值对照。

```bash
STUDIO_BACKEND=cpu uv run --locked --inexact --group cpu-test python -m pytest -q tests/test_signal.py -m engine
```

### 整段视频回归

运行 `uv run --locked --inexact --group browser python -m pytest -qs tests/long_video.py`。这条命令会在单独的临时目录生成 247.25 秒的合成视频、叠加定频音和本机可用的合成讲话，并在隔离浏览器里走一遍升 5 个半音的路径。可设置 `STUDIO_TEST_SECONDS=8.25` 做短测。核对一次处理的耗时、有效帧数、编码来源及两种下载文件的频率。请记录机器、在途任务和引擎版本后再比较时间。

### 本机安装与更新

- 当前 Mac 使用 `~/Applications/伴奏工坊.app`，应用包含程序、锁文件和网页。可写的虚拟环境、模型和工具位于 `~/Library/Application Support/BackingStudio`。代码包与工作项目可分开移动。启动时只绑定本机回环端口。
- 更新菜单栏程序前先保存成品并退出。只关闭网页仍会持有运行锁。在源码根目录使用已准备好的环境执行 `.venv/bin/python -m scripts.install_macos`。这会重建并更新当前用户的这一个应用。要用 KeyShift，先运行 `.venv/bin/python -m scripts.import_keyshift "/完整路径/伴奏升降调.app"`，导入已核验版本的独立工具及许可证。导入时不会改动原应用。新版本的程序需复核后再更新允许的校验值。
- 按需指定 `STUDIO_PITCH=portable` 后运行准备命令，可对照跨平台 Rubber Band 路径。默认自动选择本机已验证的 KeyShift，缺少它、版本摘要不匹配或依赖不可用时使用跨平台命令行版。显式指定 `STUDIO_PITCH=native` 时未通过校验会停用变调。Windows 无需 Swift。测试中断后查看任务列表和启动窗口反馈，避免把界面可见等同于工具都能使用。
- 需要保留正在运行的旧版时，可运行 `.venv/bin/python -m scripts.install_macos --side-by-side`。应用名与数据目录会附加版本号，例如 `~/Applications/伴奏工坊 0.2.0.app` 和 `~/Library/Application Support/BackingStudio-0.2.0`。两个版本有各自的运行锁、模型、虚拟环境和菜单项，不共享任务。完成验证后，常规原位升级仍要求退出目标版本。
- 安装后可运行 `open -W -n "$HOME/Applications/伴奏工坊.app" --args --check-launch`。本地程序会打开服务、发起主页请求并退出。核对 `~/Library/Application Support/BackingStudio/launch-check.txt` 有新的成功时间，再用 `codesign --verify --strict "$HOME/Applications/伴奏工坊.app"` 检查应用。回执只验证启动、访问与关闭，不能代替真实音频处理。

## 证据和局限

2026 年 12 月 27 日，0.2.0 在本机完成常规、真实引擎和隔离浏览器测试，共 129 项通过。另行验证了 CPU 后端、便携升降调组件及整段视频。固定的音频样本有助于检查方向、帧数与错配，无法取代用户对具体歌曲的试听。

| 检查项 | 已观察结果 | 不能据此推断 |
| --- | --- | --- |
| 旧 A 版与新 MLX 插件 | 18 秒、48 kHz 合成输入，均输出 864000 帧，最大绝对采样差约 5.96×10⁻⁸ | 所有歌曲均无气声或结果完全一样 |
| MLX 与 PyTorch CPU | 同一 8 秒混合样本，两条路径波形相关系数约 0.999999994，差值标准差约 −101 dBFS | Windows 的速度、安装成功率和所有硬件的数值一致性 |
| 声部方向 | 讲话叠加定频音，输出对两个输入做最小二乘拟合。两条路径的定频音系数约 0.989，讲话系数约 0.00058 | 讲话系数不能换算成真实歌曲的人声去除率 |
| 原调和再次变调 | 8 秒、48 kHz、440 Hz 的 MP4 经分离后，从同一份母带依次生成原调、升 2、降 3、升 6 四版。Mac 原生和跨平台两条路径均为 384000 帧，测得 440、493.875、370、622.25 Hz | 所有复杂乐器和高幅度变调都没有失真 |
| 复用 KeyShift 编码 | 另一组 44.1 kHz 输入经多次换调，下载文件和对应步骤生成的 M4A 的 SHA-256 完全相同，回到零半音时还原了未变调母带 | 不同平台或不同次编码会逐字节相同 |
| 长视频 | 247.25 秒合成 MP4，升 5 个半音实测 587.33 Hz。AAC-LC 与 24 位 WAV 都为 48 kHz 立体声、11868000 个有效帧。安装版两轮分别用时 732.36 秒、670.46 秒，成品分别约 8.03 MB 和 71.21 MB | 真实歌曲相同文件大小或变调听感 |
| 0.2.0 解析预览 | B 站公开链接返回三档独立音轨，约 191、133、67 kbps，时长 554.117 秒，预计 M4A 约 22.2 MB。YouTube 公开请求提示需要登录或访问受限 | 所有视频都提供独立曲名和固定码率，或已验证本版 YouTube 登录解析 |
| 0.2.0 锁定音轨 | 本机 HTTP 记录解析期间无媒体请求。选择低档后只有该文件被请求，WAV 回读为 660 Hz。另测单轨、带画面源、缺少时长、取消解析、配置变更、过期和原格式消失 | 真实平台所有清晰度可取、预计大小等于成品大小 |
| 0.1.0 真实平台解析 | 经当时授权，对 B 站和 YouTube 各一条视频使用同一个指定配置。仅模拟解析，均得到音频格式和时长，未下载媒体 | 网站要求登录、所有视频都可用或整首线上取流已实测 |
| 链接取流 | 仅将站点元数据换成本地测试数据，真实 yt-dlp 从本机 HTTP 端点读取合成音频。浏览器端以 YouTube URL 测提取和移除，以 B 站分 P 链接测 5 步流程、降 3 个半音和两种下载 | 外部平台长期可用性 |
| 浏览器操作 | 隔离的 Chrome 窗口提交生成的 MP4，刷新恢复，试听、跳转、下载并取消另一份任务。另测浏览器勾选、重置以及多种页面宽度 | 真机小屏及所有浏览器的视觉和音频兼容性 |
| 替换插件 | 在临时副本新增一个音量减半插件并改组装入口。其余文件保持原样，真实工作进程导出的 WAV 与预期最大误差约 1.19×10⁻⁷ | 一切未来功能都只需改两个文件 |
| 平台准备 | Windows x64 在 Python 3.12 下解析并临时安装 60 个二进制依赖，核对 5 个关键文件的架构。另核对了安装器和工具压缩包。在 Mac 上限制工具搜索路径后，使用随依赖提供的 FFmpeg、PyTorch CPU 和 Rubber Band 跑通本地视频、模拟链接和连续换调 | Windows 原生启动、系统授权、进程取消和运行性能 |

同一台 Mac 上复测跨平台的组件组合，可用以下命令。先以便携模式运行准备命令，确保本地已安装相应组件。临时缩短工具搜索路径的目的，是验证缺少 Homebrew FFmpeg 时的行为。

```bash
STUDIO_PITCH=portable uv run --locked --inexact --group browser --group cpu-test python -m studio --prepare
STUDIO_BACKEND=cpu STUDIO_PITCH=portable PATH=/usr/bin:/bin .venv/bin/python -m pytest -q tests/test_browser.py tests/test_pitch.py -m engine
```

## A 版如何固定

[分离插件](../studio/plugins/roformer/__init__.py) 固定了 Resurrection Unwa 模型与配置的校验值。处理前把模型输入缩放至 0.72，并转为 44.1 kHz。若超出归一化范围再做一次整体缩放。用 FP32、单批、4 秒步进和 Hamming 重叠合成。直接取模型的伴奏预测，避免旧工具的声部文件名误导。48 kHz 输入通过在原采样率上扣除人声残差恢复，避免给完整混音重复降采样。旧命令行对照只用于开发验收，日常程序不依赖旧缓存。[MLX 实现](https://github.com/ssmall256/mlx-audio-separator) [PyTorch 实现](https://github.com/lucidrains/BS-RoFormer) [模型来源](https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs)

![原调母带与导出分支](./diagrams/audio-path.svg)

## 故障验证

在变调、峰值检查和编码阶段实际中止 KeyShift，取消后未见残留子进程或新增的系统临时音频目录。早期启动器直接读取文稿目录的脚本会触发 macOS 访问提示。安装版将代码放在应用包内部后，通过了直接启动和系统启动的回执检查。

首轮独立实现评审由 Newton 只读检查冻结副本，主会话复核并修正了五处问题。覆盖浏览器配置被替换、取消时断开连接、复用母带被原地写入、切换算法后仍准备旧组件、错误的导出结果被发布。对应 [回归用例](../tests/test_regressions.py)。该次评审范围限于当时的实现，后续接入的工具另行实测。

第二轮独立实现评审由 Pascal 只读检查安装与音频插件。修正运行中覆盖安装、旧版 KeyShift 阻断自动回退、工作副本污染下一次重做、局部音轨缺失和变调契约接受零半音。自动测试使用临时目录模拟安装与运行互斥。实际安装器在长视频分离期间被拒绝，程序、工具和模型清单的文件标识、大小和修改时间没有变化。该任务随后完成升调、回读、试听和两份文件下载，保留了 KeyShift 编码。安装锁被占用时，Swift 启动检查返回失败且未更新成功回执。[安装用例](../tests/test_packaging.py) [升降调用例](../tests/test_pitch.py) [契约用例](../tests/test_boundaries.py)

导出校验按 0.1 秒逐段核对，另查全曲误差。选用中间约一成被消音的等长 M4A 时，导出器会改用完整母带编码。换用错误内容的 M4A、WAV 或伪造峰值的导出器时，成品检查拒绝发布。首次分段核对把静音后边界上的窄脉冲误判为不匹配，保留相邻 AAC 编码块的误差余量后，44.1 和 48 kHz 各九组测试通过，涵盖脉冲、弱音、渐弱、宽带噪声与反相声道。该检查针对明显错配，不能评价听感好坏。

使用损坏文件、静音、非媒体内容、额外参数、匿名跨站请求、工作进程异常退出、超时和取消待处理任务验证失败路径。附带的 M4A 还测试了内容不对应、损坏和正常复用。[接口用例](../tests/test_api.py) [导出用例](../tests/test_export.py)

## 移植与分发前的待验项

在干净 Windows x64 机器上用普通账户解压到含中文和空格的可写路径，双击启动。执行上述验证，特别检查原生浏览器是否允许读取所选配置、下载时取消后子进程是否退出、中文文件名下载和卸载后临时目录是否清理。未为本次测试唤醒既有虚拟机。

`python scripts/bundle.py` 只打源码包。Mac 菜单栏启动器可以用 `scripts/build_macos.sh` 在 Apple 芯片 Mac 本机重建，依赖命令行开发工具，当前采用本地临时签名。将来做可对外分发的安装包，还需逐项核对模型权重及依赖的再分发许可、签名、公证、安装和升级路径。Rubber Band 的项目方提供 GPL 与商业许可选项。[Rubber Band 官方说明](https://breakfastquay.com/rubberband/)
