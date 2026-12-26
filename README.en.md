# Find Book · The Afternoon Reading Room

[简体中文](README.md) · **English**　｜　[Try it online](https://shengyimoshi.cn/findall/) · [Shengyi Moshi](https://shengyimoshi.cn/) · [Download the Blender scenes](https://github.com/add-xylitol/find-book/archive/refs/tags/blender-v1.zip)

Give the cat a title, an author or a plot detail you remember. It runs to the shelves, looks back if you need to choose between editions, and carries a book back when your file is ready.

[![A long-haired silver tabby waiting at the desk](docs/images/wide-idle.jpg)](https://shengyimoshi.cn/findall/)

Try [鲁迅 (Lu Xun)](https://shengyimoshi.cn/findall/?q=鲁迅) to browse an author's works, [雪人 (The Snowman)](https://shengyimoshi.cn/findall/?q=雪人) to choose between books with the same title, or [狂人日记 (A Madman's Diary)](https://shengyimoshi.cn/findall/?q=狂人日记) for a specific work. Select PDF or EPUB when available. The web interface is in Chinese.

## Run it locally

Use Python 3.11 or newer. These Bash commands are intended for macOS and Linux. All web animation is pre-rendered, so you can run the site without Blender or an API key.

```bash
git clone --depth 1 --no-tags https://github.com/add-xylitol/find-book.git
cd find-book
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m findall --online
```

Open the [local reading room](http://127.0.0.1:8874/findall/), enter **鲁迅**, select **狂人日记** and choose a file format. Stop the server with `Ctrl+C`. To switch modes, replace the last command.

| Goal | Command | What to try |
| --- | --- | --- |
| Stay offline | `python -m findall` | Search for `The Reading Room` or `午后书廊`. Both guides are generated at startup. |
| Search your collection | `python -m findall --library "$HOME/Books"` | Use `Author/Title.pdf` or `Author/Title.epub` inside the folder. Restart to pick up changes. |
| Combine both with public sources | `python -m findall --online --library "$HOME/Books"` | Files in the selected folder take priority. |

The server listens on `127.0.0.1`. It reads your collection in place and removes the sample guides on normal shutdown. Online queries can contact third-party services. Set `FIND_BOOK_DATA` to move the runtime cache from `~/.cache/find-book`.

The hosted site and local launcher share the same reading room interface. The launcher runs independently of the author's accounts, AI services and remote workers. The optional [DeepAgents adapter](findall/agent.py) needs separate configuration. Plot matching and source coverage vary by setup. A catalog match doesn't guarantee a downloadable edition.

## Bring the cat home

[Download all five Blender files](https://github.com/add-xylitol/find-book/archive/refs/tags/blender-v1.zip) · [Pick a scene](blender/README.md) · [Base mesh in GLB](ref/cat.glb) · [SHA-256 checksums](https://github.com/add-xylitol/find-book/blob/blender-v1/SHA256SUMS)

Open `Reading.blend` in Blender 5.3 and press Space to see the cat breathe, blink and scratch an ear. Four more files include the Fern, Moon, Star Chart and Butterfly aisles. Edit the rig, animation, lighting and camera in each scene. All five are self-contained and published under the [blender-v1 tag](https://github.com/add-xylitol/find-book/tree/blender-v1/blender), so you can skip the large download when running the site.

[![The cat returns with a book and the download options appear](docs/images/wide-result.jpg)](blender/README.md)

## Where to start in the code

| Step | Entry points | What happens |
| --- | --- | --- |
| Web interface | [room](findall/room) · [stage.js](findall/room/stage.js) | The cat responds to search, selection and delivery events. Results appear as soon as they are ready. |
| Request lifecycle | [flow.js](findall/miniprogram/flow.js) | Batch queries, selections, retries and recovery after a reload |
| Search and matching | [tasks.py](findall/tasks.py) · [choices.py](findall/choices.py) | Resolve titles, authors, series and editions |
| File preparation | [public_supply.py](findall/public_supply.py) · [open_worker.py](findall/ops/open_worker.py) | Locate public files or typeset available source texts as PDF and EPUB |
| Delivery | [delivery.py](findall/delivery.py) · [transfers.py](findall/transfers.py) | Transfer ranges, integrity checks and receipts |

Run `python -m unittest discover -s findall/tests` from the repository root. See the [test guide](findall/tests/README.md) for browser checks.

## Reuse

Code and build scripts use the [MIT license](LICENSE). The cat, scenes, animation and original art use [CC BY 4.0](ASSETS.md). You may modify, redistribute and use them commercially. Credit `add-xylitol`, link to the project and license, and note your changes. Third-party catalogs, texts and retrieved files retain their own terms. Private collections, credentials and production configuration are excluded.
