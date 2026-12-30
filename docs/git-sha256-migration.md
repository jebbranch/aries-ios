# 本地 Git SHA-256 迁移

用户授权 push 并要求将本地仓库同步迁为 SHA-256。原本地仓库采用 SHA-1，远端 `origin` 采用 SHA-256，直接 fetch/push 发生对象格式不兼容。本轮已完成迁移并以普通 fast-forward push 同步原有成果，没有 force push。

## 迁移结果

- 原 SHA-1 HEAD：`442cd400cb5ed69d51257e17c4dc646a70a64a57`。
- 保留远端历史及 LICENSE 后的 SHA-256 主线对应提交：`24431676d27015fa1f5f83f625818f17ff5aca66af9c9b238bf0fe0bb8250834`。
- push 前远端 main：`b10670b20deef2ae7d48db85262d5e83a79b3d61c3b63a9dd43a6afef5d366c6`。本地重放的 63 个提交在其后，push 已成功，随后 `ls-remote` 确认远端 main 为上述 `24431676…`。
- 新 main 的原有 53 个已跟踪文件内容和模式与旧 HEAD 完全相同；仅保留远端新增的 LICENSE。切换前后另核对 71 个现有工作文件的内容、模式及符号链接，全部保持一致，未提交修复及用户未跟踪资料未被覆盖。
- `git rev-parse --show-object-format` 返回 `sha256`；新仓库自包含，`git fsck --full` 通过，无 alternates 或外部对象依赖。

## 完整旧历史与恢复材料

旧 `.git` 完整备份到本机 gitignored `out/push-interop/original-sha1.git`，包含原 refs、reflog、index 和 config。未将该目录、固件或用户资料加入提交。

SHA-256 仓库另保留 `refs/archive/local-sha1/main` 和 `refs/archive/local-sha1/reflog-e3f97d79`，覆盖旧 refs/reflog 的全部 74 个唯一提交。逐提交核对父图、author/committer、时间戳、message、tree 路径/模式/类型/内容，均与原始历史相同。归档 ref 留在本地。

旧到新 ID 映射保存在本机 `.git/commit-map-sha1-to-sha256.tsv`，并在 `out/push-interop/commit-map-sha1-to-sha256-full.tsv` 留有副本：

| 列 | 含义 |
|---|---|
| `sha1` | 旧对象 ID，历史文档的短 SHA 可在此查找 |
| `preferred_sha256` | 日常使用的对应 SHA-256 提交 |
| `exact_archive_sha256` | 精确保留旧历史的归档提交 |
| `main_corresponding_sha256` | 保留远端 LICENSE 后的主线对应提交，部分早期历史无此对应 |
| `mapping_kind` | 主线重放、内容基线或仅归档等映射类型 |

旧文档中的 SHA-1 是当时的历史标识，不批量改写为新 ID。新操作使用 SHA-256 提交，不能假设 Git 对象 ID 固定为 40 位。迁移验证摘要位于本机 `out/push-interop/local-sha256-preparation-audit.json` 和 `out/push-interop/switch-completed-audit.json`。
