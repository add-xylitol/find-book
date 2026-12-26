# 找一切 · 午后书廊

**简体中文** · [English](README.en.md)　｜　[在线找书](https://shengyimoshi.cn/findall/) · [生意模式](https://shengyimoshi.cn/) · [下载猫猫与书廊工程](https://github.com/add-xylitol/find-book/archive/refs/tags/blender-v1.zip)

把一个书名、作者或记得的情节交给猫猫。它会跑进书廊，在书架前找书。遇到同名作品，它会回头等你选。文件准备好了，它就叼着书回来。

[![午后书廊，桌边的银灰色长毛猫正等你输入书名](docs/images/wide-idle.jpg)](https://shengyimoshi.cn/findall/)

可以从 [鲁迅](https://shengyimoshi.cn/findall/?q=鲁迅) 的作品里挑一本，搜 [雪人](https://shengyimoshi.cn/findall/?q=雪人) 看看同名书怎样区分，或直接搜 [狂人日记](https://shengyimoshi.cn/findall/?q=狂人日记)。有可用文件时，点击 PDF 或 EPUB 即可下载。

## 在自己的电脑上运行

建议用 Python 3.11 或更新版本，以下命令适用于 macOS 和 Linux 的 Bash。网页动画已经渲染好，运行网站无需安装 Blender 或配置模型密钥。

```bash
git clone --depth 1 --no-tags https://github.com/add-xylitol/find-book.git
cd find-book
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m findall --online
```

打开 [本机书廊](http://127.0.0.1:8874/findall/)，输入 **鲁迅**，选 **狂人日记**，试一次完整的搜索和下载。按 `Ctrl+C` 停止。切换模式时只需换掉最后一条命令。

| 想做什么 | 启动命令 | 试一试 |
| --- | --- | --- |
| 离线体验 | `python -m findall` | 搜 `午后书廊` 或 `The Reading Room`，两本入门手册会在启动时生成 |
| 查自己的书 | `python -m findall --library "$HOME/Books"` | 按 `作者/书名.pdf` 或 `作者/书名.epub` 放好文件，重启后查书名 |
| 本地与公开来源一起查 | `python -m findall --online --library "$HOME/Books"` | 先查指定目录，未命中时再查公开来源 |

本机服务只监听 `127.0.0.1`。书架以只读方式索引，手册在退出时清理。在线查询会访问第三方服务，运行缓存默认在 `~/.cache/find-book`，可用 `FIND_BOOK_DATA` 修改位置。

在线体验站和本机版使用同一套书廊界面。本机版默认不连接作者的账号、模型服务或远程工作节点。可选的 [DeepAgents 适配器](findall/agent.py) 需要另行配置。情节识别和书源覆盖会随配置而变化，搜到书目也可能没有可下载的版本。

## 拿走猫猫

[下载五个 Blender 工程](https://github.com/add-xylitol/find-book/archive/refs/tags/blender-v1.zip) · [按场景挑选](blender/README.md) · [基础网格 GLB](ref/cat.glb) · [SHA-256 校验值](https://github.com/add-xylitol/find-book/blob/blender-v1/SHA256SUMS)

用 Blender 5.3 打开 `Reading.blend`，按空格就能看到它呼吸、眨眼、挠耳朵。另有蕨叶、月猫、星图和蝴蝶四个书廊场景，可以编辑骨骼、动画、灯光和相机。工程自带所需素材，单独放在 [blender-v1](https://github.com/add-xylitol/find-book/tree/blender-v1/blender) 标签下，只运行网页可以跳过这部分下载。

[![猫猫叼回书，旁边是可下载的文件](docs/images/wide-result.jpg)](blender/README.md)

## 从哪儿读代码

| 环节 | 入口 | 工作内容 |
| --- | --- | --- |
| 网页与动画 | [room](findall/room) · [stage.js](findall/room/stage.js) | 猫猫根据查找、待确认和文件就绪等状态切换动作，结果不等动画播完 |
| 提交与恢复 | [flow.js](findall/miniprogram/flow.js) | 批量查询、选择、重试与刷新恢复 |
| 检索与版本 | [tasks.py](findall/tasks.py) · [choices.py](findall/choices.py) | 识别书名和作者，处理同名书、系列与版本 |
| 准备文件 | [public_supply.py](findall/public_supply.py) · [open_worker.py](findall/ops/open_worker.py) | 查找公开文件，或把可用原文排成 PDF 和 EPUB |
| 下载 | [delivery.py](findall/delivery.py) · [transfers.py](findall/transfers.py) | 分段传输、完整性检查与接收确认 |

在项目根目录运行 `python -m unittest discover -s findall/tests`。浏览器测试见 [测试指南](findall/tests/README.md)。

## 使用许可

代码和构建脚本采用 [MIT](LICENSE)。猫猫、场景、动画与原创美术采用 [CC BY 4.0](ASSETS.md)，欢迎修改、分享和商用，使用时请注明作者 `add-xylitol`、项目和许可，并说明改动。第三方书目、正文与下载文件各自遵循原有条款。仓库不附带私人书库、账号凭据或生产环境配置。
