"""Evidence for the role of a UK institution, independently of personal eligibility."""

import re

LEAD = "UK lead institution permitted"
PARTNER = "UK partner only"
UNKNOWN = "UK role unconfirmed"
EXCLUDED = "UK institutions excluded"
OPTIONS = (LEAD, PARTNER, UNKNOWN, EXCLUDED)

UK = r"(?:UK|United Kingdom)"
HOST = rf"(?:{UK}(?:-based)? (?:universities|institutions|organisations|organizations|research organisations))"
LEADER = (
    r"(?:lead (?:institution|organisation|organization)|administering organi[sz]ation)"
)
RULES = {
    PARTNER: (
        rf"{HOST} (?:may|can) (?:only participate|participate only|only apply|apply only) as (?:project )?partners",
        rf"{HOST} (?:may|can) (?:participate|apply) as (?:project )?partners only",
    ),
    EXCLUDED: (
        rf"{HOST} (?:are (?:not eligible to participate|ineligible to participate)|cannot participate)",
    ),
    LEAD: (
        rf"{HOST} (?:may|can|are eligible to) (?:lead|coordinate) (?:the |an? )?(?:application|proposal|consortium|project)s?",
        rf"(?:the )?{LEADER} must be (?:based |located )?(?:in (?:the )?{UK}|at (?:an? )?(?:eligible )?{UK} (?:university|research organi[sz]ation))",
        rf"(?:the )?(?:lead applicant|project lead) must be based at (?:an? )?(?:eligible )?{UK} (?:university|research organi[sz]ation)",
        rf"administering organi[sz]ation location:\s*{UK}",
        rf"the administering organi[sz]ation must be an eligible nonprofit in the {UK}",
    ),
}
PATTERNS = {
    role: re.compile("^(?:" + "|".join(rules) + r")\b", re.I)
    for role, rules in RULES.items()
}


def assess(call):
    default = {"role": UNKNOWN, "quote": ""}
    if call.get("lead"):
        return default
    evidence = " ".join((call.get("eligibility") or "").split())
    matches = {}
    for sentence in re.split(r"(?<=[.!?])\s+|;\s*", evidence):
        for role, pattern in PATTERNS.items():
            if pattern.match(sentence):
                matches.setdefault(role, sentence)
    if len(matches) != 1:
        return default
    role, quote = next(iter(matches.items()))
    # A qualification or contradictory prohibition elsewhere needs human review.
    if re.search(
        r"\b(?:except|unless|however|ineligible|cannot lead|not permitted|may not lead|cannot coordinate|not eligible|must not|but not|only if|provided that)\b",
        evidence,
        re.I,
    ):
        if role != EXCLUDED or evidence != quote:
            return default
    return {"role": role, "quote": quote}
