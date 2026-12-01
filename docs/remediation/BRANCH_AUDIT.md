# 分支与发布审计（R8-04）

日期：2026-12-01  
分支：`remediation/2026-12-p2`

## 已合并分支（`git branch --merged`）

| 分支 | 处理 | 说明 |
|---|---|---|
| `main` | 保留 | 主干 |
| `refactor/structure` | 保留/待归档 | 已合并；当前仍有本地分支，未删除 |
| `remediation/2026-12` | 保留/待归档 | 已合并；P1 整改历史分支 |
| `remediation/2026-12-p2` | 当前工作分支 | 未 push |

## 批次 tag

`p2-baseline-2026-11-30`、`p2-R0-done`、`p2-R1-done`、`p2-R2-done`、`p2-R3-done`、
`p2-R4-done`、`p2-R5-done`、`p2-R6-done`、`p2-R7-03-done`、`p2-R7-04-done`、
`p2-R7-06-done`、`p2-R8-02-done`。

## 未完成导致的保留

R7-01/02/05、R8-01/03/04 未完成，因此 R7/R8 批次 tag 尚未打；分支暂不归档，
避免把未完成整改埋进历史。完成后再补 `p2-R7-done`、`p2-R8-done` 并归档旧分支。

## 回滚

- 代码回滚：`git revert <commit>` 或切回 `p2-baseline-2026-11-30`。
- 产品回滚：`data/_snapshots/R1_02_after/canonical/*` 快照 + `tools/diff_products.py`。
- 前端回滚：`?legacy=1`/`?split=0` 切回完整 `mood_data.js`/`option_chain.js`。
