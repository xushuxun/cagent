## 本地公告数据目录

数据 @.data/ , schema 参考 @design-docs/filings-data.md

## 开发原则

- 文档与代码分离：改代码不应触发文档同步修改
- 谨慎添加复杂度：无效设计要删除
- 本项目不要单元测试


## AI使用原则 

- 禁止使用任何人工文本规则匹配和正则匹配
- llm 性能优化： prefill 比 decode 快 2 个数量级，尽量用 prefill，而不是 decode；禁止让llm抄写和转录原文，需要记笔记时用索引
- 不要在 prompt 中堆砌任何规则，而是用 fewshot 例子引导 