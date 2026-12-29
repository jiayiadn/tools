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
#   --timeout 10     单次墙钟预算（秒），默认 10
#   --max-bytes N    输入大小闸门（字节），默认 200MB
#   --no-isolate     同进程解码（调试用）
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
| tif / tiff   | Pillow，取第 1 页                                                                                                     | 否   |
| svg          | `resvg-py`，2× 超采样渲染，不执行脚本、不联网                                                                                     | 子进程 |
| dxf          | `ezdxf.recover` + `ezdxf.addons.drawing`（matplotlib Agg）                                                          | 子进程 |
| plt          | `ezdxf.addons.hpgl2`：缺失 `ESC%0B` 前缀时自动补齐 → `to_pixmap`，失败改 `to_svg` → resvg                                       | 子进程 |
| cdr          | 内嵌预览：X4+ ZIP（`previews/thumbnail.png`、`metadata/thumbnails/page1.bmp`…）→ 旧版 RIFF `DISP` 块（CF\_DIB）→ 扫描内嵌 PNG/JPEG | 子进程 |
| dst          | `pyembroidery.read` → `write_png`；无效时退化为 PIL 自绘针迹                                                                 | 子进程 |
| 其它 / 损坏 / 超大 | 占位图（圆角卡片 + 扩展名角标）                                                                                                 | —   |

### 管线



1. **接入**：本地路径或 http (s) URL；大小超过 `max_bytes` → 占位图；单次调用 `timeout` 秒墙钟预算

2. **探测**：扩展名 + 前 4KB 魔数（PNG/JPEG/TIFF/ZIP/RIFF/SVG/DXF/HP-GL）

3. **负缓存**：失败结果按（路径 + mtime + 大小 + 参数）记住 300 秒，不反复解码坏文件

4. **解码**：位图走 Pillow；其余 5 类走独立子进程（`python -m thumbtool.worker`），超时强杀，崩溃 / 卡死不影响主进程；并发闸门 4

5. **后处理**：EXIF 转正 → `contain`（等比内缩、居中透明画布）或 `cover`（短边铺满、居中裁剪）→ 编码 PNG/JPEG (白底)/WebP

## 实测结果（2026-12-29，本机）

* 9 种格式样例全部 `status=ok`、输出 256×256；`pytest tests -q` → **27 passed**

* 样例缩略图（`tests/out/`）：



![contact sheet](tests/out/contact_sheet.png)



* 已核实细节：


  * HP-GL 文件没有 `ESC%0B` 前缀时 `ezdxf.hpgl2.to_pixmap` 返回空 → 代码自动补前缀，`dpi=300` 输出清晰可读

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
  make_fixtures.py  conftest.py  test_formats.py  test_fallbacks.py
  fixtures/   自造 9 种格式样例（运行 make_fixtures.py 生成）
  out/        实测缩略图与 contact_sheet.png
pyproject.toml  requirements.txt
```

## 测试



```
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest tests -q

# 单独重新生成样例
.\.venv\Scripts\python.exe tests\make_fixtures.py tests\fixtures
```

用例覆盖：9 格式成功路径、PNG 透明保留、JPEG EXIF 转正、TIFF 取首页、cover 裁剪、jpg/webp 输出、子进程与同进程一致性、损坏 / 空文件 / 未知扩展名 / 超大门限 → 占位图、超时强杀（1.5s 预算实测 2–3s 内返回）、负缓存、8 线程并发、CLI JSON 与退出码。

## 已知限制与后续

* **真实文件校准**：当前 CDR/DXF/PLT/DST 用的是自造样本；拿到真实 CorelDRAW / CAD / 绣花文件后可能需要微调（CDR 极老版本或未保存缩略图的文件只能出占位图；PLT 若并非 HP-GL 需另加解析器）

* 后台常驻 worker 池（当前每次子进程冷启动，DXF 首次约 1–2s）

* 更多格式：PDF / Office / 视频 /psd 等可照 `decoders/` 契约扩展

* Windows 下 SVG 文字使用 resvg 默认字体回退（无中文字体时会用系统字体，个别样式可能偏差）