---
name: waf-rule-tuning-advisor
description: 分析 WAF 拦截样本并输出最小粒度白名单/例外策略建议。
---

# WAF 规则调优建议技能

1. 核对触发规则 ID、请求路径、HTTP Method 及触发参数位置。
2. 验证业务请求合法性，排除真实 SQLi/XSS/SSRF 载荷伪装。
3. 输出精确到 Host + URI + Parameter 的最小例外规则，禁止建议全局关闭规则组。
