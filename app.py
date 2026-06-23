"""
飞书 × AI 机器人 - 支持 OpenAI 兼容格式（DeepSeek / API2D / OneAPI 等）
"""

import json
import os
import requests
from flask import Flask, request, jsonify

# ====== 环境变量配置 ======
FEISHU_APP_ID = os.environ.get("FEISHU_APP_ID", "")
FEISHU_APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "")
AI_API_KEY = os.environ.get("AI_API_KEY", "")         # DeepSeek / OpenAI Key
AI_API_BASE = os.environ.get("AI_API_BASE", "https://api.deepseek.com")  # API 地址
AI_MODEL = os.environ.get("AI_MODEL", "deepseek-chat") # 模型名
PORT = int(os.environ.get("PORT", 5000))
# ==========================

app = Flask(__name__)
session_history = {}


def get_tenant_token():
    """获取飞书 tenant_access_token"""
    resp = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": FEISHU_APP_ID, "app_secret": FEISHU_APP_SECRET},
    )
    data = resp.json()
    if data.get("code") != 0:
        raise Exception(f"飞书 token 获取失败: {data}")
    return data["tenant_access_token"]


def reply_message(open_id, text):
    """回复飞书用户（支持长文本分段）"""
    token = get_tenant_token()
    chunks = [text[i:i+1900] for i in range(0, len(text), 1900)]
    for chunk in chunks:
        requests.post(
            "https://open.feishu.cn/open-apis/im/v1/messages",
            params={"receive_id_type": "open_id"},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "receive_id": open_id,
                "msg_type": "text",
                "content": json.dumps({"text": chunk}),
            }
        )


def call_ai(messages):
    """
    调用 OpenAI 兼容 API（支持 DeepSeek / API2D / OneAPI 等）
    只需要改 AI_API_BASE 和 AI_MODEL 即可切换模型
    """
    url = f"{AI_API_BASE.rstrip('/')}/v1/chat/completions"
    
    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {AI_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": AI_MODEL,
            "messages": messages,
            "max_tokens": 4096,
            "temperature": 0.7,
        },
        timeout=120,
    )
    data = resp.json()
    if resp.status_code != 200:
        raise Exception(f"API 错误 ({resp.status_code}): {data}")
    
    return data["choices"][0]["message"]["content"]


@app.route("/webhook", methods=["POST"])
def webhook():
    """飞书事件回调"""
    data = request.json

    # URL 验证
    if data.get("type") == "url_verification":
        return jsonify({"challenge": data["challenge"]})

    # 消息事件
    if data.get("type") == "event_callback":
        event = data.get("event", {})
        if event.get("type") == "im.message.receive_v1":
            message = event.get("message", {})
            sender = event.get("sender", {})

            if message.get("message_type") != "text":
                return jsonify({"code": 0})

            content = json.loads(message.get("content", "{}"))
            user_text = content.get("text", "").strip()
            open_id = sender.get("sender_id", {}).get("open_id", "")

            if not user_text or not open_id:
                return jsonify({"code": 0})

            # 对话历史
            history = session_history.get(open_id, [])
            history.append({"role": "user", "content": user_text})
            context = history[-30:]

            try:
                reply = call_ai(context)
            except Exception as e:
                reply = f"⚠️ 出错了: {str(e)}"

            history.append({"role": "assistant", "content": reply})
            session_history[open_id] = history[-30:]

            reply_message(open_id, reply)

    return jsonify({"code": 0})


@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "api_base": AI_API_BASE,
        "model": AI_MODEL,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=False)
