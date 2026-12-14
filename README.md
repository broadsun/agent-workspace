# agent-workspace

把 CLI、技能与知识库接入配置从具体客户端中独立出来，支持检查、备份和换机恢复。
公开仓库只保存机制和模板；真实清单、规则、路径、来源及快照放在 `local/`，不上传公开仓库。
登录态和凭据不迁移，客户端账号额度不合并。

## 知识库读取与写入

知识库范围由本机配置决定：`dual` 模式下，每个任务都读取个人库和工作库入口；
`personal` 模式下，只读取和写入个人库，不要求下载、访问或创建工作库。
模式不随当前任务类型切换，正文按需检索。

双库模式下，同一条知识可保存两份：个人版保留通用原理和去除公司特征的经验，
工作版保留真实工程事实与来源。个人版仍能辨认公司或还原内部实现时，需要继续抽象。

客户端规则指向 `${HOME}/.config/agent-workspace/knowledge.md`，由该文件登记启用的知识库路径和写入规则；
项目中的指针不携带公司路径。
读取知识不代表允许复制、公开或上传其原始内容。规则扫描不能替代语义判断。

## 可编辑配置

工作电脑使用 `templates/clients.example.json`；私人电脑使用 `templates/clients.personal.example.json`，
复制到 **agent-workspace 仓库根目录下的 `./local/config.json`** 后修改。
这里是相对于仓库根目录的路径，不是 `~/.config/agent-workspace/config.json`。
例如仓库位于 `/Users/<username>/ai_workspace/agent-workspace` 时，绝对路径是
`/Users/<username>/ai_workspace/agent-workspace/local/config.json`。
不要直接把工作机的整个 `local/` 搬到私人电脑。
路径支持 `${HOME}`、`${CODEX_HOME}` 和 `${WORKSPACE_ROOT}`；
`CODEX_HOME` 未设置时使用 `~/.codex`。旧 `config.local.sh` 已停用。

| 配置                                             | 用途                            |
| ---------------------------------------------- | ----------------------------- |
| `clients.<name>.skills_dir`                    | 每个客户端的技能分发目录                  |
| `clients.<name>.pointer_files`                 | 该客户端实际读取的规则入口                 |
| `clients.<name>.pointer_scope` / `projects`    | `project` 模式为每个已登记项目维护根目录 `AGENTS.md` |
| `clients.<name>.skill_mode`                    | `symlink` 使用共享软链接；`copy` 复制技能目录并校验逐文件哈希和权限 |
| `clients.<name>.builtin_skills_dir`            | 客户端内置技能目录；同名技能保留内置版本，不再复制共享版本 |
| `clients.<name>.enabled`                       | 是否参与安装与检查                     |
| `clients.<name>.evidence` / `runtime_verified` | 路径依据与是否经过客户端实际加载验证            |
| `knowledge_mode`                               | `dual` 或 `personal`，含义见上文；省略时默认 `dual` |
| `knowledge`                                    | 启用的知识库位置、类型和标签；须与模式一致 |
| `writing_policy.restricted_sources`            | 当前按工作资料处理的来源；扫描规则另见下文         |
| `inventory_roots`                              | 需要备份的技能目录；同名不同内容按来源目录分别保留     |
| `cli_inventory_dirs` / `required_clis`         | 独立 CLI 盘点目录与必需命令              |
| `cli_external_runtime`                         | 不能仅靠二进制恢复的命令及其运行文件依赖          |
| `legacy_pointer_files`                         | 需要移除旧受管块的入口，保留其余文字并备份         |
| `hook_delegates`                               | 已人工核实会调用仓库原生 hook 的全局 hook 指纹 |

客户端适配差异：

