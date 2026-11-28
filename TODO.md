# AnkiLoom 后续迭代待办清单（TODO）

> 已完成的历史版本演进（V1.0–V1.6）已归档至 [CHANGELOG.md](CHANGELOG.md)。本文件仅保留待探索与未完成项。

---

## 中长期探索（V2 方向预留）

1. **非语言领域制卡扩展（`CardProposal.domain = "general"`）**
   - 复用现有单屏审卡工作台与 Anki 输出管线，挂载 Markdown / 网页剪藏 / PDF 笔记的 LLM 拆卡插件。
2. **MCP Server 封装**
   - 将进料投递、词典查词与队列状态查询封装为标准 MCP Server，便于 AI 助手在阅读/学习对话中直接协作制卡。
3. **多设备协同与导出体验细节**
   - 评估在 `.apkg` 导出历史中增加按批次筛选与手动删除过期包能力。
