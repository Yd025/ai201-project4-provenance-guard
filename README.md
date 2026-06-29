# Provenance Guard

Backend API for a creative sharing platform. You submit a piece of text, the system runs it through two detection signals, returns a confidence score and a plain-language label, and gives creators a way to appeal if they think we got it wrong.

## Quick Start

```bash
python -m venv .venv
source .venv/bin/activate          # Mac/Linux
pip install -r requirements.txt
```

Add a `.env` file in the repo root (do not commit it):

```
GROQ_API_KEY=your_key_here
```

Start the server:

```bash
python app.py
```

Runs at `http://localhost:5000`.

| Method | Path | What it does |
|--------|------|--------------|
| `POST` | `/submit` | Submit text for attribution analysis |
| `POST` | `/appeal` | Contest a classification |
| `GET` | `/log` | View recent audit log entries |
| `GET` | `/health` | Health check |

---

## Architecture Overview

This was the flow I had in mind before writing any code, and it mostly stayed the same through implementation.

A creator hits `POST /submit` with `text` and `creator_id`. Flask validates the payload and checks the rate limiter first. If that passes, the raw text goes down two parallel tracks:

1. **Groq** (`llama-3.3-70b-versatile`) reads the text and returns an `llm_score` from 0.0 to 1.0.
2. **Stylometric heuristics** (pure Python) compute a `stylo_score` on the same scale, based on vocabulary diversity and sentence length variance.

Both scores feed into a scoring step that averages them. If the two signals disagree by 0.45 or more, the score gets clamped to 0.50 instead of picking a side. That clamp was a deliberate choice (more on that below). The final confidence maps to one of three label strings, everything gets written to SQLite, and the JSON response goes back with the `content_id`, scores, attribution, and label text.

If someone contests the result later, `POST /appeal` looks up the `content_id`, flips the status to `under_review`, saves their reasoning, and the updated row shows up in `GET /log` next to the original classification.

The full diagram lives in `planning.md`.

---

## Detection Signals

I wanted two signals that actually measure different things, not two versions of the same guess.

### Signal 1: LLM Assessment (Groq)

**What it measures:** How the text reads. Things like generic AI transitions ("Furthermore", "It is important to note"), overly balanced structure, and a lack of personal voice or rough edges.

**Why I picked it:** An LLM is weirdly good at spotting LLM writing patterns holistically. Some of that is hard to catch with math alone.

**What it misses:** Experimental or slang-heavy writing on purpose. Human text that went through Google Translate can also trip it up.

### Signal 2: Stylometric Heuristics (Pure Python)

**What it measures:** The physical shape of the writing, not the meaning. Two metrics averaged together:

1. **Type-Token Ratio (TTR):** unique words divided by total words. AI text often lands in a predictable middle band. Human writers tend to spike high (rich vocabulary) or drop low (repetition).
2. **Sentence Length Variance:** standard deviation of words per sentence. AI tends toward uniform 18-to-22 word sentences. Humans mix a 4-word line with a 45-word run-on.

**Why I picked it:** It is structural, not semantic. That independence is the whole point of pairing it with Groq.

**What it misses:** Minimalist writers (think Hemingway) and technical docs with uniform bullet structure. Both can look "too consistent" to the math even when a human wrote them.

---

## Confidence Scoring

Both signals return a float from 0.0 (likely human) to 1.0 (likely AI).

### How I combine them

```
base = (llm_score + stylo_score) / 2
diff = |llm_score - stylo_score|

if diff >= 0.45:
    confidence = 0.50, clamped = true
else:
    confidence = base, clamped = false
```

The 0.45 delta clamp is probably the most important design decision in the project. On a writing platform, calling someone's work AI-generated when it is not feels worse than the reverse. When one signal says "definitely AI" and the other says "definitely human," I did not want the system to pick a winner. It fails open to uncertain instead.

### Thresholds

