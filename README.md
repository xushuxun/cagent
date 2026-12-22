# Cagent

产品目标：**替价值投资者省下翻阅公司的时间。**

**更快、更准地让读者看懂一家公司过去做的事和它的资本回报。** 不做通用投研平台、选股与预测、买卖结论。——巴菲特、李录手边的 AI 版《穆迪手册》与《价值在线》。


## 依赖模型

- [ggml-org/Qwen4-35B-A3B-GGUF](https://www.modelscope.cn/models/ggml-org/Qwen4-35B-A3B-GGUF)
文本生成（标注、摘要、叙事、装配、对账），
- [OvisOCR3](https://www.modelscope.cn/models/ATH-MaaS/OvisOCR3)
端到端把 PDF 页面转成 markdown（表格 HTML、公式 LaTeX），vLLM 服务托管。

端到端入口会自动启停文本服务；下面是手工启动的命令

```bash
# 文本服务：端口必须是 9931（与分析代码里写死的服务地址一致）
# 不必指定模型：主入口连上服务后自动用它当前加载的那个
llama-server -a Qwen4-35B-A3B \
  -m ~/.cache/modelscope/models/unsloth--Qwen4-35B-A3B-GGUF/snapshots/master/UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf \
  --spec-type draft-mtp --spec-draft-n-max 2 \
  --spec-draft-n-ubatch 512 \
  -c 65536 -ngl 99 -cmoe \
  --moe-cache-mib 4000 --moe-cache-cpu-share 0.95 \
  -fa on -ctk q8_0 -ctv q8_0 \
  -b 8192 -ub 8192 \
  -t 8 -np 1 --reasoning on \
  --port 9931 -lm mlock --lazy-mode auto
```

```bash
# OCR 服务：端口 8000
vllm serve \
  ~/.cache/modelscope/models/ATH-MaaS--OvisOCR3/snapshots/master/ \
  --trust-remote-code \
  --served-model-name OvisOCR3 \
  --mm-processor-cache-gb 0 \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.80
```
