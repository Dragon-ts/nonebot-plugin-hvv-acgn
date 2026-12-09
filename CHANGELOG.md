# 更新记录

## 0.2.0

- 新增只读 SQLite 卡池，抽卡、查卡和图鉴按需读取卡片，不再把整份卡池展开到 Python 内存。
- 可用 `python -m hvv_acgn_catalog cards.json cards.sqlite3` 从原 JSON 导入。导入命令不需要启动 NoneBot，也不会覆盖已有文件。
- 原 JSON 卡池仍然可用。切换卡池格式无需迁移玩家存档，抽卡概率、档位和查卡规则不变。

## 0.1.0

- 首次发布：支持 OneBot v11 的领包、开包、图鉴和查卡指令，玩家进度保存在本地 SQLite。
