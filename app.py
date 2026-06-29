import uuid

from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

import db
from detector import analyze_text
from labels import build_result

app = Flask(__name__)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

db.init_db()


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute;100 per day")
def submit():
    payload = request.get_json(silent=True) or {}
    text = (payload.get("text") or "").strip()
    creator_id = (payload.get("creator_id") or "").strip()

    if not text:
        return jsonify({"error": "text is required"}), 400
    if not creator_id:
        return jsonify({"error": "creator_id is required"}), 400

    content_id = str(uuid.uuid4())
    try:
        signals = analyze_text(text)
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    except Exception as exc:
        message = str(exc)
        if "invalid_api_key" in message or "Invalid API Key" in message:
            return jsonify(
                {
                    "error": "Invalid GROQ_API_KEY. Check your .env file at console.groq.com/keys"
                }
            ), 503
        return jsonify({"error": f"detection failed: {exc}"}), 502
    attribution, label = build_result(
        signals["confidence"],
        clamped=signals["clamped"],
    )

    timestamp = db.save_submission(
        content_id=content_id,
        creator_id=creator_id,
        text=text,
        attribution=attribution,
        confidence=signals["confidence"],
        llm_score=signals["llm_score"],
        stylo_score=signals["stylo_score"],
        clamped=signals["clamped"],
        label=label,
    )

    return jsonify(
        {
            "content_id": content_id,
            "creator_id": creator_id,
            "timestamp": timestamp,
            "attribution": attribution,
            "confidence": signals["confidence"],
            "llm_score": signals["llm_score"],
            "stylo_score": signals["stylo_score"],
            "clamped": signals["clamped"],
            "label": label,
            "status": "classified",
        }
    )


@app.route("/appeal", methods=["POST"])
def appeal():
    payload = request.get_json(silent=True) or {}
    content_id = (payload.get("content_id") or "").strip()
    creator_reasoning = (
        payload.get("creator_reasoning") or payload.get("reason") or ""
    ).strip()

    if not content_id:
        return jsonify({"error": "content_id is required"}), 400
    if not creator_reasoning:
        return jsonify({"error": "creator_reasoning is required"}), 400

    submission = db.get_submission(content_id)
    if submission is None:
        return jsonify({"error": "content_id not found"}), 404
    if submission["status"] == "under_review":
        return jsonify({"error": "appeal already submitted for this content"}), 400

    db.update_appeal(content_id, creator_reasoning)

    return jsonify(
        {
            "content_id": content_id,
            "status": "under_review",
            "message": "Appeal received. Your content is now under review.",
            "appeal_reasoning": creator_reasoning,
        }
    )


@app.route("/log", methods=["GET"])
def log():
    entries = db.get_log_entries()
    return jsonify({"entries": entries})


@app.route("/", methods=["GET"])
def index():
    return jsonify(
        {
            "service": "Provenance Guard",
            "endpoints": {
                "POST /submit": "Submit text for attribution analysis",
                "POST /appeal": "Contest a classification",
                "GET /log": "View audit log entries",
                "GET /health": "Health check",
            },
        }
    )


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