| 客户端 | 规则范围与入口 | 技能目录与分发方式 | 接入差异 |
|---|---|---|---|
| Codex | 全局：`${CODEX_HOME}/AGENTS.md` | `${CODEX_HOME}/skills`，软链接 | 无额外目录参数 |
| Trae CN | 全局：`~/.trae-cn/user_rules/agent-workspace.md` | `~/.trae-cn/skills`，软链接 | 无额外目录参数；规则路径依据[官方说明](https://docs.trae.cn/ide_rules) |
| WorkBuddy AI 桌面端 | 全局：`~/.workbuddy-ai/rules/agent-workspace.md` | `~/.workbuddy-ai/skills`，软链接 | 不能与 CodeBuddy CLI 的目录混用 |
| Doubao 工作 | 项目：使用者登记目录根部的 `AGENTS.md`；尚未验证全局规则入口 | 当前豆包环境的 `workspace/.user_skills`，完整复制并校验；保留 `.skills` 中的同名内置技能 | 先运行客户端创建环境；首次绑定须传 `--project`。目录发现失败或有多个环境时，用 `--workspace` 指定 |

这些路径可在配置中覆盖；安装后按[客户端实测步骤](#6-恢复后检查与客户端实测)确认加载情况。

## 统一接入入口

安装与接入统一使用 `scripts/bootstrap.sh`：

| 用法 | 执行范围 |
|---|---|
| `bash scripts/bootstrap.sh` | 整机恢复：按清单安装 CLI、恢复快照、分发到所有启用客户端、安装规则与提交守卫、完整验收 |
| `bash scripts/bootstrap.sh --agent trae` | 只接入 Trae：使用本机已有共享技能和知识库，启用该客户端、安装技能入口与规则、保存配置 |
| `bash scripts/bootstrap.sh --agent codex --agent workbuddy` | 同时接入所选客户端，保留其他客户端配置和文件 |
| `bash scripts/bootstrap.sh --agent doubao --project "/your/chosen/folder"` | 接入豆包，并登记使用者自行选择的工作目录 |
| 上述命令追加 `--dry-run` | 只检查和预览，不修改配置或文件 |
| 上述命令追加 `--knowledge-only` | 不安装或分发技能；整机模式仍维护提交守卫，指定客户端模式只维护所选客户端的规则和本机知识库登记 |

单独接入使用本机已有资产，不安装软件包、不恢复快照、不修改 Git hook；
输出 `scope: "client-setup"`，不包含无关客户端或整机资产验收。
`--skip-cli`、`--skip-skills` 只用于整机恢复，不能与 `--agent` 混用；
`--knowledge-only` 仅检查知识库入口与所选范围，不代表技能或 CLI 已恢复。

`--project`、`--workspace` 当前由豆包适配支持，必须搭配单个 `--agent doubao`。
`--project` 指定你选择的已有目录，保存到 `clients.doubao.projects`；脚本不默认选取当前目录，
也不修改豆包 UI 的主文件夹设置。`--workspace "/actual/doubao/agent_mode/workspace"`
指定包含 `.user_skills`、`.skills` 的客户端环境目录。
暂不绑定时，设置 `pointer_scope: "none"`、`projects: []`、`pointer_files: []`，仍可分发技能，
验收会报告知识库入口未配置。

显式选择已关闭的客户端会启用它。未知客户端、含糊的目录参数或冲突会在写入前报错；
状态通过 `verify-setup.sh` 检查。

## 本机维护

```bash
bash scripts/inventory.sh --dry-run
bash scripts/inventory.sh
bash scripts/link-skills.sh --all --dry-run
bash scripts/link-skills.sh --all
bash scripts/install-pointers.sh
bash scripts/install-pointers.sh --project /path/to/project
bash scripts/install-git-hooks.sh
bash scripts/install-git-hooks.sh /path/to/personal-knowledge
bash scripts/verify-setup.sh --json
```

盘点将技能资源解引用备份到 `local/snapshots/`，记录逐文件 SHA256、权限和可获得的来源，
不依赖安装器的 lock 登记，也不覆盖全局 lock。断链、缺失资源或凭据型文件会列为阻塞项；
缓存与 `.git` 不进入快照。安装器元数据目录可在对应 root 的 `metadata_entries` 中登记，单独备份。
独立二进制记录平台和哈希；脚本启动器还需补齐解释器及依赖。清单格式见 [manifests/README.md](manifests/README.md)。

分发只处理有效技能，保留冲突和客户端受保护项。同名不同内容不会自动合并或覆盖。
复制模式不会实时跟随源技能更新；再次分发或盘点前，应先核对版本差异。

## 私人电脑：只接入个人知识库

私人电脑只需本仓库的公开脚本、模板和个人知识库。工作知识库、工作机的私有配置及技能快照不迁移。
客户端、个人 CLI 和技能在本机独立安装。

1. 准备 Git、Python 3.9+，安装并登录需要使用的客户端。
2. 克隆本仓库和个人知识库。模板默认个人库位于 `~/knowledge/personal`，也可修改配置为实际路径。
   确认个人库的 `AGENTS.md` 非空，并使用已经说明“按本机启用范围读取”的新版规则，
   避免旧入口仍要求所有电脑读取工作库。
3. 在新电脑的本仓库目录创建配置。以下命令用于首次接入；`cp -n` 保留已有同名文件：

   ```bash
   mkdir -p local
   cp -n templates/clients.personal.example.json local/config.json
   cp -n templates/leak-patterns.example.txt local/leak-patterns.txt
   ```

4. 编辑 `local/config.json`：确认 `knowledge_mode` 为 `personal`，`knowledge` 中只有个人库，
   按实际使用情况设置客户端的 `enabled` 和规则入口。
5. 按[提交前检查](#提交前检查)填写 `local/leak-patterns.txt`；
   模板只有注释，直接复制后尚不能用于扫描。已有全局 Git hook 时，按[配置检查](#3-核对新电脑的配置)核实委托关系。
6. 只安装知识库入口和提交守卫：

   ```bash
   bash scripts/bootstrap.sh --knowledge-only --dry-run
   bash scripts/bootstrap.sh --knowledge-only
   bash scripts/verify-setup.sh --knowledge-only --json
   ```

此流程不需要 `assets.json`、技能快照、Homebrew 或 npm 清单。
不要用 `--skip-cli --skip-skills` 替代 `--knowledge-only`：前者仍会分发技能并执行完整资产验收。
接入后新开会话，确认只读取个人库。以后需要恢复个人 CLI 或技能时，再盘点本机资产并使用完整恢复流程。

## 工作电脑：双库换机恢复

需要迁移三部分：**本仓库、私有恢复包 `local/`、两套知识库**。
以下面向 macOS 的 `knowledge_mode: "dual"` 模式；只接个人库见上一节。
独立二进制快照要求新旧机器的操作系统和 CPU 架构一致，跨平台须重新安装对应 CLI。

### 1. 在旧电脑准备恢复材料

进入旧电脑的本仓库目录，刷新技能与独立 CLI 的备份并保存检查结果：

```bash
cd ~/ai_workspace/agent-workspace
bash scripts/inventory.sh --dry-run
bash scripts/inventory.sh
bash scripts/verify-setup.sh --json > local/verification.json
```

命令中的目录按实际位置修改。盘点会更新 `local/manifests/assets.json` 并生成或复用快照；
存在阻塞项时返回非零状态，但保留已完成的结果。根据报告的 `issues` 和清单的 `status` 检查缺项。
`local/manifests/npm-global.txt` 和 `Brewfile` 需另行核对，盘点不会刷新这两份安装清单。

| 需要带走 | 获取方式与注意事项 |
|---|---|
| 本仓库的脚本和模板 | 已发布的版本可以克隆；尚未发布或有未提交修改时，通过受控渠道拷贝完整仓库，保留 `.git` 和当前修改 |
| 整个 `local/` | 单独通过受控渠道传输，包含配置、扫描规则、清单和快照；仅克隆 GitHub 仓库不会得到这些文件 |
| 个人知识库与工作知识库 | 各自克隆或迁移，保留尚未提交的 `AGENTS.md` 和其他需要带走的内容 |
| CLI 的额外运行环境 | 按阻塞清单另行准备解释器、标准库、软件包或安装方式；单个启动脚本的快照不包含这些依赖 |

本仓库不会自动提交或推送文件。

### 2. 在新电脑准备环境与目录

1. 安装需要使用的客户端并登录；路径与初始化要求见上方适配表。
2. 安装 [Homebrew](https://brew.sh)，准备 Git、Python 3.9+。例如：

   ```bash
   brew install git python
   git --version
   python3 --version
   ```

3. 将本仓库放到例如 `~/ai_workspace/agent-workspace`，把旧电脑的 `local/` 放回仓库根目录。
4. 分别克隆或放回两套知识库，确认各自是可用的 Git 仓库，且 `AGENTS.md` 非空。
5. 确保需要的包源和代码仓库在新电脑可访问，并在新电脑完成相关认证。

部分独立 CLI 恢复到 `~/.local/bin`。若它不在 PATH 中，在 shell 初始化文件中加入下行并重新打开终端；
脚本不修改 shell 配置。

```bash
export PATH="$HOME/.local/bin:$PATH"
```

### 3. 核对新电脑的配置

编辑 `local/config.json`，重点检查：

| 配置或文件 | 新电脑需要确认的内容 |
|---|---|
| `knowledge_mode` / `knowledge` | 双库模式为 `dual`，两套知识库的实际位置均须保留 |
| `clients` | 各客户端的技能目录、规则入口与 `enabled`；不使用的客户端可关闭，其他配置默认按原清单恢复 |
| `shared_skills` / `registry` | 共享技能目录与本机知识库登记文件位置 |
| `legacy_pointer_files` | 只保留新电脑上确实需要清理旧受管块的入口 |
| `local/manifests/assets.json` | 快照的恢复目标 `path`、软链接目标 `link_to` 是否适合新机器 |
| `local/leak-patterns.txt` | 必须存在且包含有效规则；不能使用只有注释的模板 |
| `local/manifests/Brewfile` | 是否确实需要其中全部软件及服务操作 |

建议保持家目录下的相对目录结构。改变布局时，同时核对配置和 `assets.json` 中的恢复路径；
修改 `inventory_roots` 不会重写已有清单。**恢复前不要在空的新电脑上重新盘点，
否则会覆盖迁移来的资产清单。**

在本仓库和个人知识库分别检查现有 Git hook 配置：

```bash
git config --show-origin --get core.hooksPath
```

无输出且退出码为 1 通常表示未设置，使用仓库原生 hook。
若已设置，核实它会调用仓库原生 `pre-commit`，再把路径和 SHA256 登记到 `hook_delegates`。
新电脑上或 hook 内容变化后须重新核实。脚本保留现有安全 hook，未知委托关系会阻止恢复。

### 4. 先预览，再选择恢复范围

在新电脑的本仓库目录执行：

```bash
cd ~/ai_workspace/agent-workspace
bash scripts/bootstrap.sh --dry-run
```

预览会检查配置、知识库、快照哈希、平台及冲突，不联网。
它不能代替实际安装和客户端加载验证。

CLI 清单有 `blocked` 项时，完整恢复会在预检查停止，尚未安装或写入恢复文件。
可先跳过 CLI：

```bash
bash scripts/bootstrap.sh --skip-cli --dry-run
bash scripts/bootstrap.sh --skip-cli
```

`--skip-cli` 跳过 Homebrew、npm 和独立 CLI 恢复，继续处理技能、指针及提交守卫。
最终验收仍检查全部资产，可能因 CLI 缺项返回非零状态；查看报告判断已完成哪些阶段。

恢复材料齐全、清单与实际内容一致时，执行完整恢复：

```bash
bash scripts/bootstrap.sh --dry-run
bash scripts/bootstrap.sh
```

手动安装 CLI 不会自动清除清单中的 `blocked` 状态；须核实运行依赖和恢复材料，
不能只改成 `ready` 绕过检查。继续手工维护时，保留缺项记录并使用 `--skip-cli`。

`--skip-skills` 只跳过技能快照恢复，后续仍会分发技能和验证，因此共享技能目录必须已经可用。

### 5. 脚本具体执行哪些操作

| 顺序 | 操作 | 对新电脑的影响 |
|---|---|---|
| 1 | 预检查配置、规则、知识库入口、hook 与选中资产 | 读取并校验文件、哈希、平台和冲突；发现问题会停止 |
| 2 | 执行 Homebrew bundle | 按 `Brewfile` 安装所列软件，使用 `--no-upgrade`；服务操作按清单执行 |
| 3 | 安装固定版本 npm CLI | 对缺失或版本不同的包执行全局安装；具体包和版本见 `npm-global.txt` |
| 4 | 恢复独立 CLI | 将快照放到资产清单指定的位置并校验内容；已有相同内容跳过，不同内容报冲突 |
| 5 | 恢复技能与安装器元数据 | 恢复共享目录、客户端原有内容和清单里的项目目录，不会克隆这些项目的业务代码 |
| 6 | 分发共享技能 | 按适配表创建软链接或完整副本，保留冲突内容及受保护项 |
| 7 | 安装知识库指针 | 生成本机登记文件，向各客户端入口写入受管块，要求每个任务读取本机已启用的全部知识库；按配置清理旧受管块 |
| 8 | 安装提交守卫 | 给本仓库和个人知识库安装 `pre-commit`，保留并串联已有 hook |
| 9 | 最终验收 | 检查文件、链接、CLI 版本、知识库、提交守卫和候选发布内容，输出 JSON 结果 |

使用 `--skip-cli` 时跳过第 2～4 步；使用 `--skip-skills` 时跳过第 5 步。

完整恢复前尤其要检查 `Brewfile` 中的数据库与服务配置：
如 MySQL、Redis 条目带有 `restart_service: :changed`，Homebrew 会按该设置处理服务。
`--no-upgrade` 不表示没有服务操作，也不保证未来能安装到旧机器的历史 formula 版本；
要求精确复现时需另备对应 bottle 或版本化安装源。

### 6. 恢复后检查与客户端实测

保存新电脑的验收结果：

```bash
bash scripts/verify-setup.sh --json > local/verification.json
```

查看 `local/verification.json`：

- `scope` / `knowledge_mode`：本次验证范围与本机知识库模式；`knowledge-only` 不代表完整资产验收。
- `issues`：所选验证范围中还有哪些资产、命令或路径未齐全。
- `clients`：技能缺失、无效项、冲突项，以及 `pointer_ok`。
- `publication_scans`：本仓库和个人知识库的候选文件扫描结果。
- `runtime_verified`：客户端加载的人工确认记录，文件检查不会自动把它改成 `true`。

然后在每个启用的客户端各开一个新会话，检查：

1. 客户端是否加载了适配表中的全局或项目规则入口。
2. 让它按规则实际读取两套知识库的 `AGENTS.md`，报告读到的路径和一条规则。
3. 选择一个已分发、无外部写入操作的技能，检查客户端能否发现并读取它。

完成实测后再更新对应客户端的 `runtime_verified` 和 `evidence`，记录客户端版本与验证依据。

### 7. 失败后如何继续

| 现象 | 处理方式 |
|---|---|
| 缺少配置、规则或快照 | 补回旧电脑的私有恢复包，核对文件是否完整 |
| 知识库入口为空或路径不存在 | 修正路径，并同步旧电脑尚未提交的入口内容 |
| `Restore incomplete` / 资产为 `blocked` | 查看具体原因；CLI 缺依赖时可先用 `--skip-cli`，损坏技能则先修复来源和快照 |
| 目标文件与快照不同 | 比较并决定保留哪一版；脚本保留现有内容，不会替你覆盖 |
| Homebrew 或 npm 安装失败 | 查看 `local/logs/` 中保存的完整输出，解决包源、权限或依赖问题后重跑 |
| 安装后最终验收非零 | 读取 JSON 中的 `issues`，区分尚未恢复的资产与已经完成的阶段 |
| 文件检查通过但客户端未加载 | 检查客户端版本、规则入口、目录信任、导入设置，并重新开启会话 |

中途失败不会回滚已经完成的安装或文件写入。修复原因后可重跑，相同内容跳过，冲突内容保留。
以后移动本仓库时，需重装两个仓库的提交守卫，因为 hook 引用了脚本的实际路径。

## 提交前检查

扫描器读取 `local/leak-patterns.txt`：每行一条 Python 正则，忽略大小写，空行和 `#` 注释行跳过。
`templates/leak-patterns.example.txt` 只供复制，真实规则填入本机文件，不写回公开模板。

```bash
bash scripts/leak-guard.sh --staged       # 直接检查 Git index 的文件名与 blob
bash scripts/leak-guard.sh --candidates   # index + 工作区跟踪文件 + 未忽略的新文件
bash scripts/leak-guard.sh --all-tracked  # 仅跟踪文件的工作区版本，不代表待发布全量
```

规则缺失、空规则、非法正则、二进制、符号链接、子模块、非 UTF-8 或超出 64 MiB
检查上限的内容都会阻止放行。强制加入暂存区的 `local/` 也会被阻止。
输出仅包含文件名、来源和规则行号，不回显命中内容。

提交时扫描暂存区；已有 hook 会保留并串联执行，委托检查见[配置检查](#3-核对新电脑的配置)。
不带 `--agent` 的 bootstrap 会安装守卫，单独接入客户端不会安装。
Git clone 不携带 hooks，新机器需要重新安装。

## 本地验证

```bash
python3 -B -m unittest discover -s tests -v
```

使用合成数据与隔离 HOME，覆盖暂存内容、规则失败、未跟踪文件、大文件、
指针隐私、冲突保留、快照完整性、hook 串联、dry-run 和恢复失败传播。
