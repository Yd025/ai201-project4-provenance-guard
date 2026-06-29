# Planning: Provenance Guard Architecture

## Architecture

```text
[ Client / Writer ]
       │
       ▼  POST /submit { text, creator_id }
┌──────────────────────────────────────────┐
│ 1. API Gateway                           │
│    (Flask + Flask-Limiter)               │
└──────────────────┬───────────────────────┘
                   │
                   ▼
       ┌──────────────────────┐
       │ 2. Signal Splitter   │
       └──────┬────────┬──────┘
              │        │
   (Track A)  │        │  (Track B)
 ┌────────────▼┐      ┌▼────────────────────────┐
 │ Groq API    │      │ Local Python Script     │
 │ (Llama 3.3) │      │ [Type-Token Ratio +     │
 │             │      │  Sentence Variance]     │
 └──────┬──────┘      └────────────┬────────────┘
        │ (float_A)                │ (float_B)
        └──────────┬───────────────┘
                   ▼
┌──────────────────────────────────────────┐
│ 3. Scoring Engine                        │
│    - Calculates mean                     │
│    - Checks for wild disagreement (delta)│
└──────────────────┬───────────────────────┘
                   │ (calibrated float)
                   ▼
┌──────────────────────────────────────────┐
│ 4. Label Generator                       │
│    - Maps float to user-facing string    │
└──────────────────┬───────────────────────┘
                   │
                   ▼
┌──────────────────────────────────────────┐     POST /appeal
│ 5. SQLite Database                       │◄─────────────────────────┐
│    - Saves submission + scores           │  { content_id, reason }  │
└──────────────────┬───────────────────────┘                          │
                   │                                                  │
                   ▼                                                  │
         HTTP 200 JSON Response ──────────────────────────────────────┘
```

### Flow Overview
When a user hits `POST /submit`, the app verifies the JSON payload and checks the rate limiter. If it passes, the raw text is pushed down two parallel tracks: an API call to Groq to test for LLM phrasing, and a local Python script to test for mathematical uniformity. Once both return a float between `0.0` and `1.0`, the scoring engine averages them, runs a quick check to make sure the two signals didn't wildly contradict each other, and assigns a verdict. The result is committed to a local SQLite database before firing the JSON response back to the client. If a user contests a post later via `POST /appeal`, the app looks up the ID in SQLite, flips the status to `under_review`, and binds their typed complaint to the row.

---

## 1. Detection Signals

