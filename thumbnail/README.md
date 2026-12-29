# thumbtool・多格式缩略图生成小工具

传入一个文件路径（或 http (s) URL），返回该文件的缩略图（PNG/JPEG/WebP，默认 256×256）。

首批支持 9 种格式：`jpg` `jpeg` `png` `tif/tiff` `svg` `dxf` `plt` `cdr` `dst`

## 安装

```
# 已有 .venv 的话直接用它；新建：
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

依赖：`pillow`、`resvg-py`、`ezdxf[draw]`（含 `matplotlib`）、`pyembroidery`，全部是 pip 包，无需装任何外部程序。

## 使用

### 命令行

```
# 生成缩略图（默认输出到源文件旁的 <名字>.thumb.png）
.\.venv\Scripts\thumb.exe .\drawing.dxf

# 指定输出、尺寸、格式
.\.venv\Scripts\thumb.exe .\design.cdr -o out.jpg -s 512 --format jpg --fit cover

# 机器可读结果（status/decoder/error/宽高）
.\.venv\Scripts\thumb.exe .\logo.svg -o logo.png --json

# 其它参数
#   --timeout 10     单次执行预算（秒，出队后开始计），默认 10
#   --queue-timeout 30  队列等待上限（秒），默认 30
#   --max-bytes N    输入大小闸门（字节），默认 200MB
#   --quality 85     JPEG/WebP 质量 1..100（默认 JPEG 85 / WebP 80）
#   --lossless-webp  WebP 无损编码
#   --no-isolate     同进程解码（调试用，不保证墙钟预算）
```

退出码：`0` 成功；`2` 已生成占位图（未知格式或解码失败）；`1` 参数 / IO 错误。

### Python

```
from thumbtool import thumbnail

res = thumbnail(r"D:\files\pattern.dst", size=256, fit="contain", fmt="png")
res.status      # "ok" | "placeholder"
res.decoder     # "dst" / "cdr" / "svg" / "placeholder" ...
res.data        # 图片字节（PNG 默认）
res.width, res.height, res.mime, res.error

open("pattern.thumb.png", "wb").write(res.data)

# 也可以用返回结果的宽高/状态；URL 同样支持：
res = thumbnail("https://example.com/photo.jpg", size=128)
```

## 格式支持与实现

| 格式           | 解码路径                                                                                                              | 隔离  |
| ------------ | ----------------------------------------------------------------------------------------------------------------- | --- |
| jpg / jpeg   | Pillow；`draft()` DCT 快速路径 + EXIF 转正                                                                               | 否   |
| png          | Pillow（含透明通道保留）                                                                                                   | 否   |
| tif / tiff   | Pillow 取第 1 页； Pillow 不支持的多通道（CMYK+Alpha 5 通道）走无压缩 strip 兼容读取                                                | 否   |
| svg          | `resvg-py`，2× 超采样渲染，不执行脚本、不联网                                                                                     | 子进程 |
| dxf          | `ezdxf.recover` + `ezdxf.addons.drawing`（matplotlib Agg）                                                          | 子进程 |
| plt          | 传统 HP-GL 文本（`IN;` 开头）→ Pillow 自绘折线；HP-GL/2（`ESC%0B` 开头）→ `ezdxf.addons.hpgl2` `to_pixmap`，失败改 `to_svg` → resvg | 子进程 |
| cdr          | 内嵌预览：X4+ ZIP（`previews/thumbnail.png`、`metadata/thumbnails/page1.bmp`…）→ 旧版 RIFF `DISP` 块（CF\_DIB）→ 扫描内嵌 PNG/JPEG | 子进程 |
| dst          | `pyembroidery.read` → `write_png`；无效时退化为 PIL 自绘针迹                                                                 | 子进程 |
| 其它 / 损坏 / 超大 | 占位图（圆角卡片 + 扩展名角标）                                                                                                 | —   |

### 管线



1. **接入**：本地路径或 http (s) URL；大小超过 `max_bytes` → 占位图；进入队列前先做本地路径快速校验；`timeout` 秒预算在**拿到队列槽位后**开始计时，贯穿下载、解码、编码

2. **探测**：扩展名白名单 + 前 4KB 严格魔数（PNG/JPEG/TIFF/ZIP/RIFF）与文本签名（SVG/DXF/HP-GL）交叉校验；未知扩展名一律占位图

3. **负缓存**：仅**确定性解码失败**按（路径 + mtime + 大小 + 全部参数）记住 300 秒；超时 / IO 等瞬态错误不入缓存

4. **队列与并发**：严格 FIFO 队列，最多 **10 张图同时处理**（含下载与编码），其余排队；排队上限 `queue_timeout`（默认 30s），排队超时不写入负缓存。位图走 Pillow，其余走独立子进程（`python -m thumbtool.worker`），超时强杀**整棵进程树**

5. **内存护栏**：大图（>20M 像素或 >32MB）自动转交子进程解码，不让主进程吞大像素缓冲；同进程解码另有 4 槽子门限；若系统可用物理内存低于 `MIN_AVAILABLE_MEMORY`（默认 1GB），队列暂停放人（让出槽位重新排队）直到内存回升或 `queue_timeout` 到期

6. **后处理**：EXIF 转正 → `contain`（等比内缩、**不放大**、居中透明画布，alpha 合成保真）或 `cover`（短边铺满、居中裁剪）→ 编码 PNG/JPEG (白底, 4:4:4)/WebP

### 安全边界

- **URL**：仅 http/https；禁止 URL 内嵌凭据、非 80/443 端口、私有 / 环回 / 链路本地 / 保留 IP；每一跳重定向重新校验，最多 3 跳；可用 `limits.URL_HOST_ALLOWLIST` 收紧为域名白名单。残余风险：DNS rebinding（校验与实际连接之间的再次解析）。
- **预算**：下载受 `Content-Length` 预检 + 总时限看门狗约束（慢速 drip 也会被打断）；子进程 stderr 写入临时文件且最多回读 8KB；worker 只继承环境变量白名单，工作目录固定为包根目录。
- **像素**：不再改写 Pillow 全局 `Image.MAX_IMAGE_PIXELS`；解码前按 `MAX_DECODE_PIXELS` 检查，SVG 渲染按 `MAX_RENDER_PIXELS` / `MAX_RENDER_EDGE` 收敛尺寸，CDR 解压有单条目与累计预算。
- **错误**：对外 `error` 经脱敏（去本地路径 / URL 凭据）、限长 300 字符；完整细节只写 `thumbtool` logger 的 debug 日志。
- **输出**：CLI 拒绝 `-o` 指向源文件、拒绝符号链接，采用同目录临时文件 + `os.replace` 原子写。
- `isolate=False` / `--no-isolate` 是调试逃生口：Python 无法中断进程内 C 解码，其墙钟时间不受保证（解码尺寸仍受像素预算约束）。
- 队列（`GATE`）与并发上限 10 是**单 Python 进程内**的；多进程部署（如多个 gunicorn worker）需在进程外再做一层全局限流，避免进程数 × 10 倍放大内存。

## 实测结果（2026-12-29，本机）

* 9 种格式样例全部 `status=ok`、输出 256×256；`pytest tests -q` → **65 passed**

* **真实业务样本**：`docs/测试.txt` 的 66 个 URL 逐项跑通 → **66/66 `ok`**（CDR 16 / DXF 10 / SVG 10 / DST 10 / PLT 10 / TIF 10），平均 0.96s、最慢 3.00s；明细见 `tests/out/real/report.md`，拼图见 `tests/out/real/contact_sheet.png`

* 样例缩略图（`tests/out/`）：



![contact sheet](tests/out/contact_sheet.png)



* 已核实细节：


  * 真实 `.plt` 样本多为传统 HP-GL（`IN;` + `VS`/`PW` + 空格分隔坐标），`ezdxf.hpgl2` 无法解析；新增 Pillow 自绘折线路径后 10/10 出图，解码耗时从 ~2.3s 降到 ~0.01s

  * `pyembroidery.write_png` 接受 `BytesIO`；针迹点稀疏（大跨度直线）时 DST 编码器会把中间点记为跳针，样例改为密针距后渲染完整

  * CDR 的 ZIP / RIFF (`DISP`) 两条预览提取路径均用自造样本验证通过

  * JPEG 4000×3000 + EXIF orientation=6 正确转正为竖图，`draft()` 生效

## 目录结构



```
thumbtool/
  __init__.py   api.py  cli.py  pipeline.py  detect.py  limits.py
  postprocess.py  placeholder.py  cache.py  worker.py
  decoders/  __init__.py  raster.py  svg.py  dxf.py  plt.py  cdr.py  dst.py