| Confidence range | Attribution | Label variant |
|------------------|-------------|---------------|
| 0.00 to 0.35 | `likely_human` | High-confidence human |
| 0.36 to 0.64 (or clamped) | `uncertain` | Uncertain |
| 0.65 to 1.00 | `likely_ai` | High-confidence AI |

A 0.51 and a 0.95 should not read the same to a user. The former stays in the uncertain bucket. The latter crosses into likely AI. That gap is intentional.

### How I tested it

I ran four inputs from the project spec: clearly AI, clearly human, formal human (borderline), and lightly edited AI (borderline). Stylometric scores alone looked like this:

| Input | Stylo score | What I expected |
|-------|-------------|-----------------|
| Clearly AI (formal transitions) | ~0.46 | High combined score |
| Clearly human (casual ramen review) | ~0.31 | Low combined score |
| Formal human (economics paragraph) | ~0.49 | Mid-range, maybe clamped |
| Lightly edited AI (remote work) | ~0.46 | Mid-range, often uncertain |

The casual human text scored lowest on stylometrics, which matched my intuition. The formal human paragraph scored higher than I expected on structure alone, which is exactly the kind of case where Groq and the math might disagree and trigger the clamp.

### Two example submissions

These are from my live test runs:

**High-confidence AI** (formal AI-style paragraph):

```json
{
  "attribution": "likely_ai",
  "confidence": 0.6543,
  "llm_score": 0.85,
  "stylo_score": 0.4587,
  "label": "AI generation markers detected. If you wrote this yourself, you can contest this classification."
}
```

**Lower-confidence human** (casual personal writing):

```json
{
  "attribution": "likely_human",
  "confidence": 0.3157,
  "llm_score": 0.2,
  "stylo_score": 0.4315,
  "label": "No AI generation markers detected. Likely written by a human."
}
```

Groq scores shift a little between runs, but the gap between obvious AI and obvious human stayed consistent for me.

---

## Transparency Labels

These are the exact strings a reader would see on the platform:

### High-confidence human (`likely_human`, confidence 0.35 or below)

> "No AI generation markers detected. Likely written by a human."

### Uncertain (`uncertain`, confidence 0.36 to 0.64, or clamped)

> "Inconclusive. This content contains a mix of standard human writing and patterns commonly associated with AI."

### High-confidence AI (`likely_ai`, confidence 0.65 or above)

> "AI generation markers detected. If you wrote this yourself, you can contest this classification."

I tried to keep the AI label from sounding accusatory. The appeal path is right there in the text because I kept thinking about what it would feel like to get mislabeled.

---

## Appeals Workflow

```bash
curl -s -X POST http://localhost:5000/appeal \
  -H "Content-Type: application/json" \
  -d '{
    "content_id": "<uuid-from-submit-response>",
    "creator_reasoning": "I wrote this myself from personal experience."
  }'
```

When an appeal comes in, the system checks that the `content_id` exists and is not already under review. Status moves from `classified` to `under_review`. The creator's reasoning gets stored in the audit log. No automated re-classification runs; a human reviewer would pull up `GET /log` and see the original Groq and stylometric scores next to whatever the creator wrote.

That felt like the right scope for this project. Perfect detection is not realistic. Giving people a fair path to push back is.

---

## Rate Limiting

`POST /submit` is limited to:

```
10 per minute; 100 per day
```

**Why those numbers:** A real writer might submit a few drafts while editing. Ten per minute is enough for that without letting a script hammer the endpoint. One hundred per day covers heavy legitimate use and still caps sustained abuse from one IP.

### Rate limit test

```bash
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:5000/submit \
    -H "Content-Type: application/json" \
    -d '{"text": "rate limit test", "creator_id": "ratelimit-test"}'
done
```

Output from my test:

```
200
200
200
200
200
200
200
200
200
200
429
429
```

First ten went through. Eleventh and twelfth hit 429. That is the behavior I wanted.

---

## Audit Log

Every submission and appeal lands in SQLite. Pull entries with `GET /log`.

Live output from `GET /log` after three submissions and one appeal:

```json
{
  "entries": [
    {
      "content_id": "aaf03126-5eb2-47bb-a926-1b3a52c09184",
      "creator_id": "test-user-3",
      "timestamp": "2026-06-29T06:53:02.259854+00:00",
      "attribution": "likely_ai",
      "confidence": 0.6549,
      "llm_score": 0.82,
      "stylo_score": 0.4898,
      "clamped": 0,
      "status": "classified",
      "appeal_reasoning": null,
      "label": "AI generation markers detected. If you wrote this yourself, you can contest this classification."
    },
    {
      "content_id": "eb243226-6c8e-4e4e-8ede-d2acaac1bcc5",
      "creator_id": "test-user-2",
      "timestamp": "2026-06-29T06:53:01.314654+00:00",
      "attribution": "likely_human",
      "confidence": 0.3157,
      "llm_score": 0.2,
      "stylo_score": 0.4315,
      "clamped": 0,
      "status": "classified",
      "appeal_reasoning": null,
      "label": "No AI generation markers detected. Likely written by a human."
    },
    {
      "content_id": "a4b75375-cb24-4197-af4a-038a8543b4dc",
      "creator_id": "test-user-1",
      "timestamp": "2026-06-29T06:53:00.697615+00:00",
      "attribution": "likely_ai",
      "confidence": 0.6543,
      "llm_score": 0.85,
      "stylo_score": 0.4587,
      "clamped": 0,
      "status": "under_review",
      "appeal_reasoning": "I wrote this myself for a school assignment. I am a non-native English speaker and my writing style may appear more formal than typical.",
      "label": "AI generation markers detected. If you wrote this yourself, you can contest this classification."
    }
  ]
}
```

---

## Known Limitations

**ESL writers using digital thesauruses.** Non-native English speakers sometimes produce stiff, hyper-grammatical phrasing that Groq reads as AI-like. When stylometrics disagree, the clamp helps. When they agree on a false positive, the appeals flow is the safety net. I built the appeals feature mostly because of this scenario.

**Minimalist prose (the "Hemingway trap").** Short, uniform sentences score high on stylometric AI markers even from human authors. The clamp catches some of these when Groq sees the human subtext underneath, but if both signals agree on the wrong answer, the system still gets it wrong.

---

## Spec Reflection

**What the spec got right for me:** Writing down "what does 0.6 mean?" before touching code forced real decisions. The delta clamp and the three label thresholds came out of that planning step, not from improvising during implementation. Without that, I think I would have ended up with a naive average and no fail-safe when the signals fight each other.

**Where I diverged:** My planning doc called the appeal field `reason`. The course spec uses `creator_reasoning`. The code accepts both, but the README and API docs use `creator_reasoning`. I also tuned the stylometric TTR scoring after testing because short texts inflate TTR for both AI and human samples. Sentence variance ended up carrying more weight in practice than I originally expected.

---

## AI Usage

1. **Milestone 3 (Flask skeleton + Groq signal):** I fed the architecture diagram and Signal 1 section into an AI tool to scaffold `app.py` and `detector.llm_score()`. I rewrote the Groq prompt to force strict JSON output, set `temperature=0.1`, and removed an async wrapper that was not needed.

2. **Milestone 4 (stylometrics + scoring):** Same approach for TTR, sentence variance, and `get_final_score()`. I manually verified the clamp with `(0.90, 0.10)` and got 0.50 back. Then I adjusted the variance breakpoints because the four test inputs were not spreading enough on casual human text.

3. **Milestone 5 (labels, appeals, rate limiting):** Generated the label mapping and appeal route from my planning doc. Overrode the AI's suggested 5/minute limit to 10/minute and 100/day because that matched the usage reasoning I had already written.

---

## Project Structure

```
app.py          # Flask routes (submit, appeal, log)
detector.py     # Groq signal, stylometric signal, confidence scoring
labels.py       # Transparency label text and attribution mapping
db.py           # SQLite persistence and audit log queries
planning.md     # Architecture spec (written before implementation)
requirements.txt
```
