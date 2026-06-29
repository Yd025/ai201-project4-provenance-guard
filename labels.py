LABEL_LIKELY_HUMAN = (
    "No AI generation markers detected. Likely written by a human."
)
LABEL_UNCERTAIN = (
    "Inconclusive. This content contains a mix of standard human writing "
    "and patterns commonly associated with AI."
)
LABEL_LIKELY_AI = (
    "AI generation markers detected. If you wrote this yourself, "
    "you can contest this classification."
)


def attribution_from_score(confidence, clamped=False):
    if clamped or 0.36 <= confidence <= 0.64:
        return "uncertain"
    if confidence <= 0.35:
        return "likely_human"
    return "likely_ai"


def label_from_attribution(attribution):
    if attribution == "likely_human":
        return LABEL_LIKELY_HUMAN
    if attribution == "likely_ai":
        return LABEL_LIKELY_AI
    return LABEL_UNCERTAIN


def build_result(confidence, clamped=False):
    attribution = attribution_from_score(confidence, clamped=clamped)
    label = label_from_attribution(attribution)
    return attribution, label
