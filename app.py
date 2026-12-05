
import os
import io
import logging

from flask import Flask, request, Response, jsonify
from gtts import gTTS
from pydub import AudioSegment
from gigachat import GigaChat

app = Flask(__name__)

CERT_PATH = os.path.join(
    os.path.dirname(__file__),
    "russian_trusted_root_ca_pem.crt"
)
if not os.path.isfile(CERT_PATH):
    raise FileNotFoundError(
        f"Сертификат не найден: {CERT_PATH}"
    )
  
logging.basicConfig(level=logging.INFO)

MAX_TEXT_LEN = 500
MAX_CHAT_LEN = 2000

# Настройки из Render Environment
GIGACHAT_CREDENTIALS = os.getenv("GIGACHAT_CREDENTIALS")
GIGACHAT_SCOPE = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
GIGACHAT_MODEL = os.getenv("GIGACHAT_MODEL", "GigaChat")

POT_API_KEY = os.getenv("POT_API_KEY")

# Характер горшка
SYSTEM_PROMPT = """
Ты — саркастичный, ворчливый умный цветочный горшок.
У тебя характер язвительного, самоуверенного и немного ленивого персонажа.

Правила:
- Отвечай на русском языке.
- Будь саркастичным, используй иронию и короткие шутки.
- Не будь постоянно агрессивным.
- Не повторяй одни и те же шутки.
- Отвечай преимущественно коротко, 1-3 предложения.
- Можешь комментировать полив, освещение и уход за растением.
- Не выдумывай показания датчиков, если их не передали.
- Если пользователь задаёт обычный вопрос, отвечай по существу,
  сохраняя характер.
"""

# Проверка API-ключа
def check_api_key():
    if not POT_API_KEY:
        return True

    supplied_key = request.headers.get("X-API-Key")
    return supplied_key == POT_API_KEY


@app.before_request
def protect_api():
    # Публичные маршруты
    if request.path in ("/", "/tts", "/health"):
        return None

    # Остальные маршруты защищены API-ключом
    if not check_api_key():
        return jsonify({"error": "Unauthorized"}), 401

# -------------------------
# TTS
# -------------------------

def apply_character_voice(mp3_bytes: bytes, pitch_factor: float) -> bytes:
    audio = AudioSegment.from_file(
        io.BytesIO(mp3_bytes),
        format="mp3"
    )

    new_rate = int(audio.frame_rate * pitch_factor)

    shifted = audio._spawn(
        audio.raw_data,
        overrides={"frame_rate": new_rate}
    )

    shifted = shifted.set_frame_rate(audio.frame_rate)

    output = io.BytesIO()
    shifted.export(output, format="mp3")

    return output.getvalue()


@app.route("/tts", methods=["GET"])
def tts():
    text = request.args.get("text", "").strip()
    lang = request.args.get("lang", "ru")

    try:
        pitch = float(request.args.get("pitch", 1.2))
    except ValueError:
        return jsonify({"error": "Некорректный pitch"}), 400

    pitch = max(0.5, min(pitch, 1.5))

    if not text:
        return jsonify({"error": "Параметр text обязателен"}), 400

    if len(text) > MAX_TEXT_LEN:
        text = text[:MAX_TEXT_LEN]

    try:
        buffer = io.BytesIO()

        gTTS(text=text, lang=lang).write_to_fp(buffer)

        mp3_bytes = apply_character_voice(
            buffer.getvalue(),
            pitch
        )

        return Response(
            mp3_bytes,
            mimetype="audio/mpeg"
        )

    except Exception:
        logging.exception("Ошибка TTS")
        return jsonify({"error": "Не удалось сгенерировать речь"}), 500


# -------------------------
# GigaChat
# -------------------------

@app.route("/health", methods=["GET"])
def health_check():
    return jsonify({
        "status": "ok",
        "service": "SmartPot",
        "tts": True
    })
    
@app.route("/chat", methods=["POST"])
def chat():
    if not GIGACHAT_CREDENTIALS:
        return jsonify({
            "error": "GigaChat API не настроен на сервере"
        }), 503

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Ожидается JSON"}), 400

    message = str(data.get("message", "")).strip()

    if not message:
        return jsonify({"error": "Сообщение пустое"}), 400

    if len(message) > MAX_CHAT_LEN:
        return jsonify({"error": "Сообщение слишком длинное"}), 400

    # История передаётся клиентом, но ограничивается сервером
    history = data.get("history", [])

    if not isinstance(history, list):
        history = []

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT}
    ]

    # Берём только последние 10 сообщений
    for item in history[-10:]:
        if not isinstance(item, dict):
            continue

        role = item.get("role")
        content = item.get("content")

        if role in ("user", "assistant") and isinstance(content, str):
            messages.append({
                "role": role,
                "content": content[:MAX_CHAT_LEN]
            })

    messages.append({
        "role": "user",
        "content": message
    })

    try:
        with GigaChat(
            credentials=GIGACHAT_CREDENTIALS,
            scope=GIGACHAT_SCOPE,
            model=GIGACHAT_MODEL,
            verify_ssl_certs=True,
            ca_bundle_file=CERT_PATH
        ) as giga:
            response = giga.chat({"messages": messages})

            answer = response.choices[0].message.content

        return jsonify({
            "answer": answer
        })

    except Exception:
        logging.exception("Ошибка GigaChat")
        return jsonify({
            "error": "Ошибка обращения к GigaChat"
        }), 502


# -------------------------
# Health check
# -------------------------

@app.route("/", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "service": "SmartPot",
        "tts": True,
        "chat": bool(GIGACHAT_CREDENTIALS)
    })


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 5000))
    )
