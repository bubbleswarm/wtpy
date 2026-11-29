# sudo 凭证障碍记录 — 2026-11-29

用户授权："使用 Tabby 已有密码凭证，在 sudo 提示时输入"。按要求先确认**是否存在安全的凭证输入机制**，结论如下。

## 1. Tabby MCP 工具面（36 个工具，只读枚举 schema）

| 工具 | 参数 | 是否可用于 sudo 口令 |
| --- | --- | --- |
| `exec_command` | command/sessionId/timeout… | 不能注入口令 |
| `send_input` | input/sessionId… | 需要**我先持有明文**才能发送 → 违反"不打印/不回显/不落地" |
| `submit_keyboard_interactive_response` | response/responses… | 面向 SSH keyboard-interactive/MFA，同样要求我提供明文 |
| `list_profiles` / `open_profile` / `quick_connect` / `reconnect_session` | profileId/sessionId… | 只能建连，不能代填 sudo 口令 |

→ **不存在"由 Tabby 代为注入已保存凭证到 sudo 提示"的接口**。任何可行路径都必须让明文进入我的程序/工具调用，
而工具调用内容会留在会话与日志中，直接违反本次秘密处理约束，故不采用。

## 2. Tabby ryzen profile 的认证方式（只输出字段名与布尔，不输出任何值）

```
profiles_count=4
profile=ryzen type=ssh option_keys=algorithms,host,input,privateKeys,user
password_field_present=False
auth=key-based? privateKeys=none   # 列表为空
input_field_nonempty=False
jump_host=False
```

解释：`config.yaml` 里 ryzen profile **没有 password 字段**，也没有可用的 privateKeys 条目；`input` 为空。
说明 Tabby 把该连接的凭据放在**受保护存储**（新版 Tabby 用系统级加密保存 secrets），并不在可读配置里。
我没有、也不会去解密或提取该存储：那会把被保护的口令以明文形式物化到进程/输出中。

## 3. 因此的准确障碍

> 无法在不物化明文的前提下取得 `ubuntu` 的 sudo 口令；Tabby 侧也没有"代填 sudo 口令"的机制。

已按约束**未执行** `sudo -v`、`sudo usermod`，也未尝试任何口令猜测；B1 状态未变（`/etc/group` docker 组仍无成员）。

## 4. 可解除的三条路径（任选其一，均无需向我暴露口令）

1. **用户手动在 ryzen 的 Tabby 终端里执行一次**（最快）：
   `sudo usermod -aG docker ubuntu`（会提示输入口令，由用户本人输入）
   之后我执行 `open_profile` 新建会话 → `id -nG` 应含 docker → 直接进入 run_all 全链路。
2. 用户在 Tabby 的 ryzen 标签页里由本人输入口令完成一次 `sudo -v`（sudo 时间戳保留 15 分钟），
   并在完成后告知我；我在该会话内立即执行 `sudo -n usermod -aG docker ubuntu`（不再提示口令）。
3. 增加一条**仅针对该命令**的免密规则（用户自行编辑 sudoers），例如：
   `ubuntu ALL=(root) NOPASSWD: /usr/sbin/usermod -aG docker ubuntu`
   我随后执行 `sudo -n usermod -aG docker ubuntu`。
