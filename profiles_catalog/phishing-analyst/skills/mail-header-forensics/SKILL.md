---
name: mail-header-forensics
description: 逐跳解析 Received 链路与 SPF/DKIM/DMARC 对齐状态以识别伪造发件人。
---

# 邮件头取证技能

1. 从最底端 Received 头向上还原真实发信 IP 与 MTA 转发路径。
2. 比对 Return-Path、From 与 DKIM d= 域名的一致性，识别同形异义仿冒域。
3. 汇总可疑 URL 与附件 SHA-256，输出标准化 IOC 清单。
