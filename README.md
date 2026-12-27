# NoneBot2 · 四万分之一

[四万分之一离线版（hvv-ACGN100b）](https://github.com/BInBilibili/hvv-ACGN100b)的独立移植，支持文字抽卡和可选 Pillow 卡图。复用上游的卡池数据格式，机器人运行时不需要网页、浏览器或 Node.js。插件安装包不包含上游数据或素材。

## 安装到已有 NoneBot2 机器人

需要 Python 3.10+、NoneBot2 2.4+ 和 OneBot v11 适配器（例如接入 NapCat 的 QQ 机器人）。

### NB-CLI（商店上架后）

在机器人项目目录执行：

```bash
nb plugin install nonebot-plugin-hvv-acgn
```

### 从源码安装

```bash
git clone https://github.com/Dragon-ts/nonebot-plugin-hvv-acgn.git
# 在机器人使用的 Python 环境里执行；路径按实际克隆位置调整
python -m pip install -e ./nonebot-plugin-hvv-acgn
```

从源码安装后，在机器人的 `pyproject.toml` 中，把 `"nonebot_plugin_hvv_acgn"` 加入已有的 `[tool.nonebot]` 的 `plugins` 列表。

卡池需单独准备，并遵守上游数据的使用条款。可以把已有项目的 `data/cards.json` 路径填入机器人的 `.env`，或者在**机器人根目录**只下载这一份 JSON：

```powershell
New-Item -ItemType Directory -Force data/hvv_acgn | Out-Null
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/BInBilibili/hvv-ACGN100b/main/data/cards.json' -OutFile 'data/hvv_acgn/cards.json'
```

| `.env` 配置项 | 默认值 | 用途 |
|---|---|---|
| `HVV_ACGN_CARDS_PATH` | `data/hvv_acgn/cards.json` | 原版列式卡池 JSON，或由下方命令生成的 SQLite 卡池；可用绝对路径 |
| `HVV_ACGN_STRICT_TIERS` | `true` | 如当前网页版，按人气分配档位但保留各档人数；设 `false` 使用文件原档位 |
| `HVV_ACGN_ART_DIR` | 未配置（只发文字） | 本地立绘目录，通常指向上游项目的 `assets` |
| `HVV_ACGN_FONT_PATH` | 自动找系统中日韩字体 | 可指定本地 `.ttf`、`.ttc` 或 `.otf` 字体 |
| `HVV_ACGN_UR_TEMPLATE_DIR` | 未配置（仍用独立绘制样式） | UR 原型空白模板目录；只影响 UR，见下文 |
| `HVV_ACGN_RECORDS_PATH` | 未配置 | 可选 `sr.json`，仅 JSON 卡池在开启卡图时读取；SQLite 用导入参数 `--records` |

相对路径基于机器人进程的工作目录。第一次使用游戏指令时加载卡池、创建存档；更新文件或配置后重启机器人。玩家按「适配器 + 用户 ID」区分，同一 QQ 号可跨群使用；不和网页存档互通。

### 存档与命令迁移

**0.3.5 升级说明**：默认玩家存档仍为 LocalStore 插件数据目录的 `game.sqlite3`，默认用户无需迁移。原来设置了 `HVV_ACGN_DB_PATH` 的用户，请先停机并备份存档（包括存在的 `-wal`、`-shm` 文件），将存档及配套文件按 `game.sqlite3`、`game.sqlite3-wal`、`game.sqlite3-shm` 命名放入空的目标目录，移除旧配置。可在 `.env` 指定该插件的目录，例如 `LOCALSTORE_PLUGIN_DATA_DIR={"nonebot_plugin_hvv_acgn":"D:/hvv/save"}`。不要覆盖已有存档。卡池、立绘等输入文件路径不受影响。

离线工具已从 `hvv_acgn_catalog` 移到 `nonebot_plugin_hvv_acgn.catalog`，仍可独立运行，不需要初始化机器人。

### 可选：把卡池导入 SQLite

在安装了插件的 Python 环境中运行（输出文件必须不存在）：

```bash
python -m nonebot_plugin_hvv_acgn.catalog data/hvv_acgn/cards.json data/hvv_acgn/cards.sqlite3
```

修改机器人的 `.env` 并重启：

```dotenv
HVV_ACGN_CARDS_PATH=data/hvv_acgn/cards.sqlite3
```

SQLite 卡池按需读取，不必在运行时加载整个 JSON。它和玩家存档 `game.sqlite3` 分开，切换卡池格式不会改动存档，也不需要 PostgreSQL。继续用 JSON 也可以，不用改原配置。

导入只保留插件使用的字段，不是完整网页数据的备份。建议另存原 JSON，方便更新；SQLite 的索引和卡面详情也会占空间，文件不一定比 JSON 小。**0.2.0 导入的 SQLite 卡池仍可直接用**，不改玩家存档；旧库缺少的卡面字段会显示为未详。需要补齐时，可以用原 JSON 重新导入一个新文件。

### 可选：开启 `/开包` 卡图

在机器人使用的 Python 环境中安装图片依赖，然后把可使用的立绘目录（已有目录或由下方脚本准备）写入机器人的 `.env` 并重启：

```bash
python -m pip install -U 'nonebot-plugin-hvv-acgn[images]'
```

```dotenv
HVV_ACGN_ART_DIR=D:/hvv-ACGN100b/assets
# 使用 JSON 卡池时可填；提供原作设定的属性、愿望、天赋和对应评分
HVV_ACGN_RECORDS_PATH=D:/hvv-ACGN100b/data/sr.json
# 可选：有权使用的本地简介目录；直接包含 00.json 到 ff.json 分片
HVV_ACGN_SUMMARY_DIR=D:/hvv-ACGN100b/data/summary
# 如自动找不到中日韩字体，可手动填写字体路径
# HVV_ACGN_FONT_PATH=D:/fonts/NotoSansCJK-Regular.ttc
```

- 按角色 ID 查找 `assets/cards/<id>.webp`；UR 优先使用可选的 `assets/ur-bgm/<id>.webp`。也可直接把少量 `<id>.webp` 放在配置目录下。机器人运行时不联网取图。
- 需要中日韩字体。Windows 可使用微软雅黑；Debian/Ubuntu 可安装 `fonts-noto-cjk`。若缺立绘、字体或 Pillow，或卡图生成出错，仍会发文字，抽中的卡照常计入图鉴。
- Pillow 在成功抽到卡后绘制 N/R/SR/SSR/UR 卡图，不批量预渲染。最多缓存 256 张卡图（LocalStore 的插件缓存目录下 `card-images`），独立绘制样式用 JPEG，UR 原型用无损 PNG。原始立绘、模板和存档不在该缓存中。

0.3.4 起，五档均展示评分、排名、六维和天赋栏。有愿望显示愿望，否则按角色 ID 读取本地简介；没找到时标「暂无资料」，无天赋标「无」。简介目录对 JSON 和 SQLite 都生效，可只放需要的分片，不用重新导入卡池。卡图上的长文会按版面截短。

JSON 卡池（已开启卡图）和由 0.3.4 起重新导入的 SQLite 卡池，即使没有 `sr.json` 也能按普通角色属性规则计算六维和评分。没有该文件时，无法还原其中单独设定的属性、愿望或天赋，数值可能与网页不同。要保留原作设定，可用 `--records` 导入一个新 SQLite 文件，再将 `HVV_ACGN_CARDS_PATH` 指向它：

```bash
python -m nonebot_plugin_hvv_acgn.catalog data/hvv_acgn/cards.json data/hvv_acgn/cards-v2.sqlite3 --records path/to/sr.json
```

新库运行时不需要原始 JSON 或 `sr.json`。简介分片与卡池独立，只有配置了本地目录才读取，不随插件分发，请只使用有权读取和发送的资料。

### 可选：启用原型 UR 卡面（0.3.3 起）

这个样式使用最初 Pillow 预览的合成方式，而不是重新绘制边框。它会在 `/开包` 抽到 UR 时发送 544×1360 的无损 PNG；N、R、SR、SSR 不变。先按上一节配置立绘和卡面详情（`sr.json` 或带 `--records` 导入的 SQLite）。

已有原型模板时，直接使用它的 `ur-layout.json` 和 4 张 `ur-*.png`；只需安装上一节的 `[images]` 依赖，不必安装模板工具或浏览器。没有模板时，在**机器人根目录**安装一次性准备工具并生成：

```bash
python -m pip install -U 'nonebot-plugin-hvv-acgn[images,template]>=0.3.3'
python -m playwright install chromium
python -m nonebot_plugin_hvv_acgn.catalog.prepare_ur
```

如果已经装了 Chromium、Chrome 或 Edge，可跳过浏览器安装，用 `python -m nonebot_plugin_hvv_acgn.catalog.prepare_ur --browser "浏览器可执行文件路径"`。若公开镜像加载超时，可启动有权使用的本地离线网页版，再加 `--site http://127.0.0.1:8787/`（端口按实际修改）。工具使用隔离的临时浏览器会话，不读取或改动日常浏览器存档；只把 4 张空白层和布局保存到本地，不保存角色立绘或字体。

在机器人的 `.env` 加上下面一行并重启。若用 `--output` 另选目录，这里也要填相同目录：

```dotenv
HVV_ACGN_UR_TEMPLATE_DIR=data/hvv_acgn/ur-template
```

Chromium 只在准备模板时使用；开包只用本地的 Pillow、模板、字体和立绘。如果显式配置的模板无效，UR 会回退为文字，不会悄悄替换成另一种卡面。同一份模板、卡池详情、字体和立绘可重现原预览；上游页面或本机字体变化可能导致差异。模板和素材不随插件分发，请只在有权使用的情况下本地准备。

### 可选：用脚本准备本地立绘

建议使用 `0.3.2` 或更新版。下载脚本单独执行，无需启动 NoneBot 或安装 Pillow。只下载你有权使用的立绘：上游注明素材仅供本地个人研究，不可二次分发；未经授权请勿在公开群里发送这些素材。脚本只保存到本地，不上传或随插件分发图片。

```bash
# 按角色 ID 下载；--ur-bgm 也尝试下载这些 ID 的 UR 备用立绘
python -m nonebot_plugin_hvv_acgn.catalog.download_art --ur-bgm 10452 273
# 或从本地 JSON/SQLite 卡池按人气选取 10 张 UR
python -m nonebot_plugin_hvv_acgn.catalog.download_art --catalog data/hvv_acgn/cards.sqlite3 --tier UR --limit 10 --ur-bgm
```

- 默认保存到 `data/hvv_acgn/assets/`，可用 `--output` 修改。然后在机器人 `.env` 设置 `HVV_ACGN_ART_DIR=data/hvv_acgn/assets`（或填写自定义目录），并重启机器人。
- `--catalog` 默认最多选 20 张，`--limit` 调整上限。默认按严格档位筛选；如果机器人设置了 `HVV_ACGN_STRICT_TIERS=false`，脚本也加上 `--source-tiers`。
- 只从[离线镜像的公开页面](https://binbilibili.github.io/hvv-ACGN100b/)逐张下载。已有文件不覆盖；中断或遇到限流、网络错误后，重新运行同一条命令会跳过已下载的文件。缺少 UR 备用图不影响使用普通立绘。

## 指令

下表以 NoneBot 默认命令前缀 `/` 为例。四个游戏指令也可以加 `四万`，例如 `/四万开包`。

| 指令 | 功能 |
|---|---|
| `/四万分之一` | 帮助 |
| `/领包` | 初次送 10 个基础包；之后按宿主机本地日期每天可领 1 个 |
| `/开包` | 消耗 1 个基础包，抽 1 张卡；配置立绘后可发送卡图和剩余包数 |
| `/图鉴 [页码]` | 看个人进度、拥有数量和卡片列表 |
| `/查卡 初音未来` | 按中日文角色名、作品名或 `#角色ID` 查卡和持有状态 |

首次抽卡必出随机 N；之后按原项目的第一等级基础概率抽档，再在档内等概率抽卡：N 51%、R 30%、SR 14%、SSR 4%、UR 1%。重复卡累计持有数。这里没有还原网页的等级、保底、星辰市场、十连或其他卡包；每日领包是本插件的简化规则。

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test,images]'
.\.venv\Scripts\python.exe -m pytest
```

测试使用小型自建卡池，不需要下载上游文件。

插件源码采用 [MIT 许可](LICENSE)；不包含或授权使用上游卡池、角色资料和卡图。发布步骤见[维护者指南](docs/publishing.md)。
