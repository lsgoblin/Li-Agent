# 2026-12-14 输入 Token 估算基线

[Issue #11](https://github.com/lsgoblin/Li-Agent/issues/11) 的 11.1 已建立[固定样本、历史误差和压力对照](../reports/20261214-token-baseline/README.md)。本步不改 CompactPolicy、预算或配置。20 次真实文本校准请求全部正常结束。图片、压力视图与独立验收集均未发送。

基准、上下文、裁剪、摘要、百万预算和诊断定向测试共 92 项通过，排除 3 项独立 live 测试。使用原历史 CSV 和只含四列的脱敏副本运行，离线结果一致。11.1 已随 #11 通过用户审核。后续实现见[校准记录](log-20261214-token-calibration.md)，FIX-006 保持已知限制。
