# 小波桌宠（Windows 独立桌面宠物）

| 项目 | 内容 |
|---|---|
| 对象 | 独立 Windows 桌面宠物「小波」 |
| 运行环境 | Windows 10/11；源码运行需 Python 3（运行时只用标准库），打包后的 exe 无需安装 Python |
| 程序目录 | `D:\xiaobo\xiaobo-pet\` |
| 与 OpenCode 的关系 | 无。不安装插件、不订阅任何应用状态或事件 |

## 要点

- 一只透明、无边框的悬浮小猫：端坐待机，隔一会儿自己随机表演一个安静的日常动作。
- 启动即显示在主屏右下角，不依赖 OpenCode 或其它应用。
- 24 个动作**每一个都能手动触发**：右键菜单「手动触发动作（24）」里按分组全部列出。
- 想要彻底安静：右键菜单「安静模式」里选择一个持续动作（端坐 / 忙一会儿 / 打盹 / 趴下休息），小波会一直维持该动作循环，不再自动换动作；重启后恢复普通随机。
- 切换动作不闪黑框：动作提前烘焙成透明帧包，运行时整帧合成，不解码视频。
- 可拖拽并记住位置，支持始终置顶、开机自启、隐藏到托盘、单实例运行。

![预览](docs/preview-sheet.png)

## 怎么玩

| 操作 | 效果 |
|---|---|
| 左键单击小波 | 立刻随机换一个挂机动作（日常小动作），并显示对应气泡 |
| 按住拖动 | 移动位置，松手后记住；下次启动回到上次位置 |
| 右键单击小波 | 打开菜单：随机动作、安静模式（持续动作）、手动触发动作（24）、回到右下角、置顶、自启、隐藏、关于、退出 |
| 左键单击托盘爪印 | 显示 / 隐藏小波 |
| 右键单击托盘爪印 | 打开托盘菜单，同样可以随机动作和手动触发 24 个动作 |

- 菜单里的「手动触发动作（24）」分为四组：基础、日常小动作、其他动作、新增动作；点哪一项就播哪一项。
- 隐藏只在本次运行中生效；关掉再开仍会默认显示。

## 24 个动作

每个动作都是 96 帧、每帧 42 毫秒，约 4 秒；普通模式下播完自动回到端坐待机（安静模式下回到所选的持续动作）。

| 编号 | 动作 | 气泡 | 编号 | 动作 | 气泡 |
|---|---|---|---|---|---|
| 01 | 端坐（待机） | — | 10 | 打哈欠 | 哈啊…困了 |
| 02 | 喵喵叫 | 喵~ | 11 | 打盹 | Zzz… |
| 03 | 招手 | 你好呀！ | 12 | 摇头 | 甩甩头~ |
| 04 | 伸懒腰 | 伸个懒腰~ | 13 | 捣鼓东西 | 捣鼓点东西… |
| 05 | 洗脸 | 洗洗脸… | 14 | 小成就 | 完成一件！ |
| 06 | 歪头 | 嗯？ | 15 | 醒来 | 睡醒啦~ |
| 07 | 踩奶 | 踩奶中~ | 16 | 忙一会儿 | 忙一会儿… |
| 08 | 打滚 | 打个滚儿~ | 17 | 在线 | 在线中~ |
| 09 | 扑玩 | 扑！ | 18 | 等你一下 | 等你一下~ |
| 19 | 抓耳朵 | 抓抓耳朵~ | 22 | 追尾巴 | 追尾巴！ |
| 20 | 凑近闻镜头 | 凑近闻闻… | 23 | 趴下休息 | 趴一会儿… |
| 21 | 伸爪够镜头 | 伸爪够一下~ | 24 | 飞机耳 | 飞机耳！ |

## 随机规则：挂机展示与手动触发分开

挂机时只自动播放安静、自然的日常动作；道具/剧情类、镜头贴脸和大动作互动只在手动菜单里触发。

- 端坐待机 8～20 秒后，从挂机动作池（11 个）里随机挑一个：
  喵喵叫、伸懒腰、洗脸、歪头、踩奶、打哈欠、打盹、醒来、抓耳朵、趴下休息、飞机耳。
- 仅手动触发（12 个）：招手、打滚、扑玩、摇头、捣鼓东西、小成就、忙一会儿、在线、等你一下、凑近闻镜头、伸爪够镜头、追尾巴。
- 不会连续两次随机到同一个动作；上一次随机到或手动播过的动作也会避开。
- 左键单击小波、菜单「随机来一个动作」、随机计时到点都使用这个挂机动作池；「手动触发动作（24）」可以播放全部 24 个动作。
- 手动选「端坐」会重新计时，并短闪一句「乖乖坐好~」。
- 隐藏再显示后，重新从端坐开始计时。

## 安静模式

在右键菜单或托盘菜单打开「安静模式」子菜单，选一个持续动作后，小波会一直维持该动作循环，不再自动随机换动作。

| 选项 | 一直维持的动作 |
|---|---|
| 端坐 | 端坐待机 |
| 忙一会儿 | 低头敲键盘（中段稳定帧循环） |
| 打盹 | 趴着睡觉（固定一帧静止，眼睛不抽搐） |
| 趴下休息 | 趴着休息（固定一帧静止，眼睛不抽搐） |
| 关闭（正常随机） | 退出安静模式，恢复 8～20 秒随机 |

- 安静模式只在本次运行有效：选「关闭（正常随机）」，或者退出程序重新打开，都会恢复普通随机模式。
- 安静模式下仍可手动触发动作（菜单或左键随机）：播完一个动作后回到所选的持续动作，继续安静。
- 进入和退出时会短闪提示「进入安静模式」/「退出安静模式」；持续动作本身不显示常驻气泡。
- 隐藏再显示时仍回到所选的持续动作，不会丢失安静模式。

## 启动与设置

**直接使用 exe**：双击 `D:\xiaobo\xiaobo-pet\dist\XiaoboPet.exe` 即可，无需安装 Python，整个程序只有一个 exe 文件；可以把这个 exe 复制到任意目录或发给别人使用。首次启动会先把内置资源解压到系统临时目录（约 2 秒）。

**启动命令**（源码运行，任选一种）：

```powershell
pythonw D:\xiaobo\xiaobo-pet\xiaobo_pet.pyw
```

```powershell
cd D:\xiaobo\xiaobo-pet
pythonw xiaobo_pet.pyw
```

- 也可以直接双击 `D:\xiaobo\xiaobo-pet\xiaobo_pet.pyw`。
- 用 `pythonw` 启动不会弹黑色控制台窗口；需要看控制台输出时把 `pythonw` 换成 `python`。

**重复启动**：已有小波在运行时，再启动会安静退出，不会出现两只。

**默认位置**：主屏工作区右下角，距右边 24 点、距底部 8 点。

**设置与日志**都放在 `%APPDATA%\XiaoboPet\`：

| 文件 | 内容 |
|---|---|
| `config.json` | 窗口位置 `x`、`y` 和 `always_on_top` |
| `xiaobo.log` | 运行日志（托盘创建失败、菜单异常等） |
| `error.log` | 启动失败时的错误堆栈 |

**开机自启**：右键菜单勾选「开机自动启动」，会在当前用户的「启动」文件夹创建快捷方式「小波桌宠.lnk」，指向 `pythonw.exe` 和 `xiaobo_pet.pyw`。再点一次即删除。

## 为什么切换动作不闪黑框

- 动作在构建时已抠成 236×236 的透明帧，每帧按预乘 BGRA 压缩进 `.xbf` 帧包；运行时不解码视频。
- 待机动画常驻内存，其它动作按需解压一次后放进最多 4 个的缓存里。
- 先读完并解压好下一段帧包，再切换动作状态；读取期间画面保持原样，不会出现「状态已切换、画面还是上一个动作」。
- 切换动作时只做「换一块内存 + 整窗一次绘制」，没有中间空帧。
- 启动和从隐藏恢复显示时，都先画好端坐第一帧再显示窗口，首次出现和重新出现都不会闪旧画面。

## 文件结构

```text
D:\xiaobo\xiaobo-pet\
├─ xiaobo_pet.pyw          启动入口（双击即可）
├─ xiaobo\                 运行时代码（仅标准库）
│  ├─ app.py               总装：状态机、窗口、菜单、托盘
│  ├─ controller.py        动作状态机与随机规则
│  ├─ frames.py            .xbf 帧包读取与 LRU 缓存
│  ├─ bubbles.py           预渲染气泡读取
│  ├─ render.py            气泡条 + 猫帧 → 整窗位图
│  ├─ win32.py             分层窗口、菜单、托盘、单实例（ctypes）
│  ├─ menu.py              右键/托盘菜单结构
│  ├─ config.py            位置与设置读写
│  ├─ autostart.py         开机自启快捷方式
│  ├─ actions.py           24 个动作的定义与分组
│  └─ texts.py             界面与提示文案
├─ assets\                 运行时资源（约 152 MB）
│  ├─ frames\*.xbf         24 个动作的透明帧包
│  ├─ bubbles.bin          33 条预渲染气泡
│  ├─ actions.json         动作目录
│  └─ xiaobo.ico           托盘/快捷方式图标
├─ tools\                  构建脚本
│  ├─ extract_frames.mjs   用无头 Chrome 从 mp4 抽 96 帧 PNG（需要 Node）
│  ├─ build_assets.py      PNG → 帧包/气泡/图标（需要 Pillow、numpy）
│  └─ build_exe.ps1        打包单文件 exe（需要 PyInstaller）
├─ tests\test_xiaobo.py    52 个离线测试
├─ docs\preview-sheet.png  24 个动作的预览拼图
└─ dist\XiaoboPet.exe      打包好的单文件可执行程序（构建产物）
```

## 重新构建资源

只有更换素材或调整抠像时才需要。在 `D:\xiaobo\xiaobo-pet\` 下执行：

1. 抽帧：`node tools\extract_frames.mjs <动作.mp4> <输出目录> 24 96 720`，对 24 条视频各做一次，目录名用 `01-idle`～`18-waiting`、`19-scratch-ear`～`24-airplane-ears`。
2. 烘焙：`python tools\build_assets.py --frames-root <抽帧总目录> --out assets --jobs 6`（约 4 分钟）。
3. 单独重建某个动作：追加 `--only idle --jobs 1`。

抽帧脚本需要本机有 Chrome / Edge（或用环境变量 `CHROME_PATH` 指定），不依赖 npm 包。

## 测试

```powershell
python -m unittest discover -s D:\xiaobo\xiaobo-pet\tests -p "test_*.py"
```

离线测试覆盖：资源完整性（帧包、气泡、图标、预乘关系）、脚爪区域不被抠成透明洞（5 个曾出问题的动作帧）、帧包计时与帧段循环、LRU 缓存、整窗合成布局、随机规则（只从 11 个挂机动作里抽，12 个手动专属动作不会被自动触发）、安静模式（端坐 / 忙一会儿 / 打盹 / 趴下休息可一直循环、不随机、手动播完回到持续动作、不持久化）、24 个动作全部可手动触发、开机自启编码、中文快捷方式改名与 exe 自启、配置容错、菜单结构、自启脚本转义、用假窗口/假托盘驱动的完整交互流程、显示顺序（先画后显示），以及「加载新帧包期间状态与画面保持不变」（手动触发、自动随机、左键随机三条路径）。

## 打包 exe

```powershell
python -m pip install pyinstaller
powershell -NoProfile -ExecutionPolicy Bypass -File D:\xiaobo\xiaobo-pet\tools\build_exe.ps1
```

输出 `D:\xiaobo\xiaobo-pet\dist\XiaoboPet.exe`（约 162 MB，内含 24 个动作帧包与 Python 运行时）。打包后可执行 `XiaoboPet.exe --check` 自检（返回码 0 表示资源读取正常）。

## 已知限制与改进方向

- **资源体积**：24 个帧包合计约 150 MB。帧间高度相似，可以改成帧差压缩或换更省空间的编码，把体积降到几分之一。
- **首次切换有轻微解压耗时**：某个动作第一次被触发时要解压约 0.08 秒的数据（实测 75～89 毫秒）。可在待机时后台预热下一个动作，或按帧分块解压，把这点等待也去掉。
- **抠像仍是启发式**：已去掉合成接触阴影（猫身下的灰色“水渍”），脚爪不会被填成透明洞；个别大形变帧脚下可能有极细的灰色投影边，深色壁纸上轮廓处也可能看到一圈很细的浅色边；可换更强的分割模型离线生成蒙版。
- **平台与显示**：只支持 Windows；未监听多显示器热插拔和缩放变化，移动屏幕后请在菜单点一次「回到右下角」。
- **没有界面调节随机节奏**：不能自定义待机间隔或挂机动作池；需要完全停止自动随机时可在菜单「安静模式」里选一个持续动作。

## 开发者附录：关键实现位置

- 窗口：`xiaobo/win32.py` 的 `PetWindow`。样式 `WS_POPUP | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW`，用 `UpdateLayeredWindow` 推 236×268 的 32 位预乘 BGRA 位图（顶向下 DIB）。先 `UpdateLayeredWindow` 再 `ShowWindow(SW_SHOWNOACTIVATE)`。
- 合成：`xiaobo/render.py` 的 `Composer`。整窗位图 = 顶部 236×32 气泡条 + 下方 236×236 猫帧，两段拼接。
- 帧包格式：`XBF1` + 帧数/宽高 + 每帧时长（uint16 毫秒）+ zlib(预乘 BGRA 帧序列)，详见 `xiaobo/frames.py` 顶部说明。
- 定时：窗口 10 毫秒定时器调用 `XiaoboApp.tick`，仅在帧号或气泡变化时重绘。
- 菜单命令号：`CMD_RANDOM=1000`、`CMD_ACTION_BASE=1100`（+动作下标 0..23）、`CMD_RESET=1200`、`CMD_TOPMOST=1201`、`CMD_AUTOSTART=1202`、`CMD_HIDE=1203`、`CMD_ABOUT=1204`、`CMD_EXIT=1205`、`CMD_TOGGLE=1206`、`CMD_QUIET_OFF=1207`、`CMD_QUIET_BASE=1210`（+持续动作下标 0..3）。
- 单实例：命名互斥量 `Local\XiaoboPet.Singleton`；程序名与窗口标题为 `Xiaobo`。
- 抠像流程（`tools/build_assets.py` 的 `extract_frame`）：最暗通道抠白底 → 底部 22% 区域先用半径 2.0 高斯模糊再求亮度梯度，按「低梯度 + 低暖度（R−B 小，区别于带暖调的白毛）+ 非深阴影（最暗通道 0.62 以上）」候选从边界漫水填充，去掉白地面与浅/中投影；深阴影保留下来当自然投影，避免把阴影里的白爪填穿 → 贴地浅色中性边并入抠像遮罩 → 不再叠加合成的接触阴影（旧版会形成一滩灰黑色“水渍”）→ 白底去污染 → 预乘后缩到 236。
- 切换一致性：`XiaoboApp.trigger` / `trigger_random` / `tick` 先 `cache.get()` 加载帧包，再更新 `Controller` 状态（`Controller.trigger_random` 支持传入预选动作，避免重复抽取随机数），最后 `_paint` 一次提交整窗位图。
- 挂机动作池：`xiaobo/actions.py` 的 `AMBIENT_KEYS`（11 个，按编号升序）；`ActionCatalog.random_pool` 只返回这些动作，`manual_only_pool` 返回其余 12 个手动专属动作；`Controller.IDLE_MIN_MS = 8000`、`IDLE_MAX_MS = 20000`。
- 安静模式：状态保存在 `Controller.quiet_mode` / `quiet_key` / `quiet_looping`（不写入 `config.json`，重启为关闭）；可选持续动作与循环帧范围在 `xiaobo/actions.py` 的 `QUIET_ACTIONS` / `QUIET_LOOP_RANGES`（端坐 0..95、忙一会儿 45..53、打盹 55..55、趴下休息 55..55，闭区间；后两个为单帧静止，避免短循环放大眼周细微抖动）。`FramePack.frame_index(elapsed, loop=True, start, end)` 只循环该段；`XiaoboApp.set_quiet_action` 先加载帧包再调用 `Controller.set_quiet`，`tick()` 用 `Controller.is_looping` 决定循环还是播完；手动动作在安静模式下只播一次，`Controller.finish_action` 回到持续动作。`Controller.due_random` 在安静模式下返回 `None`。
- 开机自启（`xiaobo/autostart.py`）：Windows PowerShell 5.1 的 `-Command` 按系统 ANSI 代码页解析，中文路径会变 `????`；同时 `WScript.Shell.Save()` 在非中文代码页下无法保存中文文件名。因此脚本改用 `-EncodedCommand`（UTF-16LE Base64）传入，并先创建 ASCII 临时名快捷方式，再用 Python 改名为「小波桌宠.lnk」。打包为 exe 运行（`sys.frozen`）时，自启快捷方式直接指向 `XiaoboPet.exe`（无脚本参数、图标用 exe 自身、工作目录为 exe 所在目录）。
- 打包 exe：`xiaobo_pet.pyw` 在 `sys.frozen` 时用 `sys._MEIPASS` 作为资源根目录；`tools/build_exe.ps1` 用 PyInstaller `--onefile --windowed --add-data assets;assets` 打包，入口支持 `--check` 自检模式（只校验目录、气泡和 idle 帧包，不创建窗口）。
