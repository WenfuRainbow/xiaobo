# 小波桌宠扩展动作素材生成与接入指南（25～34）

代码层已经解除「24 动作」硬编码，并把下面 **10 个扩展动作** 的菜单分组、交互钩子与烘焙定义全部预留好了：
- **不放素材**：程序静默回退现有行为，零报错。
- **放进任意一个或多个素材并烘焙**：自动出现在菜单里，并立刻激活对应的拖拽、连点彩蛋、喝水提醒或安静熟睡交互。

---

## 一、统一生成规范（确保和现有 24 动作画风 100% 一致）

1. **参考图**：使用 `01-idle` 的第 0 帧（小波端坐正面标准图）作为图生视频的**首帧图 / 主体一致性参考图**。
2. **画幅与时长**：`1:1` 正方形，时长 `4 秒`（可灵 / 即梦 / Veo 均适用）。
3. **通用固定后缀（每条英文 Prompt 末尾务必加上）**：
   > `Fixed static tripod camera, centered full body shot, pure seamless white studio background (#FFFFFF), soft even studio lighting, no camera movement, no zoom, photorealistic tabby-and-white shorthair cat with green eyes, consistent fur pattern, smooth natural motion.`
4. **通用负向提示词（Negative Prompt）**：
   > `camera pan, camera zoom, gray background, gradient background, human hands, text, watermark, deformed paws, extra legs, flickering fur, motion blur`

---

## 二、10 个新动作的标准化 Prompt 清单

### 25. 被拎起来（`25-picked-up`）— 拖拽移动时循环播放
* **交互效果**：按住小波拖着走时，它悬空晃爪；气泡「别拎我呀~」。
* **中文 Prompt**：小波被隐形的力量从后颈/腋下轻轻拎起悬浮在半空中，四条腿放松悬空微微摆动，尾巴自然垂下轻晃，表情有点懵懂可爱，全程保持纯白背景，不要出现人手。
* **English Prompt**：`The cat is gently lifted in mid-air by an invisible force (no human hands visible), dangling comfortably with all four paws gently swaying in the air and tail hanging down softly, looking slightly puzzled and cute, staying centered in frame.`

### 26. 稳稳落地（`26-landed`）— 拖拽松手瞬间播放
* **交互效果**：松开鼠标后轻巧落地站稳；气泡「稳稳落地！」。
* **中文 Prompt**：小波从很低的半空轻巧落回地面，前爪落地微微下蹲缓冲，随后迅速坐直恢复端坐姿势，轻抖一下耳朵。
* **English Prompt**：`The cat drops lightly from a short height onto the white studio floor, lands softly on all four paws with a gentle crouch to absorb the landing, then smoothly sits upright into a neat seated pose and gives a tiny ear twitch.`

### 27. 摸头呼噜（`27-petted`）— 左键轻点抚摸反馈
* **交互效果**：端坐时左键轻点小波，享受闭眼蹭蹭；气泡「呼噜呼噜~」。
* **中文 Prompt**：小波端坐着享受隐形的抚摸（不出现人手），慢慢眯起眼睛露出满足的表情，脑袋微微向上轻顶蹭两下，头顶毛发轻轻压下又弹起，最后重新睁眼回到端坐。
* **English Prompt**：`The seated cat enjoys an invisible gentle head pat (no human hands visible), slowly squinting its eyes shut in pure bliss, tilting and nuzzling its head upward slightly twice as if being petted, purring contentedly, then opening its eyes back to a calm seated pose.`

### 28. 吓一跳（`28-startled`）— 3 秒内连续猛戳 3 次彩蛋
* **交互效果**：连点 3 次触发炸毛受惊彩蛋；气泡「吓我一跳！」。
* **中文 Prompt**：端坐的小波突然被吓了一跳，原地轻微弹跳半步、瞳孔瞬间放大、耳朵向两侧压平，停顿半秒确认没事后迅速放松坐回端坐姿势。
* **English Prompt**：`The seated cat gets comically startled, doing a quick small hop in place with widened eyes and flattened ears, freezing for a brief moment looking surprised at the camera, then quickly relaxing and sitting back down calmly.`

### 29. 低头喝水（`29-drink-water`）— 久坐/喝水提醒（与伸懒腰轮换）
* **交互效果**：开启久坐提醒后，每轮在伸懒腰和喝水之间交替提醒；气泡「记得喝口水~」。
* **中文 Prompt**：小波面前的地面放着一只极简纯色陶瓷小水碗，小波优雅低头伸出粉色小舌头舔水三四下，随后抬头舔舔嘴唇看向镜头。
* **English Prompt**：`A small minimalist ceramic water bowl sits on the white floor right in front of the cat. The cat leans down gracefully, laps water gently with its pink tongue three times, then lifts its head, licks its lips once, and looks calmly at the camera.`

