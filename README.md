# hermes-qual-pipeline

资质整理流水线的 Hermes Desktop 插件：把每个产品的一堆资质扫描件 → 合并成一份 PDF → 整本归一成竖版 A4 → 逐页盖检测专用章 → 归档到「资质整理平台」同款目录结构。

## 功能

- **合并 / 盖章 / 归档**：左侧面板选「待合并资料」文件夹、选印章、调章宽度，跑完看实时进度与归档批次。
- **替换某几页**：用户粘贴一份归档 PDF 路径 → 面板用 Hermes 配置里的视觉模型逐页认类（营业执照 / 食品生产许可证 / 检测报告）→ 选一份新文件 → 列出会同步修改的同名归档件（各自按自己的章重新盖，旧件先备份）→ 替换并同步。
- **页脚**：合并时每页左下角加一行浅灰小字 `287西米 · 第 4/7 页`，打印出来一叠证照也能认出是谁的、缺没缺页。替换页时换进来的新页同样补页脚。

## 目录

| 路径 | 作用 |
| --- | --- |
| `engine/qual_engine.py` | 引擎（合并 / A4 归一 / 盖章 / 归档 / `pages` / `replace` 子命令） |
| `dashboard/plugin_api.py` | 面板后端路由（`/api/plugins/qual-pipeline/*`） |
| `desktop/plugin.js` / `plugin.mjs` | 面板界面（同一份，改完要同步） |
| `data/` | 运行时状态（jobs.json、逐页预览图），不入库 |

## 引擎命令行

```bash
# 跑一整批
python engine/qual_engine.py run --source <来源文件夹> --workspace <工作区> \
    --seal 广供检测电子章 --seal-name 广供检测电子章 \
    --batch 20260101_010101_资质整理 --stage merge,stamp,archive --jobs 2

# 只看某份 PDF 每页是什么（出缩略图 + 文本）
python engine/qual_engine.py pages --pdf <某份.pdf> --out <目录> --width 420

# 替换某几页并同步同名件；不加 --apply 只出计划
python engine/qual_engine.py replace --file <哪份.pdf> --pages 4-7 \
    --new-file <新报告.pdf> --workspace <工作区> [--apply]
```

## 依赖

- 引擎：Python 3.14 + PyMuPDF(`fitz`) + Pillow
- 后端：FastAPI / pydantic / PyYAML（Hermes 自带）
- 视觉认页：Hermes `config.yaml` 里 `custom_providers` 中型号带 `4v`/`vl`/`vision` 的模型（如 `glm-4v-flash`）
