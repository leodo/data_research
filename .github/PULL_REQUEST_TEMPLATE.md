# 变更说明

## 改动范围
- [ ] 数据/构建链
- [ ] 前端/页面
- [ ] 测试/CI
- [ ] 文档

## 必跑门禁（零网络）
- [ ] `python -m tests.governance_gate`
- [ ] `python -m tests.verify_repair`
- [ ] `python -m tests.products_check --fixtures`
- [ ] `python -m tests.frontend_check` + `python tools/check_web.py`
- [ ] `python -m workbench.verify --no-network`（有本地 data 时）
- [ ] `python -m tests.smoke`（有本地 data 时）

## 数据与回滚
- [ ] 未手写/手改任何数据数值；产物均由构建链生成
- [ ] 附 `tools/diff_products.py` 或测试的 before/after 证据
- [ ] 涉及发布：已更新 `CHANGELOG.md`，批次 tag 已打
- [ ] 回滚方式已写明（revert / 快照恢复 / 开关）

## 审查
- [ ] 已交独立 reviewer，结论与阻塞项写在 `docs/remediation/CHECKLIST_P2.md`
