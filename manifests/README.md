# 私有恢复清单

真实清单位于仓库根目录下的 `local/manifests/`，不进入公开仓库：

| 文件 | 内容 |
|---|---|
| `npm-global.txt` | 每行一个固定版本 `package@1.2.3`，可带注释 |
| `Brewfile` | Homebrew 前置依赖，不应重复声明 npm 包 |
| `assets.json` | `inventory.sh` 生成的技能和独立 CLI 快照、SHA256、平台、来源及阻塞项 |
| `skill-lock.json` / `skill-sources.txt` | 旧来源记录，仅留作溯源，不覆盖全局 lock 或按浮动 URL 自动重装 |

快照位于 `local/snapshots/`，按内容哈希去重，换机时必须与清单一并迁移。
盘点更新清单，保留旧快照；启动脚本尚缺解释器或依赖时会标为不可恢复。
npm 版本与快照哈希分别用于校验对应资产，Homebrew bundle 不锁定历史版本。
完整步骤见 [换机恢复](../README.md#工作电脑双库换机恢复)。
