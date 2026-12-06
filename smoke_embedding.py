# 环境冒烟测试：验证 SiliconFlow Embedding API 能否调通
# 用法: NO_PROXY="*" .venv/Scripts/python.exe smoke_embedding.py
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI(
    api_key=os.getenv("SILICONFLOW_API_KEY"),
    base_url="https://api.siliconflow.cn/v1",
)

resp = client.embeddings.create(
    model="BAAI/bge-m3",
    input=["人均产出怎么计算", "人均计算口径"],
)

vec = resp.data[0].embedding
print(f"模型: BAAI/bge-m3")
print(f"向量维度: {len(vec)}")
print(f"前 5 个分量: {vec[:5]}")
print(f"消耗 tokens: {resp.usage.total_tokens}")
print("冒烟测试通过 ✅")
