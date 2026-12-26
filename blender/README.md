# 午后书廊 · Blender scenes

[中文项目主页](../README.md) · [Project in English](../README.en.md) · [工程压缩包 / Download all scenes](https://github.com/add-xylitol/find-book/archive/refs/tags/blender-v1.zip) · [SHA-256](https://github.com/add-xylitol/find-book/blob/blender-v1/SHA256SUMS)

用 Blender 5.3 打开任一工程，按空格播放。五个文件都包含骨骼、动作和需要的素材，无需运行脚本。下表链接打开单个文件的 GitHub 页面，点击下载图标可单独保存。只想要造型时可以取 [基础网格](../ref/cat.glb)。

Open any file in Blender 5.3 and press Space to play. Each file contains its rig, animation and required assets. No scripts are required to open it. Select a file below and use GitHub's download icon to save it individually. The [base mesh](../ref/cat.glb) is also available separately.

如果 ZIP 下载较慢，也可以单独克隆模型标签。If the ZIP download is slow, you can clone just the model tag.

```bash
git clone --depth 1 --single-branch --branch blender-v1 https://github.com/add-xylitol/find-book.git find-book-art
cd find-book-art
shasum -a 256 -c SHA256SUMS
```

| 工程 / File | 内容 / Scene | 帧数 / Frames |
| --- | --- | ---: |
| [Reading.blend](https://github.com/add-xylitol/find-book/blob/blender-v1/blender/Reading.blend) | 桌边猫，呼吸、眨眼、挠耳与追视 / Desk portrait, breathing, blinking, scratching and gaze | 790 |
| [Archive-fern.blend](https://github.com/add-xylitol/find-book/blob/blender-v1/blender/Archive-fern.blend) | 蕨叶 / Fern | 363 |
| [Archive-luna.blend](https://github.com/add-xylitol/find-book/blob/blender-v1/blender/Archive-luna.blend) | 月猫 / Moon | 363 |
| [Archive-atlas.blend](https://github.com/add-xylitol/find-book/blob/blender-v1/blender/Archive-atlas.blend) | 星图 / Star chart | 363 |
| [Archive-iris.blend](https://github.com/add-xylitol/find-book/blob/blender-v1/blender/Archive-iris.blend) | 蝴蝶 / Butterfly | 363 |

四座书廊的镜头共享以下时间轴。The four aisles share this timeline.

| 帧段 / Frames | 动作 / Action |
| --- | --- |
| 1–119 | 跑向书架 / Run to the shelf |
| 120–249 | 取书 / Fetch the book |
| 250–297 | 寻找 / Look around |
| 298–327 | 回头等选择 / Look back for a choice |
| 328–363 | 叼着书眨眼 / Blink with the book |

## 只重建工程 · Rebuild the editable scenes

在 `main` 分支的项目根目录执行。脚本会写入 `blender/`，请先把你改过的同名工程另存。以下命令只生成工程，跳过逐帧渲染。`BACKEND=CPU` 不需要独立显卡。

Run from the project root on `main`. Save any hand-edited files separately, since the scripts write to the same names in `blender/`. These commands build the editable scenes without rendering the frame sequences. CPU mode works without a dedicated GPU.

```bash
export BACKEND=CPU
BAKE=1 SPP=18 blender -b --factory-startup --python-exit-code 1 -P blender/reading.py
for bay in fern luna atlas iris; do
    BAY="$bay" FRAMES="" BAKE=1 WIDTH=1920 SPP=12 blender -b --factory-startup --python-exit-code 1 -P blender/fetch.py
done
```

## 重新渲染网页素材 · Render the web assets

运行网站可以跳过这一节。完整渲染会在 `render/nocturne/` 生成约 10 GB 中间帧，已有帧会跳过。修改动作后请先移走对应旧帧。导出会覆盖 `findall/room/nocturne/` 的成品。需要 Blender 5.3、Bash、Python 3、Pillow、ImageMagick 7、FFmpeg（含 libx264）、cwebp 和 img2webp。

The web app already includes the rendered assets. Full rendering produces about 10 GB of intermediate frames under `render/nocturne/`. Existing frames are skipped, so move changed shots aside before rendering again. Export overwrites files in `findall/room/nocturne/`. Install Blender 5.3, Bash, Python 3, Pillow, ImageMagick 7, FFmpeg with libx264, cwebp and img2webp.

```bash
export BACKEND=CPU
WIDTH=1080 SPP=18 blender -b --factory-startup --python-exit-code 1 -P blender/reading.py
for bay in fern luna atlas iris; do
    BAY="$bay" WIDTH=1920 SPP=12 blender -b --factory-startup --python-exit-code 1 -P blender/fetch.py
done
bash blender/export_nocturne.sh
python3 blender/portrait_media.py
```

支持的设备上可用 `METAL` 或 `OPTIX` 加速。桌边动作见 [companion.py](companion.py)，取书动作见 [fetch.py](fetch.py)，书架和灯光见 [aisle.py](aisle.py)。[署名示例与素材许可](../ASSETS.md)

For supported devices, set `BACKEND` to `METAL` or `OPTIX`. See [companion.py](companion.py) for desk poses, [fetch.py](fetch.py) for the fetch sequence, and [aisle.py](aisle.py) for shelves and lighting. [Attribution and art license](../ASSETS.md)
