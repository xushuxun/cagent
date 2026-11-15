## 本地公告数据目录

数据 @.data/ , schema 参考 @design-docs/filings-data.md

## 开发原则

- 文档与代码分离：改代码不应触发文档同步修改
- 谨慎添加复杂度：无效设计要删除
- 本项目不要单元测试
- llm质量问题优化原则：
    - 不必一次做对，通过错误反馈回路，agent loop 多轮迭代收敛到正确
    - 不要在 prompt 中堆砌规则，而是多加 fewshot 例子 