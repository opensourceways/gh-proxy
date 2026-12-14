# 参考资料

本目录只放 `doc/formal_verification_design.md` 标「文章」的那一份依据。

| 文件 | 内容 | 用在哪一步 | 原文 | 许可 |
|---|---|---|---|---|
| `formal-verification-getting-started.md` | 《Formal Verification for the Rest of Us: Getting Started with Coding Agents》中译全文副本：五步循环、有界模型、验证与测试分工、人与 agent 分工、生成与审查分离 | 形式化验证设计的依据 | https://waterpine.github.io/blogs/formal/ （英文原文：Song Bian、Ligeng Zhu，2026-12-06） | 原文未声明许可 |

## 许可与风险（2026-12-14 决定）

原文与中译都没有声明许可，按默认版权保留所有权利。本仓库是**公开**仓库，保留全文副本属于
未授权再分发，maintainer 已知并决定承担以下风险：

1. DMCA 下架通知：通知会被 GitHub 公开，文件被删；若通知声称整个仓库侵权，仓库可能被禁用
   （[GitHub DMCA 下架政策](https://docs.github.com/zh/site-policy/content-removal-policies/dmca-takedown-policy)）。
2. 合规审计缺陷：公开仓库里的未授权第三方全文，会被内部或下游审计点出。

不作为风险估计的：刑事责任、账号封禁、作者起诉——没有依据。

要消除风险只有两条路：向作者/译者取得授权，或删掉副本只保留链接加一两句引文。

## 没有搬过来的四份

`git-cache-http-server/doc/reference/` 里还有四份资料，本仓库**没有**复制，因为
`doc/meta_test.md` 没有引用它们：

| 文件 | 原文 |
|---|---|
| `google-testing-blog-2013-test-behavior-not-implementation.md` | https://testing.googleblog.com/2013/08/testing-on-toilet-test-behavior-not-implementation.html |
| `petrovic-2021-practical-mutation-testing-at-scale.md` / `.pdf` | https://arxiv.org/abs/2102.11378 |
| `ssw-rule-do-you-write-unit-tests-to-confirm-bugfixes.md` | https://github.com/sswconsulting/ssw.rules.content |
| `istqb-ctfl-4.2-black-box-test-techniques.md` | https://astqb.org/4-2-black-box-test-techniques/ |

需要时按上表 URL 取，不在本仓库存副本。
