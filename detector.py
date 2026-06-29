import json
import os
import re

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

GROQ_MODEL = "llama-3.3-70b-versatile"
DELTA_CLAMP_THRESHOLD = 0.45

LLM_PROMPT = """You are an expert at distinguishing human-written text from AI-generated text.

Analyze the following text and estimate the probability that it was written by an AI language model rather than a human.

Consider: repetitive phrasing, overly balanced structure, generic transitions ("Furthermore", "It is important to note"), uniform sentence rhythm, and lack of personal idiosyncrasy.

Respond with ONLY a JSON object in this exact format:
{{"ai_probability": 0.75}}

The ai_probability must be a float between 0.0 (clearly human) and 1.0 (clearly AI).

Text to analyze:
---
{text}
---"""


def _extract_words(text):
    return re.findall(r"\b[\w']+\b", text.lower())


def _split_sentences(text):
    parts = re.split(r"[.!?]+", text)
    return [part.strip() for part in parts if part.strip()]


def compute_type_token_ratio(text):
    words = _extract_words(text)
    if len(words) < 2:
        return 0.5
    return len(set(words)) / len(words)


def compute_sentence_length_variance(text):
    sentences = _split_sentences(text)
    lengths = [len(_extract_words(sentence)) for sentence in sentences]
    lengths = [length for length in lengths if length > 0]
    if len(lengths) < 2:
        return 0.0
    mean = sum(lengths) / len(lengths)
    variance = sum((length - mean) ** 2 for length in lengths) / len(lengths)
    return variance ** 0.5


def _ttr_to_ai_score(ttr):
    """AI text often sits in a predictable mid-range TTR band."""
    ideal_ai_ttr = 0.62
    distance = abs(ttr - ideal_ai_ttr)
    score = max(0.0, 1.0 - (distance / 0.35))
    return min(1.0, score)


def _variance_to_ai_score(std_dev):
    """Low sentence-length variance suggests uniform AI output."""
    if std_dev <= 2.0:
        return 0.90
    if std_dev >= 14.0:
        return 0.10
    return 0.90 - ((std_dev - 2.0) * (0.80 / 12.0))


def stylometric_score(text):
    ttr = compute_type_token_ratio(text)
    variance = compute_sentence_length_variance(text)
    ttr_score = _ttr_to_ai_score(ttr)
    variance_score = _variance_to_ai_score(variance)
    return (ttr_score + variance_score) / 2


def _parse_llm_response(content):
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
    data = json.loads(content)
    score = float(data["ai_probability"])
    return max(0.0, min(1.0, score))


def llm_score(text):
    api_key = (os.getenv("GROQ_API_KEY") or "").strip().strip('"').strip("'")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set in the environment")

    client = Groq(api_key=api_key)
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {
                "role": "user",
                "content": LLM_PROMPT.format(text=text[:8000]),
            }
        ],
        temperature=0.1,
        max_tokens=50,
    )
    return _parse_llm_response(response.choices[0].message.content)


def get_final_score(groq_score, stylo_score):
    base = (groq_score + stylo_score) / 2
    diff = abs(groq_score - stylo_score)
    if diff >= DELTA_CLAMP_THRESHOLD:
        return 0.50, True
    return round(base, 4), False


def analyze_text(text):
    groq = llm_score(text)
    stylo = round(stylometric_score(text), 4)
    confidence, clamped = get_final_score(groq, stylo)
    return {
        "llm_score": round(groq, 4),
        "stylo_score": stylo,
        "confidence": confidence,
        "clamped": clamped,
    }