tests/
  make_fixtures.py  conftest.py  test_formats.py  test_fallbacks.py  test_hardening.py
  hang_worker.py    测试专用挂起 worker（生产包内无测试钩子）
  run_real_samples.py  按 docs/测试.txt 逐项跑真实样本并出报告
  fixtures/   自造 9 种格式样例（运行 make_fixtures.py 生成）
  out/        实测缩略图与 contact_sheet.png
  out/real/   66 个真实样本的缩略图、report.md / report.json / contact_sheet.png
pyproject.toml  requirements.txt
```

## 测试



```
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest tests -q

# 单独重新生成样例
.\.venv\Scripts\python.exe tests\make_fixtures.py tests\fixtures
```

用例覆盖：9 格式成功路径、PNG 透明保留、JPEG EXIF 转正、TIFF 取首页、cover 裁剪、jpg/webp 输出、子进程与同进程一致性、损坏 / 空文件 / 未知扩展名 / 超大门限 → 占位图、超时强杀（测试专用 `tests/hang_worker.py`，生产包内无测试钩子）、负缓存、8 线程并发、CLI JSON 与退出码；`test_hardening.py` 另覆盖 SSRF 预检、下载预算、半透明保真、不放大、占位图小尺寸、svgz、极端 SVG 比例、参数严格校验、错误脱敏、进程树隔离与源文件覆盖保护。

真实样本批量验证（读取 `docs/测试.txt` 中的 URL 逐个生成）：

```
.\.venv\Scripts\python.exe tests\run_real_samples.py 256 20
# 结果：tests/out/real/report.md、report.json、contact_sheet.png 与逐张缩略图
```

## 已知限制与后续

* **真实文件校准（已完成）**：用 `docs/测试.txt` 的 66 个业务 URL 逐项验证，结果见 `tests/out/real/report.md` 与 `contact_sheet.png`。剩余边界：CDR 极老版本或未保存缩略图的文件只能出占位图；非 HP-GL 的私有 `.plt` 变体仍需另加解析器；DNS rebinding 未做 IP 固定（见安全边界）

* 后台常驻 worker 池（当前每次子进程冷启动，DXF 首次约 1–2s）

* 更多格式：PDF / Office / 视频 /psd 等可照 `decoders/` 契约扩展

* Windows 下 SVG 文字使用 resvg 默认字体回退（无中文字体时会用系统字体，个别样式可能偏差）