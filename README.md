# NoneBot2 · 四万分之一

[四万分之一离线版（hvv-ACGN100b）](https://github.com/BInBilibili/hvv-ACGN100b)的独立文字版移植。复用原项目的 `data/cards.json` 数据格式，不需要网页、Node.js 或卡图。插件代码包不包含上游数据或素材。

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
| `HVV_ACGN_DB_PATH` | LocalStore 的插件数据目录下的 `game.sqlite3` | 可覆盖 SQLite 存档位置，例如指向旧版存档 |
| `HVV_ACGN_STRICT_TIERS` | `true` | 如当前网页版，按人气分配档位但保留各档人数；设 `false` 使用文件原档位 |

相对路径基于机器人进程的工作目录。第一次使用游戏指令时加载卡池、创建存档；更新文件或配置后重启机器人。玩家按「适配器 + 用户 ID」区分，同一 QQ 号可跨群使用；不和网页存档互通。

### 可选：把卡池导入 SQLite

在安装了插件的 Python 环境中运行（输出文件必须不存在）：

```bash
python -m hvv_acgn_catalog data/hvv_acgn/cards.json data/hvv_acgn/cards.sqlite3
```

修改机器人的 `.env` 并重启：

```dotenv
HVV_ACGN_CARDS_PATH=data/hvv_acgn/cards.sqlite3
```

SQLite 卡池按需读取，不必在运行时加载整个 JSON。它和玩家存档 `game.sqlite3` 分开，切换卡池格式不会改动存档，也不需要 PostgreSQL。继续用 JSON 也可以，不用改原配置。

导入只保留本插件使用的角色 ID、中日文名、作品名、原档位和原始顺序，不是完整网页数据的备份。建议另存原 JSON，方便更新卡池。SQLite 的索引也会占空间，文件不一定比 JSON 小。

## 指令

下表以 NoneBot 默认命令前缀 `/` 为例。四个游戏指令也可以加 `四万`，例如 `/四万开包`。

| 指令 | 功能 |
|---|---|
| `/四万分之一` | 帮助 |
| `/领包` | 初次送 10 个基础包；之后按宿主机本地日期每天可领 1 个 |
| `/开包` | 消耗 1 个基础包，抽 1 张卡 |
| `/图鉴 [页码]` | 看个人进度、拥有数量和卡片列表 |
| `/查卡 初音未来` | 按中日文角色名、作品名或 `#角色ID` 查卡和持有状态 |

首次抽卡必出随机 N；之后按原项目的第一等级基础概率抽档，再在档内等概率抽卡：N 51%、R 30%、SR 14%、SSR 4%、UR 1%。重复卡累计持有数。这里没有还原网页的等级、保底、星辰市场、十连、卡图或其他卡包；每日领包是文字版的简化规则。

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
.\.venv\Scripts\python.exe -m pytest
```

测试使用小型自建卡池，不需要下载上游文件。

插件源码采用 [MIT 许可](LICENSE)；不包含或授权使用上游卡池、角色资料和卡图。发布步骤见[维护者指南](docs/publishing.md)。
