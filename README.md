# 小波桌宠（Windows 独立桌面宠物）

| 项目 | 内容 |
|---|---|
| 对象 | 独立 Windows 桌面宠物「小波」 |
| 运行环境 | Windows 10/11；源码运行仅需 Python 3 标准库（零第三方依赖），便携版 exe 无需安装 Python |
| 动作数量 | **35 个动作**（原有 24 动作 + 11 个高互动新动作），全部经 AI 语义分割（`isnet-general-use`）离线精抠 |
| 核心定位 | 零打扰、极低功耗、高陪伴感的原生桌面小猫 |

## 核心特性

- **绝对不抢焦点 & 防打扰**：启用 `WS_EX_NOACTIVATE` + `WM_MOUSEACTIVATE` 拦截，点击与拖拽绝不打断写代码、打字或看网页。
- **全屏/投屏自动退避 & 锁屏停表**：自动检测全屏视频、游戏与 PPT 演示模式并临时隐藏暂停渲染；锁屏与隐藏到托盘后完全停止定时器，后台 0% CPU 唤醒。
- **极低功耗与零拷贝渲染**：按下一帧/事件剩余毫秒动态单发定时（取代常驻高频轮询），`UpdateLayeredWindow` 零拷贝直写 DIB，支持 `GdiAlphaBlend` 高质量缩放与透明度调节；待机提前 3 秒后台静默预热下一个动作帧包（链式动作同步预热），切换零卡顿。
- **隐私安全活跃陪伴 & 离开打盹**：仅调用 Win32 `GetLastInputInfo` 读取系统空闲时长（绝不监听键盘按键内容）：持续活跃办公 3 分钟自动增加「忙一会儿」陪伴权重；离开电脑 5 分钟自动进入「蜷成一团睡」并停表省电；回来移动键鼠自动「醒来」打招呼。
- **任务栏底边吸附 & 水平镜像漫步**：拖拽松手距任务栏顶边 ≤ 24px 时自动轻柔吸附；内置纯标准库水平镜像引擎，接入 `walk`（35-walk）素材后即可沿任务栏左右温和散步。
- **丰富的活物交互**：
  - 按住拖拽：持续循环「被拎起来」悬空晃爪，松手瞬间播放「稳稳落地」；
  - 端坐轻点：触发「摸头呼噜」抚摸反馈；3 秒内连点 3 次触发「吓一跳」炸毛彩蛋；
  - 鼠标悬停 600ms：触发歪头 / 凑近闻镜头 / 探头偷看（带 30 秒冷却）；
  - 深夜作息陪伴：23:00～06:00 自动提高打盹与蜷睡权重；
  - 可选轻音效（默认静音）与久坐伸懒腰/喝水轮换提醒（默认关闭）。
- **一站式「偏好设置…」面板**：纯 Win32 原生设置窗口，一次调整透明度（100%/75%/50%）、缩放（75%/100%/125%，支持多屏 DPI 自动适配）、随机频率（安静/适中/活跃）、久坐提醒、安静模式、动作气泡、轻音效、深夜作息、鼠标穿透锁定、全屏自动隐藏与开机自启；全部偏好原子持久化至 `config.json`。
- **安全无感自启与便携分发**：改用标准库 `winreg` 写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`（无 PowerShell 弹窗或杀软误报）；打包采用 `--onedir` 便携目录，零启动解包延迟与 `%TEMP%` 垃圾残留。

![预览](docs/preview-sheet.png)

## 怎么玩

| 操作 | 效果 |
|---|---|
| 左键单击小波 | 端坐时触发「摸头呼噜」或随机日常动作；3 秒内连点 3 次触发「吓一跳」彩蛋 |
| 按住拖动 | 悬空循环「被拎起来」，松手「稳稳落地」并记住位置 |
| 鼠标悬停 600ms | 轻触发歪头 / 凑近闻镜头 / 探头偷看（30 秒冷却） |
| 右键单击小波 / 托盘爪印 | 打开菜单：随机动作、安静模式、35 个动作分组菜单、外观与防打扰、**偏好设置…**、回到右下角、置顶、自启、隐藏、退出 |
| 全局快捷键 `Ctrl+Alt+X` | 一键快速隐藏 / 显示小波（老板键） |
| 全局快捷键 `Ctrl+Alt+L` | 一键开关鼠标穿透并锁定位置（不挡点击） |
| 左键单击托盘爪印 | 显示 / 隐藏小波（支持 Explorer 重启自动恢复托盘图标） |

## 35 个动作分组

右键「手动触发动作（35）」按场景分为四组：
- **卖萌日常**：喵喵叫、歪头、踩奶、洗脸、抓耳朵、飞机耳、摸头呼噜、慢眨眼
- **慵懒休息**：端坐（待机）、伸懒腰、打哈欠、打盹、趴下休息、醒来、蜷成一团睡
- **元气互动**：招手、打滚、扑玩、摇头、追尾巴、凑近闻镜头、伸爪够镜头、被拎起来、稳稳落地、吓一跳、探头偷看、啃小鱼干、戴墨镜装酷、散步
- **工作陪伴**：忙一会儿、捣鼓东西、小成就、在线、等你一下、低头喝水

安静模式支持持久化维持：**端坐 / 忙一会儿 / 打盹 / 趴下休息 / 蜷成一团睡**。

## 启动、配置与打包

**源码运行**：
```powershell
pythonw d:\source\xiaobo\xiaobo_pet.pyw
```

**自检与测试**：
```powershell
python -m unittest discover -s d:\source\xiaobo\tests -p "test_*.py"
python d:\source\xiaobo\xiaobo_pet.pyw --check
```

**打包便携版 exe（`--onedir`）**：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File d:\source\xiaobo\tools\build_exe.ps1
```
输出 `dist\XiaoboPet\XiaoboPet.exe` 与便携压缩包 `dist\XiaoboPet-win64.zip`。

**设置与日志目录**：`%APPDATA%\XiaoboPet\`（`config.json`、`xiaobo.log`、`error.log`）。

## 资源构建与压缩

- 烘焙脚本：[tools/build_assets.py](tools/build_assets.py)（支持 `--matte rembg` 本地 `isnet-general-use.onnx` AI 精抠、`--matte heuristic` 防白滩/防破洞启发式抠像、`--smooth-loop`、`--frame-width`/`--frame-height`）。
- 帧包瘦身：[tools/convert_xbf2.py](tools/convert_xbf2.py)（无损转换为 `XBF2` 逐帧 XOR 差分压缩，运行时 `xiaobo/frames.py` 同时兼容 `XBF1` / `XBF2` 并按 96 MB 内存预算 LRU 缓存）。
- 扩展动作 Prompt 指南：[docs/new-actions-prompts.md](docs/new-actions-prompts.md)。
