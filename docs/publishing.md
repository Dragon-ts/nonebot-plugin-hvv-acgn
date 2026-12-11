# 发布流程

## 1. 配置 PyPI Trusted Publisher（首次发布）

在 [PyPI 的 Publishing 设置](https://pypi.org/manage/account/publishing/)登录自己的账号，添加 GitHub Actions **Pending Publisher**。如果项目已经在 PyPI 存在，请在该项目的 Publishing 页面添加 Trusted Publisher。

| 字段 | 值 |
|---|---|
| PyPI Project Name | `nonebot-plugin-hvv-acgn` |
| Owner | `Dragon-ts` |
| Repository name | `nonebot-plugin-hvv-acgn` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

GitHub 仓库可以在 **Settings → Environments** 新建 `pypi`，并限制只允许 `main` 部署。这个流程不会要求填入或保存 PyPI API Token。

## 2. 发布 Python 包

到仓库的 **Actions → Build and publish → Run workflow**，选择 `main` 运行。普通 push/PR 只做测试和打包，不会上传 PyPI。手动运行 `main` 时，只有测试和包检查通过后才会上传 `pyproject.toml` 中的版本。

`attestations` 默认开启，为发布产物生成可选的 Sigstore 证明。如果已确认签名服务连续故障且版本尚未上传，可以仅为本次手动发布关闭它；测试、包检查、`pypi` 环境和 OIDC Trusted Publishing 均保持不变。

发布后确认 [PyPI 页面](https://pypi.org/project/nonebot-plugin-hvv-acgn/)显示正确的版本。后续发布先提高版本号再重跑；同一版本不能覆盖。构建产物只包含独立插件，不应放入任何上游素材、用户存档或凭据。

## 3. 提交 NoneBot 商店审核

在 [NoneBot 官方插件商店](https://nonebot.dev/store/plugins)点击 **发布插件**，根据[官方指南](https://nonebot.dev/docs/developer/plugin-publishing)填写：

- 显示名称：`四万分之一`
- PyPI 项目名：`nonebot-plugin-hvv-acgn`
- 插件模块名：`nonebot_plugin_hvv_acgn`
- 标签：`[{"label": "抽卡", "color": "#ea5252"}]`
- 配置项：留空。没有卡池时也可以加载插件；使用抽卡指令才需要本地 `cards.json` 或由它导入的 SQLite 卡池。

商店表单会跳转到 [NoneBot 仓库的发布 Issue](https://github.com/nonebot/nonebot2/issues/new?template=plugin_publish.yml)，最终提交后等待 NoneFlow 检查和维护者审核。PyPI 上传成功不会自动上架商店。
