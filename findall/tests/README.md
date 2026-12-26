# 测试 · Tests

在仓库根目录运行，先按 [中文首页](../../README.md) 安装 Python 依赖。以下为 Python 测试和不依赖浏览器的 JavaScript 流程测试。

Run from the repository root after installing the Python dependencies in the [English quick start](../../README.en.md). These commands cover Python and browser-free JavaScript tests.

```bash
python -m unittest discover -s findall/tests
for suite in progress-flow live-flow recovery-flow choice-flow volume-flow transfer; do
    node "findall/tests/$suite.cjs" || break
done
```

## 浏览器 · Browser

安装 Node.js 20 或更新版本，以及 Chrome 或 Chromium。脚本默认使用 macOS 上的 Google Chrome，其他系统用 `CHROME` 指向浏览器可执行文件。第一组使用本地测试数据和实际的动画。

Install Node.js 20 or newer plus Chrome or Chromium. The scripts default to Google Chrome on macOS. For other installations, set `CHROME` to the browser executable. The first suite uses local fixtures with the real animation assets.

```bash
npm install --prefix findall/tests
npm test --prefix findall/tests
```

另开终端，在仓库根目录激活虚拟环境并运行 `python -m findall`。回到第一个终端检查动画和文件接收。脚本会在桌面视口下载 PDF，在手机视口下载 EPUB，核对 SHA-256 和接收回执，然后删除测试下载。

In a second terminal, activate the virtual environment and run `python -m findall` from the project root. In the first terminal, check the animation and both file types. The test downloads a PDF in a desktop viewport and an EPUB in a mobile viewport, checks hashes and receipts, then removes the test downloads.

```bash
npm run test:portrait --prefix findall/tests
BOOK=午后书廊 node findall/tests/room-live.cjs
```

## 联网检查 · Optional network check

把第二个终端的服务换成 `python -m findall --online`，再在第一个终端运行下面的命令。外部来源超时、内容发生变化或缺少某个格式都可能导致本项失败。若有疑问，可先用上面的离线手册单独验证浏览器到本机的传输。

Restart the second terminal's server with `python -m findall --online`, then run this command in the first terminal. This check depends on external sources. It can fail if an upstream request times out, the text changes or either format is unavailable. Run the offline guide test above to isolate local delivery.

```bash
BOOK=狂人日记 node findall/tests/room-live.cjs
```