Relying on one signal is useless, so we pair a **semantic** test (how it reads) with a **mechanical** test (how it's built).

### Signal 1: LLM Assessment (Groq)
* **What it measures:** General syntax, over-used LLM idioms, and narrative logic. 
* **Implementation:** We pass the text to `llama-3.3-70b-versatile` instructing it to return a single JSON float (`0.0` = obviously human, `1.0` = obviously AI). 
* **Blind spot:** Experimental creative writing, deliberate slang/typos, or human text that was translated into English using Google Translate.

### Signal 2: Structural Math (Pure Python)
* **What it measures:** The physical consistency of the sentences. LLMs generate text based on token probability, which naturally forces their sentence lengths into a very predictable rhythm. Humans write jaggedly.
* **Implementation:** Two standard Python math checks averaged together:
  1. *Type-Token Ratio (TTR):* `unique_words / total_words`. AI tends to sit in a safe, predictable Goldilocks zone; humans spike super high or drop super low.
  2. *Sentence Length Variance:* The standard deviation of word counts per sentence. AI loves 18-to-22 word sentences; real humans put a 4-word sentence right next to a 45-word run-on.
* **Blind spot:** Writers with a naturally staccato style (e.g., Cormac McCarthy, Ernest Hemingway), or technical writers drafting bulleted documentation.

---

## 2. Scoring & Uncertainty

A raw score of `0.60` doesn’t mean "60% of this paragraph is a robot." To our system, a middle score means: *This looks suspicious, but we don't have the math to comfortably accuse a real person of lying.*

### Synthesis Math

Let `G` be the Groq score and `S` be the Python score.

1. **Find the Base Average:** 
   $$\text{base} = \frac{G + S}{2}$$

2. **Check the Delta:** 
   $$\text{diff} = |G - S|$$

3. **The "Bar Fight" Clamp:** If `diff >= 0.45`, we throw the base average in the trash. This means one detector screamed AI and the other screamed Human. Because branding a human writer as an AI is a platform-killer, we fail open: **the final score is overridden to `0.50`**, and an internal `clamped: true` flag is saved to the database.

### Routing Thresholds
* `0.00` to `0.35` $\rightarrow$ `likely_human`
* `0.36` to `0.64` *(or clamped)* $\rightarrow$ `uncertain`
* `0.65` to `1.00` $\rightarrow$ `likely_ai`

---

## 3. Transparency Labels

These are the exact strings rendered to the reader on the front end. They are written to sound neutral, not punitive:

* **Likely Human:**
  > *"No AI generation markers detected. Likely written by a human."*

* **Uncertain:**
  > *"Inconclusive. This content contains a mix of standard human writing and patterns commonly associated with AI."*

* **Likely AI:**
  > *"AI generation markers detected. If you wrote this yourself, you can contest this classification."*

---

## 4. Appeals Workflow

1. **Intake:** Client sends `POST /appeal` containing `{ "content_id": "<uuid>", "reason": "<string>" }`.
2. **Lookup:** App checks SQLite for that ID. If it doesn't exist, or is already marked `under_review`, throw a `400 Bad Request`.
3. **Update:** 
   * `status` flips from `classified` to `under_review`.
   * `appeal_text` is overwritten with the user's string.
4. **Admin Queue:** When an admin calls `GET /log`, contested rows return the individual Groq/Python scores side-by-side with the user's written excuse so a human moderator can make the final call.

---

## 5. Anticipated Edge Cases

1. **The "Hemingway" trap:** A human submits a minimalist short story made entirely of 6-word sentences. The Python script will flag it as hyper-uniform AI (`0.85`), while Groq will recognize the human subtext (`0.10`). **Fix:** The delta is `0.75`, triggering our Clamp. It gets pushed to *Uncertain* rather than publicly mislabeling the author.
2. **ESL Writers:** Non-native English speakers frequently use digital thesauruses to check their work, resulting in slightly stiff, hyper-grammatical phrasing that LLMs love to flag as AI. **Fix:** High risk of false-positives here; this is the primary reason the appeals flow exists.

---

## 6. AI Tool Generation Plan

### Milestone 3 (Skeleton & Groq)
* **Feed the AI:** Architecture diagram + Section 1 (Signal 1).
* **Prompt:** *"Write a clean Flask `app.py` connected to a local SQLite db, plus a `detector.py` file containing an async function that sends text to Groq and parses out a single float."*
* **Test:** Run `detector.py` directly in the terminal against 3 hardcoded strings to make sure it doesn't return `None` or crash on weird quotes.

### Milestone 4 (Python Math & Clamp)
* **Feed the AI:** Section 1 (Signal 2) + Section 2 (Scoring).
* **Prompt:** *"Write pure Python functions for TTR and Sentence Variance, then write a `get_final_score(groq, stylo)` function implementing the exact 0.45 difference-override rule written in my spec."*
* **Test:** Pass `(0.90, 0.10)` into the scoring function manually and print the result. If it outputs `0.5`, the math works.

### Milestone 5 (Production & Storage)
* **Feed the AI:** Section 3, Section 4, and standard Flask-Limiter docs.
* **Prompt:** *"Add Flask-Limiter to the submit route set to 10/min using memory storage, and write the POST /appeal route to execute an SQL UPDATE on the target UUID."*
* **Test:** Run a quick `for` loop in bash hitting the submit endpoint 12 times in a row to catch the `429` error.