### 30. 啃小鱼干（`30-eat-snack`）— 挂机池 + 手动投喂互动
* **交互效果**：自动加入挂机日常动作，也可手动投喂；气泡「真香！」。
* **中文 Prompt**：小波面前放着一条小小的小鱼干零食，小波低头开心地吧唧咀嚼两口，满足地舔舔嘴角，然后坐回端坐姿势。
* **English Prompt**：`A small dried fish treat sits in front of the seated cat. The cat bends down happily to nibble and chew the treat with cute mouth movements, licks its lips with satisfaction, and returns to a neat seated pose.`

### 31. 探头偷看（`31-peek`）— 鼠标悬停微交互
* **交互效果**：鼠标悬停在小波身上时与歪头/闻镜头轮流触发；气泡「在忙什么呢？」。
* **中文 Prompt**：端坐的小波充满好奇心地把身子和脑袋微微前倾、向右探头张望，耳朵竖起专注看了一眼，随后缩回恢复端坐。
* **English Prompt**：`The seated cat leans its body and head forward slightly to the side with perked ears, peeking curiously as if watching someone work on a screen, blinking once attentively, then smoothly leaning back to its upright seated pose.`

### 32. 戴墨镜装酷（`32-cool-shades`）— 趣味互动/庆祝彩蛋
* **交互效果**：手动互动动作；气泡「小菜一碟~」。
* **中文 Prompt**：端坐的小波淡定不动，一副酷炫的迷你黑色小墨镜轻巧地滑落架在它的鼻梁上，小波微微抬起下巴露出一副淡定装酷的表情。
* **English Prompt**：`The seated cat stays completely poised as a pair of tiny sleek black sunglasses drops smoothly onto the bridge of its nose. The cat tilts its chin up slightly with a cool, confident, unbothered expression.`

### 33. 慢眨眼（`33-slow-blink`）— 极低打扰挂机主力动作
* **交互效果**：自动加入挂机池，无气泡、零打扰陪伴。
* **中文 Prompt**：小波端坐不动，非常温柔缓慢地闭上眼睛停顿一秒再缓缓睁开，同时尾巴尖在地面轻轻摆动一下，整体动作极其轻柔安静。
* **English Prompt**：`The seated cat remains calm and still, performing a very slow, affectionate cat blink—gently closing its eyes for a full second before opening them softly—while only the tip of its tail sways gently once on the floor. Minimal, peaceful motion.`

### 34. 蜷成一团睡（`34-curl-sleep`）— 安静模式新增持续动作
* **交互效果**：烘焙后自动出现在右键「安静模式 → 蜷成一团睡」中；气泡「夜深了，早点睡…」。
* **中文 Prompt**：小波侧身蜷缩成毛茸茸的圆团熟睡，尾巴温柔地搭在鼻尖旁，全程闭眼安稳不动，只有胸口和背部伴随着平稳的呼吸做极轻微、可无缝循环的起伏。
* **English Prompt**：`The cat is curled up tightly into a cozy fluffy ball sleeping peacefully on the white floor, tail tucked neatly around its nose, eyes fully closed, showing only very subtle, calm, rhythmic breathing movement in its chest and flank suitable for a seamless loop.`

---

## 三、抽帧与一键增量烘焙命令

把生成的 mp4 抽成 96 帧 PNG（示例以 `25-picked-up` 为例）：

```powershell
node tools\extract_frames.mjs path\to\picked-up.mp4 build\frames\25-picked-up 24 96 720
```

增量烘焙新动作（不覆盖已有的 24 个动作，自动更新 `actions.json` 和 `bubbles.bin`）：

```powershell
# 方式 1：使用内置抠像 + 脚底基线对齐 + 循环平滑
python tools\build_assets.py --frames-root build\frames --out assets --only picked-up landed --align-baseline --smooth-loop --jobs 2

# 方式 2：使用 rembg 高精度离线抠像（推荐，首次需 pip install rembg onnxruntime）
python tools\build_assets.py --frames-root build\frames --out assets --only picked-up landed --matte rembg --align-baseline --smooth-loop
```

烘焙完成后重启小波（或运行 `python xiaobo_pet.pyw --check`），新动作与对应交互即刻自动生效。
