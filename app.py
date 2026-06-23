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
CALLBACK_URL = os.environ.get("CALLBACK_URL", "https://overflowing-tenderness-production-45e9.up.railway.app/webhook")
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


# ========== OAuth 回调（用于获取 user token）==========
@app.route("/oauth/callback", methods=["GET"])
def oauth_callback():
    """接收飞书 OAuth 授权回调"""
    code = request.args.get("code")
    if not code:
        return "缺少 code 参数", 400
    
    # 用 code 换 user_access_token
    resp = requests.post(
        "https://open.feishu.cn/open-apis/authen/v1/access_token",
        json={
            "grant_type": "authorization_code",
            "code": code,
            "app_id": FEISHU_APP_ID,
            "app_secret": FEISHU_APP_SECRET,
        },
        timeout=10
    )
    data = resp.json()
    print(f"[OAuth] 获取 token: {data.get('code')}", flush=True)
    
    if data.get("code") == 0:
        user_token = data["data"]["access_token"]
        # 用 user token 改回调方式
        r = requests.patch(
            "https://open.feishu.cn/open-apis/application/v6/applications/" + FEISHU_APP_ID,
            headers={"Authorization": f"Bearer {user_token}", "Content-Type": "application/json"},
            params={"lang": "zh_cn"},
            json={
                "callback_info": {
                    "callback_url": CALLBACK_URL,
                    "callback_type": "webhook"
                }
            },
            timeout=10
        )
        result = r.json()
        print(f"[OAuth] 修改回调结果: {result}", flush=True)
        if result.get("code") == 0:
            return "✅ 配置成功！机器人已切换为 HTTP 回调模式，可以回去发消息测试了！"
        else:
            return f"❌ 修改回调失败: {result.get('msg', '')}", 400
    else:
        return f"❌ 获取 token 失败: {data.get('msg', '')}", 400


@app.route("/oauth/start", methods=["GET"])
def oauth_start():
    """跳转到飞书 OAuth 授权页"""
    redirect_uri = CALLBACK_URL.rstrip('/') + "/oauth/callback"
    url = (
        f"https://open.feishu.cn/open-apis/authen/v1/index"
        f"?app_id={FEISHU_APP_ID}"
        f"&redirect_uri={redirect_uri}"
        f"&scope=admin:app.category:update"
    )
    return f"<a href='{url}'>点击这里授权</a>"
# ==================================================
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=False)
